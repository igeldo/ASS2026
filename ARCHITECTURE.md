# Architecture

How the Solar Orientation Assistant is structured, and *why* — written to be read by someone
learning the codebase, not just skimmed. For the agreed scope and the reasoning behind individual
decisions see `REQUIREMENTS.md` (§ references throughout); for a line-by-line, Python-teaching
walkthrough see `TEXTBOOK.md`.

## 0. Three lenses, one system

This project is small, but it deliberately layers **three well-known patterns**, each answering a
different question. They are complementary, not competing — the confusion to avoid is treating
them as one flat list of "layers."

| Lens | Question it answers | Where it lives |
|---|---|---|
| **Hexagonal architecture** (ports & adapters) | How is the logic isolated from hardware and frameworks, so it runs on a laptop and on the Pi unchanged? | `domain/`, `adapters/`, `clock.py`, `factory.py` |
| **MVC** | How is the *web-facing* part split into request-handling, domain, and response shapes? | `api/` (Controller + View), everything it calls (Model) |
| **Scheduled sampler + cached state** | How do we serve fast API reads while acquisition is slow and rate-limited? | `sampler.py`, `state.py`, `api/app.py` (lifespan) |

The **package layout mirrors these lenses** — reading the folder tree *is* reading the diagram:

```
solar/
├── domain/     the pure logic: models, sun, risk, sky, recommendation  (no I/O, no threads)
├── adapters/   the hardware/ML surface: 3 ports (base.py) + real, simulated, tflite adapters
├── api/        the web layer: app factory, routes (Controller), schemas (View)
└── *.py        lifecycle & wiring: __main__, config, clock, errors, state, sampler, factory, demo
```

The rest of this document takes each in turn, then covers the domain core, concurrency, error
strategy, and a file map. A note on vocabulary: **"acquisition" is not an MVC layer.** MVC has
exactly three roles (Model, View, Controller). The machinery that *acquires* data (sampler +
adapters + state) belongs to the hexagonal core and the sampler pattern; it maps loosely onto
MVC's "Model," but it is better understood through the other two lenses.

---

## 1. Hexagonal architecture (ports & adapters)

This is the backbone of the design and the M3 curriculum tie-in (inheritance & polymorphism).

### 1.1 The idea

A hexagonal architecture puts the **application core** — the logic you actually care about — in
the middle, and forbids it from depending on anything external (no web framework, no I²C driver,
no TensorFlow). The core defines **ports**: interfaces *it owns* that describe what it needs from
the outside world ("give me a sensor reading", "give me the current time"). The outside world is
connected through **adapters**: concrete classes that implement those ports.

Two sides:

- **Driven (outbound) side** — things the core *uses*: the sensor, the camera, the ML model, the
  clock. The core calls *out* through a driven port; an adapter does the real work.
- **Driving (inbound) side** — things that *use* the core: here, the REST API. It calls *into*
  the core.

```
  DRIVING SIDE (inbound)        APPLICATION CORE                    DRIVEN SIDE (outbound)
                                (no framework, no hardware)         real (Pi)  /  simulated (laptop)

  +---------------+          +------------------------------+
  |   REST API    |  calls   | Domain + services:           |==[ port: EnvironmentSensor ]==> RealBme680
  | api/routes.py |=========>|   sun, risk, recommendation  |                                 SimulatedSensor
  | api/app.py    | (reads   | Sampler, LatestState         |==[ port: Camera ]=============> RealUsbCamera / RealCsiCamera
  +---------------+  state)  |                              |                                 SimulatedCamera
                             |                              |==[ port: SkyClassifier ]======> TFLiteClassifier
                             |                              |                                 SimulatedClassifier
                             |                              |==[ port: Clock ]==============> SystemClock
                             +------------------------------+                                 ManualClock

  Source-level dependencies point INWARD: the REST API and every adapter depend on interfaces
  the CORE owns; the core imports none of them. factory.py is the one place that picks
  real vs simulated adapters, based on config.mode.
```

### 1.2 The ports (interfaces the core owns)

