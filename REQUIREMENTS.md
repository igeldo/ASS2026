# Requirements — Solar Orientation Assistant

Status: draft (in active refinement)

## 1. Vision
An intelligent orientation assistant for a solar panel. From a configured location and
the current time it computes the sun's angle; a fixed camera aimed at the sun's arc, with
a machine-learning model, evaluates whether the sun is clear or obscured by cloud; a
BME680 (Adafruit 3660) sensor provides environmental data for storm/danger warning. The
system outputs an **angle recommendation** and a **risk assessment** over a **REST API**.
It runs on a Raspberry Pi 4 (4 GB) and is *advisory* — it does not move the panel itself.

## 2. Operating model (how the system works)
The Pi runs one long-lived service with two clearly separated halves:

1. **Background sampler** — on timers, gathers data into an in-memory "latest state":
   - BME680 read every **~5 s** (cheap) — feeds environment + risk trend.
   - Camera capture + **ML inference every ~1 min** (the cost-dominant step; deliberately
     throttled, never per-request).
   - Sun position — pure math, recomputed on demand / each cycle.
2. **REST API** — never captures or runs inference on request. It returns the **latest
   cached state with a measurement timestamp**. A `refresh` endpoint can force a cycle.

This decouples expensive acquisition (slow, periodic) from cheap querying (fast reads of
last-known state), bounds the AI cost, and keeps API responses fast and predictable.

The recommendation is composed from three inputs:
- **Sun angle** (where to point) — from time + location (deterministic math).
- **Sky qualifier** (the reward) — from the camera + ML (clear → high yield; cloudy → low).
- **Risk** (the downside) — from the BME680 pressure tendency.

## 3. Hardware & deployment
- Raspberry Pi 4 (4 GB), Raspberry Pi OS (Bookworm; Python 3.11+).
- Bosch BME680 environment sensor (Adafruit 3660), via I2C.
- Camera (Pi Camera Module or USB), **fixed, aimed at the sun's arc**.
- **Connectivity:** the Pi is tethered to the development computer by a single **USB-C cable
  in gadget mode** — that one cable carries both power and data, and the Pi exposes the REST
  API at a fixed local address over that link (no Wi-Fi / open network required).
- Runs as a long-lived service.

## 4. Operational modes
- **Live mode** — real BME680 + camera on the Pi.
- **Demo / simulation mode** — runs on curated inputs (real sky photos — a clear sky and a CCSN
  cumulonimbus — plus simulated BME680 readings from the scenario patterns) fed through the same
  pipeline and REST API, normally with the **real trained model** doing the classification
  (TFLite runtimes have desktop wheels; loud fallback to a brightness heuristic if none is
  installed). Runnable entirely on a laptop, requires no hardware and no specific weather, and
  **doubles as an integration test** of the full pipeline (image → ML → sky condition;
  sensor → risk; → recommendation).
- **Scenario tour** — a demo-only control endpoint (`POST /api/demo/scenario`, §8) injects a
  curated or generated scenario (pressure pattern + sky image) as *state*, driving the system
  through each risk level and recommendation on demand (no real-time wait, and no time
  compression — which wouldn't align with the camera's real-time capture anyway).
- **Development** happens off-Pi first (demo mode), then deploys to the Pi.

## 5. Functional requirements
- **FR1 — Sun position:** from configured location (lat/lon) + current time, compute sun
  elevation and azimuth.
- **FR2 — Sky/cloud evaluation:** capture a camera image and classify whether the sun is
  clear or obscured (sky condition) with an ML model.
- **FR3 — Environment reading:** read temperature, humidity, pressure and gas resistance
  from the BME680.
- **FR4 — Risk assessment:** derive a storm/danger risk level from the 3-hour pressure tendency
  (§9), with human-readable reasons.
- **FR5 — Angle recommendation:** produce a recommended orientation, qualified by sky condition
  and risk, weighing reward against risk per the policy in §10. *Advisory only — no actuation.*
  - **Conventions:** azimuth in compass degrees (0°=N, 90°=E, 180°=S, 270°=W); tilt in degrees
    from horizontal (0°=flat, 90°=vertical).
  - **Two variants, both returned:** *dual-axis* (point straight at the sun: azimuth = sun
    azimuth, tilt = 90° − elevation) and *single-axis* (optimal tilt for the panel's configured
    fixed azimuth — a different, slightly richer calculation, not just the dual-axis tilt).
  - **Assessment vs decision:** the risk *level* (§9) is a pure measurement; the recommendation
    applies *policy* on top (§10). Sky is reward context, never a safety authority.
