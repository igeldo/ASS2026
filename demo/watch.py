"""Watch a *running* assistant live: poll the REST API and print each result (§4).

Where ``tour.py`` builds the app in-process and walks every scenario once, this script talks
to the real HTTP server — start it first (``python -m solar --config config.demo.toml``), then:

    .venv/bin/python demo/watch.py                     # poll every 60 s
    .venv/bin/python demo/watch.py --interval 10       # faster, for a live audience
    .venv/bin/python demo/watch.py --interval 10 --cycle   # also rotate the curated scenarios

With ``--cycle`` (demo mode only) each poll first applies the next curated scenario, so the
screen visibly walks through the risk levels while the server keeps running. Without it, the
script just observes — which is all it can do against a *live* Pi, where no scenario endpoint
exists (§8).

Uses only the standard library (``urllib``), so it runs on any machine with Python — no
project install needed. ``print`` (not ``logging``) is correct here: the text *is* the UI.
"""

import argparse
import itertools
import json
import time
import urllib.error
import urllib.request
from typing import Any, Iterator

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def fetch(base_url: str, path: str) -> dict[str, Any]:
    """GET ``<base_url><path>`` and decode the JSON body."""
    with urllib.request.urlopen(f"{base_url}{path}", timeout=5) as response:
        return json.load(response)  # type: ignore[no-any-return]


def apply_scenario(base_url: str, name: str) -> None:
    """POST the named curated scenario (demo mode only)."""
    request = urllib.request.Request(
        f"{base_url}/api/demo/scenario",
        data=json.dumps({"name": name}).encode(),
        headers={"content-type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=5).close()


def scenario_names(base_url: str) -> Iterator[str]:
    """The curated scenario names, repeated forever (for ``--cycle``)."""
    listed = fetch(base_url, "/api/demo/scenarios")
    return itertools.cycle(entry["name"] for entry in listed)


def show(base_url: str, scenario: str | None) -> None:
    """Print one timestamped snapshot of sun, sky, risk and the recommendation."""
    sun = fetch(base_url, "/api/sun")["value"]
    sky = fetch(base_url, "/api/sky")
    risk = fetch(base_url, "/api/risk")["value"]
    rec = fetch(base_url, "/api/recommendation")

    stamp = time.strftime("%H:%M:%S")
    header = f"[{stamp}]"
    if scenario is not None:
        header += f"  scenario → {scenario}"
    print(header)

    sky_text = "unavailable"
    if sky["value"] is not None:
        genus = f", genus {sky['value']['cloud_type']}" if sky["value"]["cloud_type"] else ""
        sky_text = f"{sky['value']['condition']} ({sky['value']['confidence']:.2f}{genus})"
    tendency = risk["tendency_hpa_3h"]
    tendency_text = "n/a" if tendency is None else f"{tendency:+.1f} hPa/3h"

    print(f"  sun az {sun['azimuth']:6.1f}°  elev {sun['elevation']:5.1f}°   "
          f"sky {sky_text}   risk {risk['level'].upper()} ({tendency_text})")
    print(f"  → {rec['mode'].upper()}  "
          f"(dual-axis az {rec['dual_axis']['azimuth']:.1f}° tilt {rec['dual_axis']['tilt']:.1f}°, "
          f"single-axis tilt {rec['single_axis']['tilt']:.1f}°)")
    print(f"  → {rec['rationale']}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Poll a running Solar Orientation Assistant.")
    parser.add_argument("--url", default=DEFAULT_BASE_URL, help="base URL of the running service")
    parser.add_argument("--interval", type=float, default=60.0, help="seconds between polls")
    parser.add_argument("--cycle", action="store_true",
                        help="apply the next curated scenario before each poll (demo mode only)")
    args = parser.parse_args()

    print(f"Watching {args.url} every {args.interval:g}s — Ctrl+C to stop.\n")
    cycling = args.cycle
    names = None
    while True:
        try:
            if cycling and names is None:  # (re)fetch lazily, so a late-starting server is fine
                names = scenario_names(args.url)
            current = next(names) if names is not None else None
            if current is not None:
                apply_scenario(args.url, current)
            show(args.url, current)
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and cycling:
                print("This server has no demo scenario endpoint (live mode?) — "
                      "continuing without --cycle.\n")
                cycling, names = False, None
            else:
                print(f"[{time.strftime('%H:%M:%S')}]  HTTP {exc.code} from the service — retrying\n")
        except (urllib.error.URLError, OSError) as exc:
            print(f"[{time.strftime('%H:%M:%S')}]  service not reachable ({exc}) — retrying\n")
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("stopped.")