| Port | Kind | Defined in | Contract |
|---|---|---|---|
| `EnvironmentSensor` | ABC | `adapters/base.py` | `read() -> EnvReading` (raises `SensorError`) |
| `Camera` | ABC | `adapters/base.py` | `capture() -> PIL.Image` (raises `CameraError`) |
| `SkyClassifier` | ABC | `adapters/base.py` | `classify(image) -> SkyResult` (raises `ModelError`) |
| `Clock` | Protocol | `clock.py` | `now() -> datetime` |

`adapters/base.py` is deliberately the *whole* hardware/ML surface in one small file: open it and
you have seen everything the core needs from the outside world.

Three are **abstract base classes** (`abc.ABC` + `@abstractmethod`): a subclass *must* implement
the method or it cannot be instantiated. `Clock` is a **Protocol** — structural typing, so a class
is a `Clock` merely by having a matching `now()`, with no `implements` declaration. (The difference
and the Java bridge are covered in `TEXTBOOK.md` ch. 5 and 11.)

### 1.3 The adapters (two implementations of every port)

| Port | Real (Pi, `mode = live`) | Simulated (laptop, `mode = demo` / tests) |
|---|---|---|
| `EnvironmentSensor` | `RealBme680` — I²C via Adafruit driver | `SimulatedSensor` — returns an injected reading |
| `Camera` | `RealUsbCamera` — USB webcam via OpenCV, or `RealCsiCamera` — Pi module via `picamera2` (chosen by `[camera] source`) | `SimulatedCamera` — returns an injected image |
| `SkyClassifier` | `TFLiteClassifier` — runs `model.tflite` | `TFLiteClassifier` too (desktop TFLite wheels) — the trained model classifying real sky photos; `SimulatedClassifier` (brightness heuristic) in unit tests, and as a loud fallback if no runtime is installed |
| `Clock` | `SystemClock` — `datetime.now(utc)` | `ManualClock` — advanced by tests |

### 1.4 Dependency inversion — the part that makes it work

The crucial rule: **arrows of source-level dependency point *into* the core.** The core defines
`EnvironmentSensor`; `RealBme680` and `SimulatedSensor` *depend on* that interface by implementing
it. The core never imports `RealBme680`, `picamera2`, `tflite_runtime`, or `adafruit_bme680`. That
inversion is what lets the same core run on a laptop with no hardware installed.

It is enforced concretely: the Pi-only libraries are imported **inside the real adapter's
constructor**, never at module top level, so importing the package on a laptop never touches them:

```python
# adapters/real.py
class RealBme680(EnvironmentSensor):
    def __init__(self) -> None:
        try:
            import adafruit_bme680, board, busio      # only runs when a real device is built
        except ImportError as exc:
            raise SensorError("BME680 libraries not installed; install the 'pi' extra") from exc
        ...
```

### 1.5 The composition root

Something has to choose the concrete adapters. That is `factory.py` — the single **composition
root**, the one place that knows about both real and simulated classes:

```python
# factory.py — build_components(config, clock)
if config.mode is Mode.DEMO:
    sensor, camera = SimulatedSensor(), SimulatedCamera()
    sampler = Sampler(config, clock, sensor, camera, _demo_classifier(config), state, smoother)
    demo = DemoController(config.demo.images_dir, clock, sampler, sensor, camera, smoother)
    ...
else:  # live
    from solar.adapters.real import RealBme680, RealCamera   # imported only in live mode
    from solar.adapters.tflite import TFLiteClassifier
    sampler = Sampler(config, clock, RealBme680(), RealCamera(),
                      TFLiteClassifier(config.model.path), state, smoother)
```

Everything downstream (`Sampler`, the API) is handed a fully-wired object graph and never makes
this choice again. That is **dependency injection**: collaborators are passed in, not looked up.

One nuance shows why the composition root is the *right* place for such decisions:
`_demo_classifier` prefers the real trained model in demo mode (TFLite runtimes have desktop
wheels) and only falls back to the brightness heuristic — with a loud warning — if no runtime is
installed. Live mode never falls back: on the Pi a missing model is a startup failure (§11),
because silently downgrading a live advisory would be dishonest.

