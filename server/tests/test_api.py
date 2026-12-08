from fastapi.testclient import TestClient

from app import main


def test_health_and_legacy():
    client = TestClient(main.app)
    health = client.get("/api/health").json()
    assert health["ok"] is True
    legacy = client.get("/api/legacy").json()
    assert legacy["steps"][:2] == ["load", "clean_orders"]
    assert "def city_daily" in legacy["functions"]["city_daily"]


def test_unknown_run_is_404():
    client = TestClient(main.app)
    assert client.get("/api/runs/nope").status_code == 404
