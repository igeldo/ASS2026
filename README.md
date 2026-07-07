# Solar Orientation Assistant

> The full pipeline runs
> end-to-end in demo mode — REST API, sun position, pressure-based storm risk, the recommendation
> policy, and the trained clear/cloudy sky model — with `pytest` green and a clean `mypy` run.
> Live operation has been **brought up and verified on a Raspberry Pi 4** (real BME680 + USB camera,
> live model inference, REST API serving). Remaining work: field tuning and model/data refinement.
> See [`REQUIREMENTS.md`](REQUIREMENTS.md) and [`deploy/README.md`](deploy/README.md).

An advisory solar-panel orientation assistant for a Raspberry Pi 4. From a configured location
and the current time it computes the **sun's angle**; a fixed sun-facing camera + a small ML
model judge whether the sky is **clear or cloudy**; a BME680 sensor's **pressure tendency**
drives a **storm-risk** assessment. It serves an **angle recommendation + risk assessment** over
a **REST API**. It is *advisory only* — it never moves the panel.

The full, agreed scope lives in
[`REQUIREMENTS.md`](REQUIREMENTS.md); design notes for contributors are in
[`CLAUDE.md`](CLAUDE.md).

## Quick start — demo mode (no hardware)
**For examiners and first-time users: no Raspberry Pi, sensor, or camera required.** Demo mode
simulates the hardware and runs the *real* trained model on real sky photos. You need only
**Python 3.11+** (check with `python3 --version`). From the project root:
```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"                     # the app + TFLite runtime + test tools
.venv/bin/python -m solar --config config.demo.toml   # starts the REST API on port 8000
```
In a second terminal, query the running service (interactive docs at <http://127.0.0.1:8000/docs>):
```bash
curl localhost:8000/api/recommendation
curl -X POST localhost:8000/api/demo/scenario \
  -H 'content-type: application/json' -d '{"name":"storm_incoming"}'   # → SEVERE risk, SAFE mode
```
Prefer no server? `.venv/bin/python demo/tour.py` walks the whole decision pipeline in-process
(pinned to midday) and prints risk → yield → mode → rationale for every scenario. Run the test
suite with `.venv/bin/pytest`. More detail — scenarios, the live watcher, the night-time caveat —
is under [Run the demo](#run-the-demo-no-hardware) below.

## How it works (in one breath)
A long-lived service runs two decoupled halves (see REQUIREMENTS §2):
- a **background sampler** reads each source on its own timer into an in-memory "latest state"
  (BME680 ~5 s; camera + ML ~1 min — the expensive step, deliberately throttled);
- the **REST API** never samples on request — it returns the cached latest state with a
  measurement timestamp, so reads are fast and predictable.

The recommendation combines three inputs: **sun angle** (math), a **sky qualifier** (the reward,
from the camera/ML) and **risk** (the downside, from the pressure tendency).

## Requirements
- Python **3.11+** (uses the stdlib `tomllib`).
- Off-Pi (dev/demo): no hardware needed.
- On the Pi (live mode): a TFLite runtime (`ai-edge-litert`, or `tflite-runtime` on older Pi OS —
  the app auto-detects), BME680 + camera drivers, and a trained `model.tflite` (see *ML model*
  below). Exact install commands are in [`deploy/README.md`](deploy/README.md).

## Install
```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"      # dev tools: pytest, mypy, httpx
```
For a live deployment on the Raspberry Pi, the runtime dependencies differ by Pi OS version and
camera type — see [`deploy/README.md`](deploy/README.md) §3 for the exact, tested install commands.

## Run the demo (no hardware)
Demo mode runs the whole pipeline on a laptop: simulated sensor + camera, and the **real trained
model classifying real sky photos** (`demo/scenarios/images/` — a genuine clear sky and a genuine
CCSN cumulonimbus). If no TFLite runtime is installed it falls back, with a loud log line, to a
brightness heuristic.
```bash
.venv/bin/python -m solar --config config.demo.toml
#   or:  SOLAR_CONFIG=config.demo.toml .venv/bin/python -m solar
```
Then explore the API (interactive docs at <http://127.0.0.1:8000/docs>):
```bash
curl localhost:8000/api/recommendation
curl "localhost:8000/api/recommendation?yield_priority=energy"

# Scenarios (demo only): list the curated ones, then apply one by name to walk the risk levels.
curl localhost:8000/api/demo/scenarios
curl -X POST localhost:8000/api/demo/scenario \
  -H 'content-type: application/json' -d '{"name":"storm_incoming"}'   # → SEVERE risk, SAFE
```

**Watch it live** — polls the running server and prints a snapshot every interval; `--cycle`
rotates the curated scenarios so risk levels and recommendations change while you watch:
```bash
.venv/bin/python demo/watch.py --interval 10 --cycle
```

**Or see everything at once** — a guided tour that builds the app in-process (pinned to midday,
no server needed) and walks every curated scenario, printing risk → yield → mode → rationale:
```bash
.venv/bin/python demo/tour.py
```
> Note: the *server's* recommendation follows the real sun, so at night every mode is `REST`
> (nothing to gain). Run it during local daylight to see `TRACK` / `CAUTION` / `SAFE` — or use
> `tour.py`, which pins the clock to midday for exactly this reason.

## API endpoints (all JSON; see REQUIREMENTS §8)
| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Liveness (503 only if fundamentally broken). |
| `GET /api/status` | Mode, per-source freshness, failure counts, last-sample times. |
| `GET /api/sun` | Sun azimuth, elevation, daytime flag. |
| `GET /api/environment` | Temperature, humidity, pressure, gas resistance. |
| `GET /api/sky` | Sky condition + confidence. |
| `GET /api/risk` | Risk level, pressure tendency, how much history backs it, human-readable reasons. |
| `GET /api/recommendation` | Mode, expected yield, risk, both angle variants, rationale. Optional `?yield_priority=safety\|energy`. |
| `POST /api/refresh` | Force an immediate sampling cycle. |
| `POST /api/demo/scenario` | **Demo only:** inject a scenario (pressure pattern + sky). |

Every per-source reading uses the same envelope — a `status` (`ok` / `stale` / `unavailable`),
a `measured_at` timestamp, and a `value` (`null` when unavailable, never faked). Readings return
HTTP 200 with the status *in the body* (REQUIREMENTS §11).

## Configuration
A TOML file, validated at startup (fail-fast). Copy [`config.example.toml`](config.example.toml)
to `config.toml` and edit it, or point `SOLAR_CONFIG` at another file. Settings: location,
mode, sample intervals, panel geometry, default `yield_priority`, API host/port (REQUIREMENTS §15).

## Tests & type checks
```bash
.venv/bin/pytest        # unit + randomized-invariant + integration (demo via TestClient)
.venv/bin/mypy solar    # clean type check
```
With the `dev` extra installed, the suite also runs the **real `model.tflite`** through the
runtime classifier off-Pi (via `ai-edge-litert`); those tests skip if no LiteRT runtime is present.

## Documentation
- [`ARCHITECTURE.md`](ARCHITECTURE.md) — the architecture at a glance: diagrams of the two halves
  and the decision pipeline, component map, and how the demo scenarios work.
- [`TEXTBOOK.md`](TEXTBOOK.md) — a self-study walkthrough of the whole project for a Java developer
  new to Python: every concept explained, code read in detail, with a glossary.
- [`REQUIREMENTS.md`](REQUIREMENTS.md) — the agreed scope and design decisions.

## Deploying to the Raspberry Pi (live mode)
See [`deploy/README.md`](deploy/README.md) for the hardware setup, the `systemd` service unit, and
bring-up steps. (Live mode is code-complete but not yet run on physical hardware.)

## The ML model
The sky classifier is a `SkyClassifier` interface with two implementations: the **TFLite**
classifier that runs the trained model (on the Pi, and in demo mode on a laptop via desktop
TFLite wheels), and a brightness-based **simulated** classifier used by unit tests and as the
demo fallback when no runtime is installed.

The real model (`model.tflite`, provided separately) is a frozen MobileNetV2 + small head, transfer-trained
on **12 classes** — `clear` (free-licensed Wikimedia sky photos: category-sourced, pixel-screened
for genuinely cloudless sky, audited by eye) + the 11 CCSN cloud genera. At runtime the genus is
collapsed to **clear/cloudy** for the recommendation (held-out accuracy **~99%**) and the
predicted genus rides along as read-only **context** in `/api/sky` (genus accuracy ~45%, context
only — never acted on). The two demo images are held out of training. Storm risk stays owned by
the BME680 (§9).

Everything to reproduce the model — data sources, provenance, and the train/evaluate scripts —
lives in [`training/`](training/README.md); it uses full TensorFlow and is kept entirely separate
from the runtime (the Pi only needs `tflite-runtime`). In live mode, a missing `model.tflite`
fails fast at startup.

## License & data
- **Code:** MIT (see [`LICENSE`](LICENSE)).
- **Model (`model.tflite`):** trained by this project on free-licensed data — the CC0
  [CCSN cloud database](https://doi.org/10.7910/DVN/CADDPD) plus free-licensed Wikimedia Commons
  sky photos (per-image provenance in
  [`training/clear_sky_provenance.csv`](training/clear_sky_provenance.csv)) — from Apache-2.0
  MobileNetV2 ImageNet weights (Keras).
- **Committed demo images:** CC0/public domain (see their provenance rows).
- **Training datasets:** not part of the repository (git-ignored); fetch them with the scripts
  in [`training/`](training/README.md).

## Project layout
The package layout mirrors the architecture (see [`ARCHITECTURE.md`](ARCHITECTURE.md)):
```
solar/
  domain/         pure logic: models, sun, risk, sky, recommendation (no I/O, no threads)
  adapters/       the hardware/ML surface: 3 ports (base.py) + real / simulated / tflite
  api/            FastAPI app, routes (Controller), response schemas (View)
  *.py            lifecycle & wiring: __main__, config, clock, errors, state, sampler,
                  factory, demo
demo/             tour.py (in-process walkthrough), watch.py (live poller),
                  scenarios/images/ (real sky photos used by demo mode)
tests/            pytest suite
training/         model training pipeline (separate from the runtime; full TensorFlow)
```