### 1.6 Why this pattern earns its place here

- **Runs off-Pi.** The whole system (and the entire test suite) runs on a laptop with zero hardware
  libraries, because the core depends only on the ports.
- **Testability.** A test injects `SimulatedSensor` and `ManualClock` and drives the core directly.
- **Blast radius.** A change to the BME680 driver touches exactly one adapter class.
- **The `SkyClassifier` port shows the payoff three times:** the same interface is satisfied by
  the trained model on the Pi, the trained model on a laptop (demo), and a 20-line brightness
  heuristic in unit tests — the pipeline shape (`image → classify → SkyResult`) is identical.

> **What is *not* behind a port — and the honest version of why.** Sun position
> (`domain/sun.SunCalculator`) has no port above it. The tempting justification is "it is pure,
> deterministic maths that cannot fail, so there is nothing to invert" — but that argument is
> *imprecise*, because `SunCalculator` does wrap a third-party library (`astral`). The precise
> claim is narrower: `astral` is a **computational dependency** (like `math.sin`), not an
> **external runtime resource** (like a sensor or the clock); it does no I/O, cannot fail at
> runtime, and behaves identically on laptop and Pi — so the criterion "invert what varies or can
> fail" says no port. The coupling to `astral` still exists; what contains it is not the argument
> but the code: only `sun.py` imports `astral`, and it returns the domain's own `SunPosition`, so
> `SunCalculator` already *is* the adapter-shaped seam and swapping the library means editing one
> ~40-line file. Time, the one input that *does* vary, **is** inverted via the `Clock` port.
> **Revisit trigger:** if sun position were ever *measured* (a photodiode sun sensor) instead of
> computed, it would vary and fail like any device — and this same criterion would then demand a
> port.

---

## 2. MVC (the web-facing lens)

MVC describes only the request/response part of the system, and has exactly three roles:

| Role | Responsibility | Where |
|---|---|---|
| **Model** | The domain logic and data the app operates on | the application core (§1, §4): `domain/` plus `state.py`, `sampler.py` |
| **Controller** | Translate an HTTP request into reads of the Model and a response | `api/routes.py`, `api/app.py` |
| **View** | The shape of the response (here, JSON), decoupled from the Model | `api/schemas.py` (Pydantic) |

In hexagonal terms, **the Controller *is* the driving adapter** — the two lenses overlap exactly
there. Two specifics worth understanding:

**The domain has its own data types, separate from the View.** Domain values are plain frozen
dataclasses (`SunPosition`, `RiskResult`, `Recommendation` in `domain/models.py`); the View uses
Pydantic models (`api/schemas.py`). The Controller converts at the boundary. This keeps the Model free of
any FastAPI/Pydantic dependency (reinforcing §1) and lets the wire format evolve without touching
the domain.

**The View uses one uniform envelope.** Every per-source reading is returned as a generic
`Reading[T]` (`api/schemas.py`):

```python
class Reading(BaseModel, Generic[T]):
    status: Freshness                 # ok | stale | unavailable
    measured_at: datetime | None      # measurement timestamp
    value: T | None                   # null when unavailable — never fabricated
```

So `/api/sun`, `/api/environment`, `/api/sky`, `/api/risk` all share a shape, and the HTTP status
is always **200** with the real status carried *in the body* (`/api/health` is the only 503). The
rationale (§11): a status code describes the *request* outcome, not data *freshness*; a single
consistent envelope is simpler for the one internal consumer than per-resource error codes.

---

## 3. Scheduled sampler + cached state (the timing lens)

This is the architecture's central runtime decision (§2) and the M5 pattern tie-in.

### 3.1 The problem

Acquisition is **slow and deliberately rate-limited**: a camera capture plus a MobileNetV2
inference is the cost-dominant step and is throttled to about once per minute; the BME680 is cheap
and read every ~5 s. An API request, by contrast, must return in well under a second and must not
depend on when the last capture happened.

### 3.2 The solution

Split producer from consumer around a shared in-memory snapshot:

- a **single background producer** (the `Sampler` thread) writes the latest readings into
  `LatestState`;
