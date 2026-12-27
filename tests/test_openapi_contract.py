from pathlib import Path

import pytest

from api.openapi_export import render

pytestmark = pytest.mark.unit


def test_committed_frontend_openapi_schema_is_current():
    committed = Path(__file__).resolve().parents[1] / "frontend" / "openapi.json"
    assert committed.read_text(encoding="utf-8") == render(), (
        "frontend/openapi.json is stale: run `python -m api.openapi_export frontend/openapi.json` "
        "then `npm run gen:api` in frontend/")
