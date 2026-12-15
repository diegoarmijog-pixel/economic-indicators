"""Convenience launcher so the CLI can run without installing the package.

Usage:
    python main.py --help
    python main.py run --config config/extraction_config.yaml

Installed usage:
    python -m worldbank_pipeline --help
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from worldbank_pipeline.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