- **many consumers** (API request handlers, on the web server's threads) only *read* `LatestState`.

The read path never triggers acquisition. `POST /api/refresh` can *ask* the producer to run one
cycle, but a normal `GET` just reads the snapshot.

```
  THE SINGLE WRITER                          THE MANY READERS
  (background sampler thread)                (one per API request)

    on timers: env ~5s, sky ~60s               GET /api/... arrives
             |                                         |
             v                                         v
    read source in its own try/except         read LatestState (never samples)
             |                                         |
             v                                         v
    acquire lock, then update:                build_recommendation(sun, sky, risk)
      - value + measurement timestamp                  |
      - append pressure to 3h window                   v
             |                                    return 200 JSON
             v                                    (status carried in the body)
    +====================================================================+
    |                     LatestState   (in RAM only)                    |
    |   per-source value + timestamp + freshness;   3-hour pressure deque |
    +====================================================================+
      writer updates under the lock               readers read (GIL-atomic)
```

### 3.3 The producer

`Sampler` (`sampler.py`) exposes one method per source (`sample_environment`, `sample_sky`,
`sample_sun`) plus a `cycle()` that runs all three, and a loop that calls them on their own
cadence:

```python
def _run(self) -> None:
    next_env, next_sky = self._clock.now(), self._clock.now()
    while not self._stop.is_set():
        now = self._clock.now()
        if now >= next_env:
            self.sample_environment(); self.sample_sun()
            next_env = now + timedelta(seconds=self._config.sampling.bme680_seconds)
        if now >= next_sky:
            self.sample_sky()
            next_sky = now + timedelta(seconds=self._config.sampling.ml_seconds)
        self._stop.wait(timeout=tick)
```

Because the sample methods are public and independent, tests never start the thread — they call
`sample_environment()` directly and drive a `ManualClock`, so the whole suite is deterministic and
runs in milliseconds.

### 3.4 The snapshot and "freshness as TTL"

`LatestState` holds one `SourceState[T]` per source (`state.py`). Freshness is derived, not stored:

```python
class SourceState(Generic[T]):
    def freshness(self, now: datetime) -> Freshness:
        if self.value is None or self.timestamp is None:
            return Freshness.UNAVAILABLE          # never had a good value → value is null
        if now - self.timestamp <= self._threshold:
            return Freshness.OK
        return Freshness.STALE                     # last-good value aged past its window
```

The threshold is ~3× the sample interval (`factory.FRESHNESS_MULTIPLIER`). A failed or missed
sample simply doesn't update `timestamp`, so a value **ages into `stale` on its own** — there is no
separate "mark stale" step. This is the cache-with-TTL idea applied to sensor data.

State is **RAM-only** (§14): besides the per-source values, two `collections.deque` windows — the
3-hour pressure history (for the tendency) and the recent sky classifications (for smoothing).
No database, no SD-card writes (which would wear the flash and risk corruption on power loss). The
accepted cost: on restart the windows reset and a valid risk level returns after ~30 min.

---

## 4. The domain core in depth

The core turns three raw inputs into one recommendation. Every step is a small, separately
testable unit; the flow is assembled in `recommendation.build_recommendation`.

```
  1. MEASURE  (three independent inputs)
       sun position   = position(time, location)     -> SunPosition (az, elev, is_daytime)
       sky condition  = classify(camera frame)        -> SkyResult (clear/cloudy, confidence, genus)
       storm risk     = assess(3h pressure tendency)   -> RiskLevel (LOW..SEVERE, or UNKNOWN)

  2. REWARD
       expected_yield(sun, sky)   -> NONE (night) | LOW (cloudy/low sun) | HIGH (clear) | UNKNOWN

  3. DECIDE  (the decision matrix: risk x yield)
       decide_mode(risk, yield)   -> TRACK | SAFE | REST | CAUTION

  4. ASSEMBLE
       build_recommendation(...)  -> mode
                                  +  dual-axis and single-axis angles (computed from the sun)
                                  +  rationale  (CAUTION resolved by the request's yield_priority)
```

**Risk is measurement; policy is separate.** `risk.py` only *measures* (tendency → level, with
human-readable reasons); `recommendation.py` decides what to *do*. This split (§9 vs §10) means the
policy can change without touching how risk is computed. `_classify_tendency` is a pure, *total*
function of one number (a `None`/`NaN` maps to `UNKNOWN`, never a wrong band), tested directly
against the band table:

| Falling tendency (hPa/3h) | `RiskLevel` |
|---|---|
| steady/rising, or < 1.6 | `LOW` |
| 1.6 – 3.5 | `ELEVATED` |
| 3.6 – 6.0 | `HIGH` |
| 6.0 – 50 | `SEVERE` |
| > 50 either sign, or < 30 min / too sparse / sensor blind | `UNKNOWN` (never a confident band) |

The top band is *bounded*: a magnitude beyond ±50 hPa/3h isn't real weather (the bomb-cyclone
threshold is ~3, extremes stay under ~25), so it's treated as a data artifact → `UNKNOWN`, not a
masked SEVERE — the same "never fake a confident answer" rule applied to the extreme end.

