"""Build validated observation request plans grouped by source and URL length."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

from .exceptions import ConfigError
from .logging_utils import get_logger

if TYPE_CHECKING:
    from .config import AppConfig
    from .metadata_extractor import MetadataBundle


@dataclass(frozen=True)
class ResolvedIndicator:
    indicator_code: str
    indicator_name: str
    source_id: str
    source_name: str | None
    unit: str | None


@dataclass(frozen=True)
class ResolvedEntity:
    entity_code: str
    iso2_code: str | None
    iso3_code: str | None
    name: str | None
    entity_type: str
    is_aggregate: bool


@dataclass(frozen=True)
class ObservationRequest:
    index: int
    source_id: str
    country_codes: tuple[str, ...]
    indicator_codes: tuple[str, ...]
    start_period: str
    end_period: str
    params: dict[str, Any]
    url: str
    url_length: int

    @property
    def endpoint(self) -> str:
        countries = ";".join(self.country_codes)
        indicators = ";".join(self.indicator_codes)
        return f"/country/{countries}/indicator/{indicators}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "source_id": self.source_id,
            "country_codes": list(self.country_codes),
            "indicator_codes": list(self.indicator_codes),
            "country_count": len(self.country_codes),
            "indicator_count": len(self.indicator_codes),
            "start_period": self.start_period,
            "end_period": self.end_period,
            "params": dict(self.params),
            "url": self.url,
            "url_length": self.url_length,
        }


@dataclass
class ExtractionPlan:
    requests: list[ObservationRequest]
    indicators: list[ResolvedIndicator]
    entities: list[ResolvedEntity]
    source_ids: list[str]
    warnings: list[str] = field(default_factory=list)

    @property
    def sources_requested(self) -> int:
        return len(self.source_ids)

    @property
    def entities_requested(self) -> int:
        return len(self.entities)

    @property
    def indicators_requested(self) -> int:
        return len(self.indicators)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_count": len(self.requests),
            "sources_requested": self.sources_requested,
            "source_ids": self.source_ids,
            "entities_requested": self.entities_requested,
            "entity_codes": [entity.entity_code for entity in self.entities],
            "indicators_requested": self.indicators_requested,
            "indicator_codes": [indicator.indicator_code for indicator in self.indicators],
            "warnings": list(self.warnings),
            "requests": [request.to_dict() for request in self.requests],
        }


def build_url(base_url: str, endpoint: str, params: dict[str, Any]) -> str:
    """Build an absolute URL with safe query parameter encoding."""

    absolute = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"
    return str(httpx.URL(absolute, params=params))


def _row_to_resolved_indicator(row: dict[str, Any]) -> ResolvedIndicator:
    return ResolvedIndicator(
        indicator_code=str(row["indicator_code"]),
        indicator_name=str(row.get("indicator_name") or row["indicator_code"]),
        source_id=str(row["source_id"]),
        source_name=row.get("source_name"),
        unit=row.get("unit"),
    )


def _row_to_resolved_entity(row: dict[str, Any]) -> ResolvedEntity:
    is_aggregate = bool(row.get("is_aggregate"))
    return ResolvedEntity(
        entity_code=str(row["entity_code"]),
        iso2_code=row.get("iso2_code"),
        iso3_code=row.get("iso3_code"),
        name=row.get("name"),
        entity_type=str(row.get("entity_type") or ("aggregate" if is_aggregate else "country")),
        is_aggregate=is_aggregate,
    )


def resolve_indicators(
    config: AppConfig, bundle: MetadataBundle
) -> tuple[list[ResolvedIndicator], list[str]]:
    """Resolve configured indicator codes against the downloaded indicator catalog."""

    lookup = bundle.indicator_lookup()
    configured = config.extraction.indicators
    unknown = [code for code in configured if code not in lookup]
    warnings: list[str] = []
    if unknown:
        message = "Unknown indicator code(s) not present in the indicator catalog: " + ", ".join(
            unknown
        )
        if config.quality.fail_on_unmapped_indicator:
            raise ConfigError(message)
        warnings.append(message + " (excluded because fail_on_unmapped_indicator is false)")

    allowed_sources = (
        {str(source_id) for source_id in config.extraction.source_ids}
        if config.extraction.source_ids is not None
        else None
    )
    resolved: list[ResolvedIndicator] = []
    disallowed: list[str] = []
    missing_source: list[str] = []
    for code in configured:
        row = lookup.get(code)
        if row is None:
            continue
        source_id = row.get("source_id")
        if source_id is None or str(source_id).strip() == "":
            missing_source.append(code)
            continue
        source_id_str = str(source_id)
        if allowed_sources is not None and source_id_str not in allowed_sources:
            disallowed.append(f"{code} (source {source_id_str})")
            continue
        resolved.append(_row_to_resolved_indicator(row))

    if missing_source:
        message = "Indicator(s) have no source_id in metadata: " + ", ".join(missing_source)
        if config.quality.fail_on_unmapped_indicator:
            raise ConfigError(message)
        warnings.append(message + " (excluded)")
    if disallowed:
        message = (
            "Indicator(s) excluded by extraction.source_ids restriction "
            f"{sorted(allowed_sources or [])}: " + ", ".join(disallowed)
        )
        if config.quality.fail_on_unmapped_indicator:
            raise ConfigError(message)
        warnings.append(message)

    if not resolved:
        raise ConfigError("No valid indicators remain after resolving extraction.indicators")
    return resolved, warnings


def resolve_entities(
    config: AppConfig, bundle: MetadataBundle
) -> tuple[list[ResolvedEntity], list[str]]:
    """Resolve configured (or all) entities against country metadata."""

    countries = bundle.countries
    if countries is None or countries.empty:
        raise ConfigError("Country metadata is empty; cannot resolve extraction entities")

    rows = countries.to_dict("records")
    by_code: dict[str, dict[str, Any]] = {}
    by_iso2: dict[str, dict[str, Any]] = {}
    by_iso3: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("entity_code") or "").strip().upper()
        if code:
            by_code[code] = row
        iso2 = str(row.get("iso2_code") or "").strip().upper()
        if iso2:
            by_iso2[iso2] = row
        iso3 = str(row.get("iso3_code") or "").strip().upper()
        if iso3:
            by_iso3[iso3] = row

    warnings: list[str] = []
    resolved: list[ResolvedEntity] = []
    seen: set[str] = set()

    if config.extraction.all_entities:
        candidates = rows
    else:
        candidates = []
        unknown: list[str] = []
        for raw_code in config.extraction.countries:
            code = raw_code.strip().upper()
            row = by_code.get(code) or by_iso3.get(code) or by_iso2.get(code)
            if row is None:
                unknown.append(raw_code)
            else:
                candidates.append(row)
        if unknown:
            message = "Unknown entity code(s) not present in country metadata: " + ", ".join(
                unknown
            )
            if config.quality.fail_on_unmapped_entity:
                raise ConfigError(message)
            warnings.append(message + " (excluded because fail_on_unmapped_entity is false)")

    incompatible_aggregates: list[str] = []
    for row in candidates:
        entity = _row_to_resolved_entity(row)
        if entity.entity_code in seen:
            continue
        if entity.is_aggregate and not config.extraction.include_aggregates:
            if not config.extraction.all_entities:
                incompatible_aggregates.append(entity.entity_code)
            continue
        seen.add(entity.entity_code)
        resolved.append(entity)

    if incompatible_aggregates:
        message = (
            "Aggregate entity code(s) requested while extraction.include_aggregates is false: "
            + ", ".join(incompatible_aggregates)
        )
        if config.quality.fail_on_unmapped_entity:
            raise ConfigError(message)
        warnings.append(message + " (excluded)")
    if not resolved:
        raise ConfigError("No valid entities remain after resolving extraction.countries")
    return resolved, warnings


def _chunk(values: list[str], size: int) -> list[list[str]]:
    return [values[i : i + size] for i in range(0, len(values), size)]


def build_plan(config: AppConfig, bundle: MetadataBundle) -> ExtractionPlan:
    """Validate the configured scope and build all observation requests."""

    logger = get_logger("request_builder")
    indicators, indicator_warnings = resolve_indicators(config, bundle)
    entities, entity_warnings = resolve_entities(config, bundle)
    warnings = indicator_warnings + entity_warnings

    grouped: dict[str, list[ResolvedIndicator]] = {}
    for indicator in indicators:
        grouped.setdefault(indicator.source_id, []).append(indicator)
    # Keep source ordering deterministic and numeric where source IDs are numeric.
    source_ids = sorted(
        grouped,
        key=lambda source_id: (0, int(source_id)) if source_id.isdigit() else (1, source_id),
    )

    country_codes = [entity.entity_code for entity in entities]
    per_page = config.api.per_page
    max_url_length = config.api.max_url_length
    max_indicators = config.extraction.max_indicators_per_request
    date_range = f"{config.extraction.start_period}:{config.extraction.end_period}"

    def make_params(source_id: str) -> dict[str, Any]:
        params: dict[str, Any] = {
            "source": source_id,
            "date": date_range,
            "format": config.api.response_format,
            "per_page": per_page,
        }
        if config.extraction.include_footnotes:
            params["footnote"] = "y"
        if config.extraction.requested_frequency is not None:
            params["frequency"] = config.extraction.requested_frequency
        return params

    def endpoint_for(countries: list[str], indicator_codes: list[str]) -> str:
        return f"/country/{';'.join(countries)}/indicator/{';'.join(indicator_codes)}"

    def url_for(countries: list[str], indicator_codes: list[str], params: dict[str, Any]) -> str:
        return build_url(config.api.base_url, endpoint_for(countries, indicator_codes), params)

    requests: list[ObservationRequest] = []

    def split_indicators(
        countries: list[str], indicator_codes: list[str], source_id: str, params: dict[str, Any]
    ) -> None:
        if len(url_for(countries, indicator_codes, params)) <= max_url_length:
            requests.append(_make_request(source_id, countries, indicator_codes, params, url_for))
            return
        if len(indicator_codes) == 1:
            if len(countries) > 1:
                midpoint = len(countries) // 2
                split_countries(countries[:midpoint], indicator_codes, source_id, params)
                split_countries(countries[midpoint:], indicator_codes, source_id, params)
                return
            raise ConfigError(
                "A single country and single indicator request exceeds api.max_url_length "
                f"({max_url_length}) for source {source_id}, country {countries[0]}, "
                f"indicator {indicator_codes[0]}"
            )
        midpoint = len(indicator_codes) // 2
        split_indicators(countries, indicator_codes[:midpoint], source_id, params)
        split_indicators(countries, indicator_codes[midpoint:], source_id, params)

    def split_countries(
        countries: list[str], indicator_codes: list[str], source_id: str, params: dict[str, Any]
    ) -> None:
        if len(url_for(countries, indicator_codes, params)) <= max_url_length:
            requests.append(_make_request(source_id, countries, indicator_codes, params, url_for))
            return
        if len(countries) > 1:
            # Greedily take the largest prefix that fits within the URL limit.
            low, high = 1, len(countries)
            best = 0
            while low <= high:
                mid = (low + high) // 2
                if len(url_for(countries[:mid], indicator_codes, params)) <= max_url_length:
                    best = mid
                    low = mid + 1
                else:
                    high = mid - 1
            if best >= 1:
                requests.append(
                    _make_request(source_id, countries[:best], indicator_codes, params, url_for)
                )
                split_countries(countries[best:], indicator_codes, source_id, params)
                return
        split_indicators(countries, indicator_codes, source_id, params)

    def _make_request(
        source_id: str,
        countries: list[str],
        indicator_codes: list[str],
        params: dict[str, Any],
        url_builder: Any,
    ) -> ObservationRequest:
        url = url_builder(countries, indicator_codes, params)
        return ObservationRequest(
            index=len(requests) + 1,
            source_id=source_id,
            country_codes=tuple(countries),
            indicator_codes=tuple(indicator_codes),
            start_period=config.extraction.start_period,
            end_period=config.extraction.end_period,
            params=dict(params),
            url=url,
            url_length=len(url),
        )

    for source_id in source_ids:
        source_indicators = grouped[source_id]
        indicator_codes_all = [indicator.indicator_code for indicator in source_indicators]
        params = make_params(source_id)
        for indicator_batch in _chunk(indicator_codes_all, max_indicators):
            split_countries(country_codes, indicator_batch, source_id, params)

    # Indices depend on request order within each source; assign once after building.
    indexed_requests = [
        ObservationRequest(
            index=index,
            source_id=request.source_id,
            country_codes=request.country_codes,
            indicator_codes=request.indicator_codes,
            start_period=request.start_period,
            end_period=request.end_period,
            params=request.params,
            url=request.url,
            url_length=request.url_length,
        )
        for index, request in enumerate(requests, start=1)
    ]

    plan = ExtractionPlan(
        requests=indexed_requests,
        indicators=indicators,
        entities=entities,
        source_ids=source_ids,
        warnings=warnings,
    )
    logger.info(
        "request plan built",
        extra={
            "event": "plan_built",
            "sources": plan.sources_requested,
            "entities": plan.entities_requested,
            "indicators": plan.indicators_requested,
            "requests": len(plan.requests),
        },
    )
    return plan
