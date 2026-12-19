import pytest
from fastapi.testclient import TestClient

from api.main import DEFAULT_CORS_ORIGINS, cors_origins_from_env, create_app

pytestmark = pytest.mark.unit


def _preflight(client, origin):
    return client.options("/api/papers/process", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type"})


def test_vite_dev_origin_allowed_by_default(tmp_path):
    client = TestClient(create_app(inference_input_root=tmp_path / "i", inference_result_root=tmp_path / "r",
                                   cors_origins=list(DEFAULT_CORS_ORIGINS)))
    pre = _preflight(client, "http://localhost:5173")
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-credentials" not in pre.headers
    got = client.get("/health", headers={"Origin": "http://127.0.0.1:5173"})
    assert got.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"


def test_unlisted_origin_gets_no_cors_headers(tmp_path):
    client = TestClient(create_app(inference_input_root=tmp_path / "i", inference_result_root=tmp_path / "r",
                                   cors_origins=["http://localhost:5173"]))
    assert "access-control-allow-origin" not in _preflight(client, "http://evil.example").headers
    assert "access-control-allow-origin" not in client.get(
        "/health", headers={"Origin": "http://evil.example"}).headers


def test_empty_origin_list_disables_cors(tmp_path):
    client = TestClient(create_app(inference_input_root=tmp_path / "i", inference_result_root=tmp_path / "r",
                                   cors_origins=[]))
    assert "access-control-allow-origin" not in client.get(
        "/health", headers={"Origin": "http://localhost:5173"}).headers


def test_env_parsing(monkeypatch):
    monkeypatch.delenv("RGPT_CORS_ORIGINS", raising=False)
    assert cors_origins_from_env() == list(DEFAULT_CORS_ORIGINS)
    monkeypatch.setenv("RGPT_CORS_ORIGINS", " https://app.example.org/ , http://localhost:4173 ")
    assert cors_origins_from_env() == ["https://app.example.org", "http://localhost:4173"]
    monkeypatch.setenv("RGPT_CORS_ORIGINS", "")
    assert cors_origins_from_env() == []
    monkeypatch.setenv("RGPT_CORS_ORIGINS", "*")
    with pytest.raises(ValueError):
        cors_origins_from_env()