**The tendency itself follows meteorology.** It is the WMO 3-hour tendency — pressure *now* minus
*3 h ago* — with each end taken as the mean of a 10-minute sub-window (so one noisy reading can't
move it) and the rate scaled to the 3-hour period. Three guards keep it honest: a span under 30 min
is `UNKNOWN` (warming up); coverage under 80% of the readings expected over the span (a sensor that
dropped out) is `UNKNOWN` too; and each 10-minute end must itself hold 80% of its expected readings,
so a gap landing on one end can't leave it a single, un-denoised reading — never a confident number
from a gappy window. When the value
is extrapolated from a short span it carries `observed_span_minutes` and says so in the reason. The
two "unknown" concerns sit in their owning layers: *too little/sparse data* in `assess_risk`
(pressure physics), *blind/stale sensor* in `LatestState.risk` (which owns freshness).

**Bad readings can't enter.** `EnvReading` validates on construction — finite and within
sensor-agnostic physical bounds (pressure 700–1200 hPa, temperature −100…80 °C, humidity 0–100 %,
gas resistance > 0). Any source that would emit an implausible value raises there, which the real
adapter turns into a normal `SensorError` (failed read, skipped) — so the window and the API never
hold garbage, and the risk math never sees a `NaN`.

**The decision matrix is a total function** over `(RiskLevel, ExpectedYield)`:

```python
def decide_mode(risk: RiskLevel, yield_: ExpectedYield) -> RecommendationMode:
    if yield_ is ExpectedYield.NONE:                 return REST          # night
    if risk in (RiskLevel.LOW, RiskLevel.ELEVATED):  return TRACK
    if risk is RiskLevel.SEVERE:                     return SAFE          # safety floor
    if risk is RiskLevel.HIGH:
        return CAUTION if yield_ is ExpectedYield.HIGH else SAFE
    return CAUTION                                                        # risk UNKNOWN
```

| Risk ↓ \ Yield → | NONE (night) | LOW (cloudy) | HIGH (clear) |
|---|---|---|---|
| LOW / ELEVATED | REST | TRACK | TRACK |
| HIGH | REST | SAFE | CAUTION |
| SEVERE | REST | SAFE | SAFE |
| UNKNOWN | REST | CAUTION | CAUTION |

`CAUTION` is discretionary: it resolves to *proceed* (energy-first) or *retract* (safety-first) per
the request's `yield_priority`, explained in the rationale text. Two invariants are asserted by
randomized tests (`tests/test_invariants.py`): `SEVERE` never deploys, and for a fixed yield higher
risk is never *less* safe.

**Angles are always the tracking optimum.** `dual_axis_angle` points straight at the sun
(`tilt = 90 − elevation`, clamped to `[0, 90]`); `single_axis_angle` computes the best tilt for the
panel's *fixed* azimuth via `atan2(cos(elev)·cos(Δaz), sin(elev))`, clamped to the panel's tilt
limits. Both are returned regardless of mode; the mode says whether to deploy to them.