- **FR6 — REST API:** expose the cached latest state — sun position, environment, sky
  condition, risk, and the combined recommendation — plus health/status, as JSON.
- **FR7 — Periodic sampling:** acquire data on background timers (per §2), decoupled from
  API requests; serve last-known values with timestamps.
- **FR8 — Configuration:** location, sampling intervals, mode (live vs demo, incl. the demo
  dataset path), panel geometry (fixed azimuth + optional tilt limits, for the single-axis
  recommendation), and the **default** `yield_priority` (energy-first vs safety-first;
  overridable per request, §10) are configurable (mechanism in §15).
- **FR9 — Graceful failure:** a failure in one data source degrades that source to stale /
  unavailable without crashing the service or affecting the others (per §11).

## 6. Non-functional requirements
- **NFR1 — Pi-compatible:** every dependency runs on ARM / Pi 4; the ML model runs on
  TensorFlow Lite (`tflite-runtime`), not full TensorFlow.
- **NFR2 — Performance-aware:** one ML inference per minute and API reads in well under a
  second on the Pi.
- **NFR3 — Understandable & owned:** code favours clarity and few lines over feature count;
  no unexplained "magic". See CLAUDE.md.
- **NFR4 — Tested:** core logic covered by pytest; hardware abstracted so tests (and demo
  mode) run off-Pi.
- **NFR5 — Typed:** type hints throughout; a clean mypy run.
- **NFR6 — Logged:** stdlib `logging`, not `print`.
- **NFR7 — English** for code, comments, docs and identifiers.

## 7. AI integration
- **Task:** from a sun-facing camera frame, classify the sky as **clear vs cloudy** — a coarse,
  robust judgement used for the expected-yield qualifier, **not** for storm prediction.
- **Model (built):** a frozen, ImageNet-pretrained **MobileNetV2** (Apache-2.0) feature extractor
  with a small softmax head, transfer-trained off-Pi and exported to a dynamic-range-quantized
  TensorFlow Lite model (`model.tflite`, ~2.5 MB), committed and run on the Pi. Training scripts,
  data sources and provenance live in `training/`.
- **Classes & data — "A1+context":** CCSN provides only *cloudy* images (11 cloud genera, CC0),
  so the **clear** class is sourced separately from **free-licensed** (CC0/PD/CC BY/CC BY-SA)
  sky photos in curated Wikimedia Commons categories, pixel-screened for sky content and audited
  by eye (per-image provenance recorded in `training/clear_sky_provenance.csv`; the dataset is
  used locally only, never redistributed).
  The model therefore predicts **12 classes** (clear + the 11 genera). At runtime the genus is
  **collapsed to clear/cloudy for the decision** (the robust signal) and the predicted genus is
  reported as **read-only context** in `/api/sky` — it never affects the recommendation.
- **Stormy cloud (deferred, "A2"):** CCSN includes cumulonimbus/nimbostratus, so a "stormy" class
  could later be promoted from context to *corroboration* that may only **raise** risk, never
  lower it (§9) — no retraining needed. The camera is never the primary storm signal.
- **Use:** the (collapsed) sky condition sets the expected yield (the reward weighed in §10).
- **Smoothing:** a short in-memory rolling window of recent classifications is reduced to a
  majority/smoothed value, so one noisy frame can't flap the recommendation.
- **Budget:** single-image inference on the Pi 4 CPU in well under a second.
- **Reliability stance & held-out check:** the decision-relevant **clear-vs-cloudy** accuracy is
  **~99%** on a held-out split; the 12-class genus accuracy is **~45%** (single-frame genus is
  hard from a frozen-base head) — acceptable because the genus is context-only, never acted upon.
  The first clear set was search-sourced and turned out ~98% non-sky on visual audit (the metric
  looked fine while measuring the wrong task) — it was rebuilt from curated Commons categories
  with a pixel screen and a manual audit (see `training/README.md`). Known accepted limitation:
  thin-cirrus skies sit near the clear/cloudy boundary and count as *cloudy*, which can only
  underestimate yield (the conservative direction), never risk. The ML is one of three inputs
  (sun = math, risk = sensor), advisory-only, and reports confidence.

