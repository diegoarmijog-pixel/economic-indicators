"""Tests for configuration validation, scope resolution and request planning."""

from __future__ import annotations

import pytest

from conftest import make_bundle, make_config, write_config_file
from worldbank_pipeline.config import load_config
from worldbank_pipeline.exceptions import ConfigError
from worldbank_pipeline.request_builder import build_plan, resolve_entities, resolve_indicators


def test_single_country_and_indicator_url_construction(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "start_period": "2000",
            "end_period": "2025",
        },
    )
    plan = build_plan(config, bundle)
    assert len(plan.requests) == 1
    request = plan.requests[0]
    assert request.source_id == "2"
    assert request.endpoint == "/country/CHL/indicator/NY.GDP.MKTP.CD"
    assert request.country_codes == ("CHL",)
    assert request.indicator_codes == ("NY.GDP.MKTP.CD",)
    assert request.params == {
        "source": "2",
        "date": "2000:2025",
        "format": "json",
        "per_page": 1000,
        "footnote": "y",
    }
    assert "source=2" in request.url
    assert "date=2000%3A2025" in request.url
    assert "format=json" in request.url
    assert "per_page=1000" in request.url
    assert "footnote=y" in request.url
    assert "frequency=" not in request.url
    assert request.url_length == len(request.url)
    assert plan.sources_requested == 1
    assert plan.entities_requested == 1
    assert plan.indicators_requested == 1


def test_multiple_entities_use_semicolon_separated_codes(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"countries": ["CHL", "ARG"], "indicators": ["NY.GDP.MKTP.CD"]},
    )
    plan = build_plan(config, bundle)
    assert len(plan.requests) == 1
    request = plan.requests[0]
    assert request.endpoint == "/country/CHL;ARG/indicator/NY.GDP.MKTP.CD"
    assert request.country_codes == ("CHL", "ARG")
    assert "CHL;ARG" in request.url


def test_iso2_country_code_resolves_to_canonical_entity_code(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"countries": ["CL"], "indicators": ["NY.GDP.MKTP.CD"]},
    )
    entities, warnings = resolve_entities(config, bundle)
    assert warnings == []
    assert entities[0].entity_code == "CHL"
    assert entities[0].iso2_code == "CL"


def test_indicators_grouped_by_source_id(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["EN.TEST.MT", "NY.GDP.MKTP.CD", "SP.POP.TOTL"],
        },
    )
    plan = build_plan(config, bundle)
    assert len(plan.requests) == 2
    by_source = {request.source_id: request for request in plan.requests}
    assert set(by_source) == {"2", "57"}
    assert by_source["2"].indicator_codes == ("NY.GDP.MKTP.CD", "SP.POP.TOTL")
    assert by_source["57"].indicator_codes == ("EN.TEST.MT",)
    assert by_source["57"].params["source"] == "57"
    assert [request.index for request in plan.requests] == [1, 2]
    assert plan.source_ids == ["2", "57"]


def test_indicator_batches_split_at_60_limit(tmp_path):
    extra = [
        {
            "id": f"TEST.IND.{index:03d}",
            "name": f"Test indicator {index}",
            "unit": "",
            "source": {"id": "2", "value": "World Development Indicators"},
            "topics": [],
        }
        for index in range(63)
    ]
    bundle = make_bundle(extra_indicators=extra)
    indicators = ["NY.GDP.MKTP.CD"] + [f"TEST.IND.{i:03d}" for i in range(63)]
    config = make_config(
        tmp_path,
        extraction={"countries": ["CHL"], "indicators": indicators},
    )
    plan = build_plan(config, bundle)
    assert len(plan.requests) == 2
    assert [len(request.indicator_codes) for request in plan.requests] == [60, 4]
    flattened = [code for request in plan.requests for code in request.indicator_codes]
    assert flattened == indicators