**The ML output is collapsed for the decision, kept for context ("A1+context").** The model emits
12 class probabilities (clear + 11 CCSN genera). `domain/sky.collapse` reduces them to a robust
clear/cloudy decision (`P(clear)` vs the rest) and reports the top cloud genus as read-only
`cloud_type` — which never influences the recommendation. Storm risk remains owned solely by the
BME680 (§9).

---

## 5. Concurrency model

- **Mostly one writer, many readers.** The background sampler thread is the normal writer of
  `LatestState`; the web server's worker threads read it. Two web operations also *write* by
  triggering samples: `POST /api/refresh` and (demo only) scenario injection.
- **Two locks, each with one job.**
  - `Sampler.source_lock` (an `RLock`) serialises **whole sampling operations**: `picamera2` and
    the TFLite `Interpreter` are not thread-safe, so whichever thread samples (the loop, a
    refresh request, a demo scenario), it runs its sample end-to-end alone — and the demo
    controller holds the same lock while it swaps inputs and reseeds the pressure window, so a
    scenario application is atomic against in-flight samples. Re-entrant because the controller
    calls `sample_*` while already holding it.
  - `LatestState.lock` serialises **state writes** — each `sample_*` takes it only around the
    value+timestamp update and the pressure-window append.
  Readers (the API, `LatestState.risk`) do **not** take a lock: individual attribute reads are
  atomic under CPython's GIL, and a momentarily-mismatched value/timestamp only affects a
  freshness check harmlessly. (A reader-side lock would be the natural hardening step if the
  access pattern ever grew more complex.)
- **Lifecycle.** FastAPI's *lifespan* (`api/app.py`) starts the sampler thread at boot and stops it
  (via a `threading.Event`) at shutdown, tying the loop's life to the app's. Integration tests use
  `TestClient` *without* the lifespan context, so no thread runs and scenarios drive state
  explicitly — deterministic by construction.

---

## 6. Error-handling strategy

Two different strategies at two lifecycle stages, plus a custom exception hierarchy (M6):

```
AcquisitionError
├── SensorError      (BME680)
├── CameraError      (camera)
└── ModelError       (TFLite / classifier)
ConfigError          (separate tree — a startup problem, not a runtime read)
```

- **Fail fast at startup.** Invalid config, or a missing `model.tflite` in live mode, raises at
  construction and the service refuses to start with a clear message — a broken configuration can't
  run meaningfully (`config.py`, `TFLiteClassifier.__init__`).
- **Degrade gracefully at runtime.** Each source is sampled in its *own* `try/except` for that
  source's error type — never a bare `except`. A failure is logged, bumps a per-source failure
  counter, and leaves the last-good value intact; the value then ages into `stale`. One failing
  source never crashes the loop or blocks the others (§11).
- **The "blind sensor" invariant.** If the environment source is stale/unavailable, risk is forced
  to `UNKNOWN`, never `LOW` (`LatestState.risk`). A blind sensor is not a safe sensor, so `SAFE`
  can't be *skipped* on missing data, and the recommendation flags the blind storm guard.

---

## 7. The demo & scenario mechanism (§4, §8)

Demo mode is not a mock bolted on the side — it is the *same core* wired via the composition root
(§1.5) to a simulated sensor and camera, and (normally) the **real trained model classifying real
sky photos**: `clear.jpg` is a genuine photo of cloudless blue sky, `cloudy.jpg` a genuine CCSN
cumulonimbus, so `/api/sky` in demo mode shows actual ML inference (condition, confidence, genus
`Cb`). Both photos are **held out of training**, so the demo demonstrates generalisation, not
recall.

One extra driving-side helper, `DemoController` (`demo.py`), exists only in demo mode. Because the
sources are simulated, it can legitimately inject state that live mode must never fabricate.
`POST /api/demo/scenario`:

1. **Seeds the pressure window** — clears the 3-hour deque and refills it with a *dense*,
   back-dated history interpolated along the scenario's pattern (one reading per sample interval,
   just like a real recording), so the tendency (hence the risk level) is valid at once — no
   real-time wait, and it passes the same 80%-coverage check as live mode.
2. **Points the simulated camera** at the clear/cloudy photo and re-runs the classifier so the
   smoothed sky reflects it.