## 8. Proposed REST API (to confirm)
All responses JSON; every reading carries a `status` (ok / stale / unavailable) and a
measurement timestamp (per §11).
- `GET /api/health` — liveness (503 only if the service is fundamentally broken).
- `GET /api/status` — mode (live/demo), per-source freshness + failure counts, last-sample times.
- `GET /api/sun` — sun azimuth, elevation, daytime flag.
- `GET /api/environment` — temperature, humidity, pressure, gas resistance.
- `GET /api/sky` — sky condition + confidence.
- `GET /api/risk` — risk level + reasons.
- `GET /api/recommendation` — primary endpoint: mode, risk, sky qualifier, expected yield, the
  rationale, and both angle variants (dual-axis and single-axis) in one shared response. Accepts
  an optional `yield_priority` query parameter (default from config, §10).
- `POST /api/refresh` — force an immediate sampling cycle.
- `POST /api/demo/scenario` — **demo mode only:** load a curated or freshly-generated scenario
  (pressure pattern + sky image) into the simulated sources, seeding the pressure window so risk
  reflects it immediately. Absent in live mode (never inject fake readings into a live advisory).

## 9. Risk logic (assessment)
Storm risk comes **solely from the BME680 pressure tendency** — the strongest, best-grounded
signal — using the standard synoptic categories. Anchored in meteorological convention, not
invented. The camera never drives risk: a clear sky is **not** a safety signal (storms move
faster than the overhead sky, and the fixed camera sees only a narrow slice at the sun, so a
front can build out of view), so the camera is *asymmetric* — a future "stormy" class may only
**raise** the level, never lower it.

**Metric:** pressure *tendency* = change over the trailing ~3 hours (the standard synoptic
period), from a 3-hour rolling window, in hPa/3h. Needs a minimum span (~30 min) of data to be
valid; below that — or when the sensor is stale/unavailable (§11) — the level is `UNKNOWN`
(never treated as `LOW`).

**Levels** (`UNKNOWN` < `LOW` < `ELEVATED` < `HIGH` < `SEVERE`), by falling tendency:

| Falling tendency (hPa / 3h) | Level | Synoptic term |
|---|---|---|
| steady/rising, or < 1.6 | LOW | steady / falling slowly |
| 1.6 – 3.5 | ELEVATED | falling |
| 3.6 – 6.0 | HIGH | falling quickly |
| > 6.0 | SEVERE | falling very rapidly (gale) |

- **HIGH / SEVERE** are the storm levels that drive the safe override via the §10 matrix.
- The level reports **human-readable reasons** (e.g. "pressure falling 4.2 hPa/3h").
- Temperature, humidity and gas resistance are **reported as context** but do **not** set the
  level — humidity is a weak storm signal, and absolute pressure is altitude-dependent without
  sea-level reduction. One concrete, defensible metric drives the level.
- Bands follow standard synoptic pressure-tendency convention; fine-tune only if field data warrants.

## 10. Recommendation policy (the decision layer)
Turns the pure inputs into advice by weighing **reward (expected yield) against risk**. Kept
separate from §9 (assessment) so policy can change without touching how risk is measured.

- **Expected yield (the reward):** `NONE` (night — sun below horizon), `LOW` (daytime but sky
  cloudy, or sun very low), `HIGH` (daytime, clear sky, sun reasonably high).
- **Decision matrix** (risk × yield → mode):

| Risk ↓ \ Yield → | NONE (night) | LOW (cloudy) | HIGH (clear) |
|---|---|---|---|
| LOW / ELEVATED | REST | TRACK | TRACK |
| HIGH | REST | SAFE | CAUTION |
| SEVERE | REST | SAFE | SAFE |
| UNKNOWN | REST | CAUTION | CAUTION |

- **Modes:** `TRACK` (deploy, face the sun), `SAFE` (retract to protective flat position),
  `REST` (night — nothing to gain; parked, which also serves as the safe position and is noted
  if risk is HIGH/SEVERE), `CAUTION` (risky but potentially worthwhile — *discretionary*).
- **`CAUTION` is resolved by `yield_priority`:** energy-first → proceed (behave like TRACK, but
  flag the risk in the rationale); safety-first → retract (behave like SAFE).