def test_custom_indicator_batch_limit(tmp_path):
    extra = [
        {
            "id": f"TEST.IND.{index:03d}",
            "name": f"Test indicator {index}",
            "unit": "",
            "source": {"id": "2", "value": "World Development Indicators"},
            "topics": [],
        }
        for index in range(5)
    ]
    bundle = make_bundle(extra_indicators=extra)
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"] + [f"TEST.IND.{i:03d}" for i in range(5)],
            "max_indicators_per_request": 2,
        },
    )
    plan = build_plan(config, bundle)
    assert [len(request.indicator_codes) for request in plan.requests] == [2, 2, 2]


def test_url_length_limit_splits_requests_and_preserves_all_pairs(tmp_path):
    extra = [
        {
            "id": f"LONG.URL.TEST.INDICATOR.{index:02d}",
            "name": f"Long URL indicator {index}",
            "unit": "",
            "source": {"id": "2", "value": "World Development Indicators"},
            "topics": [],
        }
        for index in range(6)
    ]
    bundle = make_bundle(extra_indicators=extra)
    indicator_codes = ["NY.GDP.MKTP.CD", "SP.POP.TOTL"] + [
        f"LONG.URL.TEST.INDICATOR.{index:02d}" for index in range(6)
    ]
    config = make_config(
        tmp_path,
        api={"max_url_length": 200},
        extraction={
            "countries": ["CHL", "ARG", "WLD"],
            "indicators": indicator_codes,
            "include_aggregates": True,
        },
    )
    plan = build_plan(config, bundle)
    assert len(plan.requests) > 1
    assert all(request.url_length <= 200 for request in plan.requests)
    country_indicator_pairs = {
        (country, indicator)
        for request in plan.requests
        for country in request.country_codes
        for indicator in request.indicator_codes
    }
    assert country_indicator_pairs == {
        (country, indicator) for country in ("CHL", "ARG", "WLD") for indicator in indicator_codes
    }


def test_url_too_long_for_single_indicator_and_country_raises(tmp_path):
    long_code = "LONG." + "X" * 180
    bundle = make_bundle(
        extra_indicators=[
            {
                "id": long_code,
                "name": "Long",
                "unit": "",
                "source": {"id": "2", "value": "WDI"},
                "topics": [],
            }
        ]
    )
    config = make_config(
        tmp_path,
        api={"max_url_length": 200},
        extraction={"countries": ["CHL"], "indicators": [long_code]},
    )
    with pytest.raises(ConfigError, match="exceeds api.max_url_length"):
        build_plan(config, bundle)


def test_frequency_included_only_when_configured(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "requested_frequency": "Q",
        },
    )
    plan = build_plan(config, bundle)
    assert plan.requests[0].params["frequency"] == "Q"


def test_include_footnotes_false_omits_parameter(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "include_footnotes": False,
        },
    )
    plan = build_plan(config, bundle)
    assert "footnote" not in plan.requests[0].params


def test_unknown_indicator_fails_early_and_is_not_silently_dropped(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"countries": ["CHL"], "indicators": ["NY.GDP.MKTP.CD", "DOES.NOT.EXIST"]},
    )
    with pytest.raises(ConfigError, match="DOES.NOT.EXIST"):
        build_plan(config, bundle)

    warning_config = make_config(
        tmp_path,
        extraction={"countries": ["CHL"], "indicators": ["NY.GDP.MKTP.CD", "DOES.NOT.EXIST"]},
        quality={"fail_on_unmapped_indicator": False},
        name="warn.yaml",
    )
    plan = build_plan(warning_config, bundle)
    assert plan.indicators_requested == 1
    assert any("DOES.NOT.EXIST" in warning for warning in plan.warnings)


def test_unknown_entity_fails_early(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"countries": ["ZZZ"], "indicators": ["NY.GDP.MKTP.CD"]},
    )
    with pytest.raises(ConfigError, match="ZZZ"):
        build_plan(config, bundle)