3. Leaves the next `GET /api/recommendation` reading the injected state.

Startup seeds the `calm_clear` scenario, so the very first response is already meaningful.
Curated scenarios are exposed so the API is self-explanatory: `GET /api/demo/scenarios` lists them;
`POST /api/demo/scenario` accepts either a curated `name` or an inline `pressure_pattern` + `sky`.
In **live** mode this router is not mounted at all — we never inject fake readings into a real
advisory.

Two scripts make the demo watchable (`demo/`):

- **`tour.py`** — builds the app in-process with a *pinned midday clock* and walks every curated
  scenario once, printing risk → yield → mode → rationale (deterministic, ideal for slides).
- **`watch.py`** — polls a *running* server every N seconds and prints live snapshots; with
  `--cycle` it rotates the curated scenarios as it goes, so an audience watches the risk levels
  and recommendations change in real time. Against a live Pi it simply observes.

---

## 8. Curriculum map (REQUIREMENTS §12)

| Module | Topic | Realised by |
|---|---|---|
| M3 | Inheritance & polymorphism | The ports (ABCs) with real/simulated adapters (§1) |
| M6 / OOP | Error handling | `AcquisitionError` hierarchy + fail-fast vs graceful degradation (§6) |
| M5 | Design patterns, MVC, Pythonic idioms | MVC (§2) + the scheduled-sampler/cached-state pattern (§3) |
| M7 | Typing & mypy | Type hints throughout, generics (`Reading[T]`, `SourceState[T]`), clean `mypy` |
| M8 | Tooling | `pytest`, docstrings, stdlib `logging` (configured in `__main__.py`), `pyproject.toml` deps |

---

## 9. File map

Top level of `solar/` = lifecycle & wiring; the three packages = the three architectural regions.

| File / package | Layer / role | Key contents |
|---|---|---|
| `domain/models.py` | Domain — data | Frozen dataclasses + `StrEnum`s (`SunPosition`, `RiskResult`, `Recommendation`, `RiskLevel`, …) |
| `domain/sun.py` | Domain — service | `SunCalculator` (wraps `astral`) |
| `domain/risk.py` | Domain — service | `PressureWindow` (tendency + coverage), `_classify_tendency`, `assess_risk` |
| `domain/sky.py` | Domain — service | `collapse` (12 probabilities → decision), `SkySmoother` |
| `domain/recommendation.py` | Domain — policy | `expected_yield`, `decide_mode`, angle maths, `build_recommendation` |
| `adapters/base.py` | Ports | `EnvironmentSensor`, `Camera`, `SkyClassifier` (ABCs) — the whole hardware/ML surface |
| `adapters/real.py` | Driven adapters (Pi) | `RealBme680` (I²C), `RealUsbCamera` (OpenCV), `RealCsiCamera` (`picamera2`) |
| `adapters/tflite.py` | Driven adapter (ML) | `TFLiteClassifier` — runs `model.tflite` (Pi *and* demo) |
| `adapters/simulated.py` | Driven adapters (laptop) | `SimulatedSensor`, `SimulatedCamera`, `SimulatedClassifier` |
| `api/schemas.py` | View | Pydantic envelopes (`Reading[T]`, payloads) |
| `api/routes.py`, `api/app.py` | Controller / driving adapter | Endpoints, `create_app`, lifespan |
| `config.py` | Wiring — config | Frozen Pydantic sections, `load_config` with fail-fast validation |
| `clock.py` | Port + adapters | `Clock` (Protocol), `SystemClock`, `ManualClock` |
| `errors.py` | Cross-cutting | Exception hierarchy |
| `state.py` | Core — snapshot | `SourceState[T]`, `LatestState`, freshness, `risk()` |
| `sampler.py` | Core — producer | `Sampler` thread, per-source sampling, `cycle()` |
| `factory.py` | Composition root | `build_components(config, clock)` wires live vs demo |
| `demo.py` | Demo driving helper | `Scenario`, `SCENARIOS`, `DemoController` |
| `__main__.py` | Entry point | Load config, configure logging, build app, run uvicorn |