- **`yield_priority` is supplied per request** as a query parameter on `/api/recommendation` —
  the caller's risk appetite is a per-call preference, not a deployment constant; if omitted it
  falls back to the configured default (default: safety-first). Re-resolving under a different
  priority is free, since the recommendation is computed from cached state.
- **Floor & blindness:** `SEVERE` always retracts regardless of yield; `UNKNOWN` risk never
  confidently deploys (`CAUTION` at most) and the rationale flags the blind storm guard (§11).
- The output also carries a plain-language **rationale**, e.g. *"Risky, but the sky is clear —
  proceed if energy generation is a priority."*

## 11. Failure handling
Principle: the sampler **degrades gracefully** and the API **never fabricates data**.

- **Three freshness states per source** (sun / environment / sky):
  - `ok` — last sample succeeded within its freshness window.
  - `stale` — last-good value is still served, but it has aged past the threshold (a failed or
    missed sample simply doesn't update the timestamp, so the value ages into stale on its own).
  - `unavailable` — no good value yet (e.g. failed since startup) → the value is `null`, not faked.
- **Freshness threshold** per source, derived from its sample interval (≈3× interval; ~15 s for
  the BME680, ~3 min for the ML), configurable.
- **Sampler resilience:** each source is read in its own `try/except`; a failure is logged,
  increments a per-source failure counter, and leaves the last-good state intact — one failing
  source never crashes the loop or blocks the others.
- **Exceptions (M6 tie-in):** a small custom hierarchy — `SensorError`, `CameraError`,
  `ModelError` under a base `AcquisitionError` — raised by the adapters and caught specifically
  by the sampler (no bare `except`).
- **Startup vs runtime:** invalid config, or a missing model in live mode, **fails fast** at
  startup with a clear message (the service can't run meaningfully). Runtime read failures
  **degrade gracefully** to stale / unavailable.
- **HTTP convention:** always **200** with an explicit `status` field, even when stale or
  unavailable — the response envelope keeps the same shape, which is simpler for clients than
  per-resource error codes. *Rationale:* a status code describes the request outcome, not data
  freshness; for an internal, single-consumer API serving aggregate (partially-degradable) data
  a consistent envelope beats precise per-resource codes — were this ever exposed externally,
  precise codes (e.g. 503 + `Retry-After`) would be preferable to suit gateways/monitoring.
  (`/api/health` is the one exception: 503 when fundamentally broken.)
- **Recommendation degradation:**
  - Sun ≈ never fails (pure math) → always available.
  - Sky stale/unavailable → `expected_yield = "unknown"`; the angle is still computed; the
    rationale notes the sky data is stale.
  - Environment/risk stale/unavailable → **risk = `UNKNOWN`, never `LOW`** (a blind sensor is
    not a safe sensor); SAFE cannot trigger on unknown, but the rationale flags that the storm
    guard is blind.

## 12. Curriculum coverage (topics to demonstrate)
| Module | Topic | Where in this project |
|---|---|---|
| M3 | Inheritance & polymorphism | Hardware adapters (real vs simulated) behind a shared interface |
| M6 / OOP | Error handling | Custom exception hierarchy + graceful degradation (§11) |
| M5 | Design patterns, MVC, Pythonic idioms | MVC layering + the scheduled-sampler/cached-state pattern |
| M7 | Typing & mypy | NFR5 |
| M8 | Tooling: deps, pytest, docstrings, logging | NFR4, NFR6 |
| M3 + hard req | REST API | FR6 |

## 13. Architecture & decisions
- **MVC (given):** Model = domain logic + data models; Controller = REST handlers; View = JSON.
- **Hardware abstraction:** each device behind a small interface with a *real* (Pi) and a
  *simulated* (dev/demo) implementation — lightweight ports-and-adapters, used where it earns
  its keep.
- **Resolved:**
  - **Web framework** — FastAPI (typed; free interactive `/docs`; pairs naturally with the typing requirement).
  - **ML** — clear/cloudy via MobileNetV2 transfer-trained on CC0 CCSN, exported to TFLite; storm
    risk owned by the BME680, not the camera (§7, §9). Training deferred to the build phase.
  - **Sun position** — use the small pure-Python `astral` library (no hand-rolled trig).
  - **Demo/training data** — CCSN (CC0, redistributable); SWIMCAT/SWINySEG avoided (CC BY-NC).
  - **Risk bands** — standard synoptic pressure-tendency convention (§9).
- **Still open (minor, for the build phase):**
  - Fine-tune the §9 bands only if field data warrants.
  - Ratify the §8 endpoint list in code.

## 14. Runtime state & logging
- **State is in RAM only** — two small rolling windows (`collections.deque`): a **3-hour** window
  of BME680 readings for the pressure tendency (§9), and recent sky classifications for smoothing.
  Total size is kilobytes.
- **No database / SD-card writes** — frequent small writes wear the flash card and risk
  corruption on power loss; RAM avoids this.
- **Logging** uses the stdlib `logging` module to the console; when run as a service on the Pi,
  the system journal (journald) captures and rotates it. We do not manage log files ourselves.
- **Accepted limitation:** on restart/power loss the rolling windows reset — a valid risk level
  returns after ~30 min, and the pressure window is fully populated after 3 h.

## 15. Configuration
- **Mechanism:** a TOML file (`config.toml`) parsed with the stdlib `tomllib` (Python 3.11+, no
  extra dependency), loaded once at startup into a small **frozen dataclass**. A documented
  `config.example.toml` is committed; its placeholder location is clearly marked as not real data.
- **Validation (fail-fast, M6):** the loader checks values — latitude/longitude ranges, positive
  intervals, `mode ∈ {live, demo}`, demo paths present in demo mode — and raises a clear error at
  startup if anything is wrong (the service never starts on bad config, §11).
- **Settings:** `[location]` latitude, longitude · `[mode]` source (live|demo) · `[demo]`
  images_dir, readings_file · `[sampling]` bme680_seconds, ml_seconds · `[panel]` fixed_azimuth,
  min_tilt, max_tilt · `[recommendation]` default_yield_priority (safety|energy) · `[api]` host, port.
- **Kept out of config:** the synoptic risk bands (§9) and freshness thresholds (§11) stay as code
  constants — grounded/derived and tunable in code — to avoid config bloat.
- **File location** defaults to `config.toml`; overridable via a `SOLAR_CONFIG` path.

## 16. Testing
Hardware is abstracted so the whole suite runs off-Pi (NFR4). Layers:

- **Unit tests (pure logic):**
  - Risk bands (§9) — the tendency→level classifier tested directly on tendency values (no window
    needed); slope/windowing on small synthetic ramps; warm-up→`UNKNOWN` via injected timestamps.
  - Decision matrix (§10) — one case per cell, plus `yield_priority` flipping `CAUTION`.
  - Single-axis tilt — known cases incl. sun-behind → clamp.
  - Sun wrapper — day/night flag + one known value (we trust `astral` for the rest).
  - Config loader — a valid load + each validation failure (fail-fast).
- **Randomized invariant tests** (stdlib `random`; prove generalisation, not fixture-overfitting —
  assert *invariants*, never re-derived outputs):
  - `SEVERE` → SAFE for any yield (the safety floor).
  - The matrix is total — every (risk, yield) returns a valid mode.
  - Monotonicity — for a fixed yield, higher risk is never *less* safe.
  - Single-axis tilt always within `[min_tilt, max_tilt]`.
- **Integration test = demo mode** — scenario fixtures (pressure pattern + sky image + expected
  outcome) run through the full pipeline and REST API (FastAPI `TestClient`), asserting envelope
  shape, `status`, mode, and the recommendation per scenario.
- **Shared fixtures:** the scenario fixtures are the same artifacts the demo loads (§4, §8) — one
  source, two uses.
- **Testability:** an **injectable clock** (timestamps as data) lets tests build time spans
  (warm-up) and seed 3-h windows instantly.
- **Checks:** `pytest` green + clean `mypy`; core decision logic fully covered (no hard %-gate).
- **Out of test scope:** real hardware I/O, the ML model's *accuracy* (separate held-out check,
  build phase), real networking.

## 17. Out of scope
- Physical actuation / motor control (advisory only).
- Web / GUI dashboard (REST/JSON only).
- Authentication / multi-user access (single tethered service).
- Persistent database / on-disk history (state is in-RAM — see §14; no DB unless later required).
- Weather-forecast API integration (possible future work).