def test_source_ids_restriction_filters_and_rejects(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD", "EN.TEST.MT"],
            "source_ids": [2],
        },
    )
    with pytest.raises(ConfigError, match="source_ids"):
        build_plan(config, bundle)

    warning_config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD", "EN.TEST.MT"],
            "source_ids": [2],
        },
        quality={"fail_on_unmapped_indicator": False},
        name="warn-sources.yaml",
    )
    plan = build_plan(warning_config, bundle)
    assert plan.indicators_requested == 1
    assert plan.source_ids == ["2"]


def test_aggregates_excluded_or_required_by_configuration(tmp_path, bundle):
    aggregate_config = make_config(
        tmp_path,
        extraction={"countries": ["WLD"], "indicators": ["NY.GDP.MKTP.CD"]},
    )
    with pytest.raises(ConfigError, match="include_aggregates"):
        resolve_entities(aggregate_config, bundle)

    allowed_config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL", "WLD"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "include_aggregates": True,
        },
        name="aggregates.yaml",
    )
    entities, _ = resolve_entities(allowed_config, bundle)
    assert [entity.entity_code for entity in entities] == ["CHL", "WLD"]
    assert entities[1].entity_type == "aggregate"


def test_all_entities_requires_explicit_flag_and_excludes_aggregates(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={
            "countries": [],
            "all_entities": True,
            "indicators": ["NY.GDP.MKTP.CD"],
            "include_aggregates": False,
        },
    )
    entities, _ = resolve_entities(config, bundle)
    assert {entity.entity_code for entity in entities} == {"CHL", "ARG"}

    with_aggregates = make_config(
        tmp_path,
        extraction={
            "countries": [],
            "all_entities": True,
            "indicators": ["NY.GDP.MKTP.CD"],
            "include_aggregates": True,
        },
        name="all-with-aggregates.yaml",
    )
    entities, _ = resolve_entities(with_aggregates, bundle)
    assert {entity.entity_code for entity in entities} == {"CHL", "ARG", "WLD"}


def test_config_rejects_invalid_period_range_and_typos(tmp_path):
    path = write_config_file(
        tmp_path,
        extraction={"start_period": "2025", "end_period": "2000"},
        name="bad-range.yaml",
    )
    with pytest.raises(ConfigError, match="Invalid period range"):
        load_config(path)

    path = write_config_file(
        tmp_path, extraction={"start_period": "2020M13"}, name="bad-period.yaml"
    )
    with pytest.raises(ConfigError):
        load_config(path)

    path = write_config_file(tmp_path, name="bad-extra.yaml")
    text = path.read_text().replace("per_page: 1000", "per_page: 1000\n  unknown_key: 1")
    path.write_text(text)
    with pytest.raises(ConfigError):
        load_config(path)


def test_config_rejects_more_than_60_indicators_per_request(tmp_path):
    path = write_config_file(
        tmp_path,
        extraction={"max_indicators_per_request": 61},
        name="too-many.yaml",
    )
    with pytest.raises(ConfigError):
        load_config(path)


def test_config_rejects_partitioning(tmp_path):
    path = write_config_file(
        tmp_path,
        storage={"partition_processed_by": "source_id"},
        name="partition.yaml",
    )
    with pytest.raises(ConfigError, match="partition_processed_by"):
        load_config(path)


def test_config_rejects_all_entities_with_country_list(tmp_path):
    path = write_config_file(
        tmp_path,
        extraction={"countries": ["CHL"], "all_entities": True},
        name="ambiguous.yaml",
    )
    with pytest.raises(ConfigError, match="all_entities"):
        load_config(path)


def test_resolve_indicators_returns_metadata_details(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"countries": ["CHL"], "indicators": ["EN.TEST.MT"]},
    )
    indicators, warnings = resolve_indicators(config, bundle)
    assert warnings == []
    assert indicators[0].indicator_code == "EN.TEST.MT"
    assert indicators[0].source_id == "57"
    assert indicators[0].unit == "metric tons"
    assert indicators[0].indicator_name == "Test emissions"
