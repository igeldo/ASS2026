"""A guided scenario tour — the most convincing way to *see* the assistant work (§4).

It builds the demo app in-process with a fixed **midday** clock (so the sun is up and every
scenario produces a meaningful recommendation, not REST-at-night), then walks through each curated
scenario via the real REST API and prints what came back: risk, expected yield, mode, angles and
the plain-language rationale. It also shows the discretionary CAUTION case resolving both ways
under `yield_priority`.

Run it (no server or hardware needed):

    .venv/bin/python demo/tour.py
"""

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from solar.api.app import create_app
from solar.clock import ManualClock
from solar.config import load_config

# A fixed daytime instant so the tour looks the same whenever it is run.
MIDDAY = datetime(2026, 7, 1, 11, 0, tzinfo=timezone.utc)
RULE = "─" * 78


def show_recommendation(rec: dict[str, object], cloud_type: str | None = None) -> None:
    dual, single = rec["dual_axis"], rec["single_axis"]
    print(f"    risk = {str(rec['risk_level']).upper():8}  "
          f"yield = {str(rec['expected_yield']).upper():7}  "
          f"→  MODE = {str(rec['mode']).upper()}")
    if rec["sky_condition"] is not None:
        print(f"    sky  = {rec['sky_condition']}  (cloud genus: {cloud_type or '—'})")
    print(f"    dual-axis:  az {dual['azimuth']:6.1f}°  tilt {dual['tilt']:4.1f}°     "
          f"single-axis: az {single['azimuth']:6.1f}°  tilt {single['tilt']:4.1f}°")
    print(f"    → {rec['rationale']}")


def main() -> None:
    client = TestClient(create_app(load_config(Path("config.demo.toml")), clock=ManualClock(MIDDAY)))

    print(RULE)
    print("  SOLAR ORIENTATION ASSISTANT — scenario tour (simulated sources, midday)")
    print(RULE)

    scenarios = client.get("/api/demo/scenarios").json()
    for scenario in scenarios:
        name = scenario["name"]
        body = client.post("/api/demo/scenario", json={"name": name}).json()
        sky = client.get("/api/sky").json()  # the genus (e.g. "Cb") lives in the sky reading
        print(f"\n▶ {name} — {scenario['description']}")
        show_recommendation(body["recommendation"], cloud_type=(sky["value"] or {}).get("cloud_type"))

    # The discretionary case: same state, different caller priority (§10).
    print(f"\n{RULE}")
    print("  CAUTION resolves by the caller's yield_priority (same state, different appetite):")
    print(RULE)
    client.post("/api/demo/scenario", json={"name": "clear_but_falling"})
    for priority in ("safety", "energy"):
        rec = client.get("/api/recommendation", params={"yield_priority": priority}).json()
        print(f"\n▶ clear_but_falling  ·  yield_priority = {priority}")
        show_recommendation(rec)

    print(f"\n{RULE}")
    print("  Tip: this is the same pipeline the REST API serves. Start the service with")
    print("  `SOLAR_CONFIG=config.demo.toml python -m solar` and explore it at /docs.")
    print(RULE)


if __name__ == "__main__":
    main()
