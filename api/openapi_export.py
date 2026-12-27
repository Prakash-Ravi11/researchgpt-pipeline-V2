"""Write the API's OpenAPI schema for frontend type generation.

    python -m api.openapi_export frontend/openapi.json

tests/test_openapi_contract.py fails when the committed file is stale.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def schema() -> dict:
    import tempfile
    from api.main import create_app
    # A throwaway job database, so exporting never creates data/jobs.sqlite3.
    with tempfile.TemporaryDirectory() as tmp:
        return create_app(cors_origins=[], job_db=Path(tmp) / "jobs.sqlite3").openapi()


def render() -> str:
    return json.dumps(schema(), indent=2, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m api.openapi_export <output.json>", file=sys.stderr)
        return 2
    Path(argv[0]).write_text(render(), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
