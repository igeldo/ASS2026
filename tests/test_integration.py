"""Integration tests = demo mode through the real FastAPI app (REQUIREMENTS §4, §16).

These exercise the full pipeline (scenario → simulated sources → sampler → state → REST) via the
FastAPI ``TestClient``, asserting the envelope shape, the in-body ``status``, and the
recommendation mode per scenario. A daytime clock is injected so the sun is up and the
recommendation reflects the scenario (rather than always REST at night).

The client is built *without* the ``with`` context manager, so the lifespan's background sampler
thread never starts — the state is primed at app creation and scenarios drive it explicitly,
keeping the tests deterministic (§16).
"""

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from solar.api.app import create_app
from solar.clock import ManualClock
from solar.config import load_config

# Midday in Cologne → sun well above the horizon.
DAYTIME = datetime(2026, 6, 30, 11, 0, tzinfo=timezone.utc)

STORM = {"pressure_pattern": [1018, 1014, 1010, 1005], "sky": "cloudy"}
CALM = {"pressure_pattern": [1018, 1018.1, 1018.0, 1018.1], "sky": "clear"}
CLEAR_FALLING = {"pressure_pattern": [1016, 1013.5, 1011.5, 1010.5], "sky": "clear"}


@pytest.fixture
def client() -> TestClient:
    app = create_app(load_config(Path("config.demo.toml")), clock=ManualClock(DAYTIME))
    return TestClient(app)


def test_health_ok(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_status_reports_mode_and_sources(client: TestClient) -> None:
    body = client.get("/api/status").json()
    assert body["mode"] == "demo"
    assert set(body["sources"]) == {"sun", "environment", "sky"}
    assert body["sources"]["sun"]["status"] == "ok"


def test_reading_envelope_shape(client: TestClient) -> None:
    body = client.get("/api/sun").json()
    assert set(body) == {"status", "measured_at", "value"}
    assert body["status"] == "ok"
    assert set(body["value"]) == {"azimuth", "elevation", "is_daytime"}
    assert body["value"]["is_daytime"] is True


def test_all_readings_return_200_with_status(client: TestClient) -> None:
    for path in ["/api/sun", "/api/environment", "/api/sky", "/api/risk"]:
        response = client.get(path)
        assert response.status_code == 200, path
        assert "status" in response.json(), path


def test_recommendation_envelope(client: TestClient) -> None:
    body = client.get("/api/recommendation").json()
    assert set(body) >= {"mode", "expected_yield", "risk_level", "yield_priority",
                         "sky_condition", "sky_status", "dual_axis", "single_axis", "rationale"}
    assert set(body["dual_axis"]) == {"azimuth", "tilt"}


def test_scenario_storm_is_safe(client: TestClient) -> None:
    body = client.post("/api/demo/scenario", json=STORM).json()
    rec = body["recommendation"]
    assert body["applied"] is True
    assert rec["mode"] == "safe"
    assert rec["risk_level"] == "severe"


def test_scenario_calm_tracks(client: TestClient) -> None:
    rec = client.post("/api/demo/scenario", json=CALM).json()["recommendation"]
    assert rec["mode"] == "track"
    assert rec["risk_level"] == "low"
    assert rec["expected_yield"] == "high"


def test_scenario_seeds_risk_immediately(client: TestClient) -> None:
    # The whole point of scenario injection: risk reflects the pattern at once, no waiting (§8).
    client.post("/api/demo/scenario", json=STORM)
    risk = client.get("/api/risk").json()
    assert risk["status"] == "ok"
    assert risk["value"]["level"] == "severe"
    assert risk["value"]["tendency_hpa_3h"] < 0


def test_caution_flips_with_yield_priority(client: TestClient) -> None:
    client.post("/api/demo/scenario", json=CLEAR_FALLING)  # HIGH risk + clear → CAUTION
    safety = client.get("/api/recommendation", params={"yield_priority": "safety"}).json()
    energy = client.get("/api/recommendation", params={"yield_priority": "energy"}).json()
    assert safety["mode"] == "caution" and energy["mode"] == "caution"
    assert "Retracting" in safety["rationale"]
    assert "Proceeding" in energy["rationale"]


def test_invalid_yield_priority_is_rejected(client: TestClient) -> None:
    assert client.get("/api/recommendation", params={"yield_priority": "nonsense"}).status_code == 422


def test_refresh_returns_status(client: TestClient) -> None:
    response = client.post("/api/refresh")
    assert response.status_code == 200
    assert response.json()["mode"] == "demo"


def test_list_curated_scenarios(client: TestClient) -> None:
    body = client.get("/api/demo/scenarios").json()
    names = {s["name"] for s in body}
    assert {"calm_clear", "storm_incoming", "clear_but_falling"} <= names
    assert all({"name", "description", "pressure_pattern", "sky"} == set(s) for s in body)


def test_apply_scenario_by_name(client: TestClient) -> None:
    body = client.post("/api/demo/scenario", json={"name": "storm_incoming"}).json()
    assert body["applied"] is True
    assert body["scenario"] == "storm_incoming"
    assert body["recommendation"]["mode"] == "safe"


def test_unknown_scenario_name_rejected(client: TestClient) -> None:
    response = client.post("/api/demo/scenario", json={"name": "nope"})
    assert response.status_code == 422


def test_scenario_requires_name_or_inline(client: TestClient) -> None:
    assert client.post("/api/demo/scenario", json={}).status_code == 422
