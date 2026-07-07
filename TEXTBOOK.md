# Solar Orientation Assistant — a self-study textbook

> A walk through the whole codebase for a developer who knows **Java** but is **new to Python**.
> Every Python term is explained the first time it appears, the code is read line by line, and
> there is a **glossary** at the end. Four callout boxes recur:
>
> - 🔑 **Term** — a technical word, explained before it is used.
> - ☕ **From Java** — the bridge to the equivalent Java idea.
> - 🐍 **Pythonic** — how an experienced Python developer thinks about it.
> - ⚠️ **Pitfall** — a common trap.
>
> Read it top to bottom once; afterwards each chapter stands alone as a reference. Section
> numbers in *(§N)* point at `REQUIREMENTS.md`.

## Table of contents
1. [Orientation: what this program is](#1-orientation-what-this-program-is)
2. [How a Python project is put together](#2-how-a-python-project-is-put-together)
3. [Naming things with types](#3-naming-things-with-types)
4. [Records without boilerplate: dataclasses and enums](#4-records-without-boilerplate-dataclasses-and-enums)
5. [Interfaces the Python way: Protocols](#5-interfaces-the-python-way-protocols)
6. [When things go wrong: exceptions](#6-when-things-go-wrong-exceptions)
7. [Reading configuration](#7-reading-configuration)
8. [A little astronomy: the sun wrapper](#8-a-little-astronomy-the-sun-wrapper)
9. [Rolling windows and pure functions: the risk logic](#9-rolling-windows-and-pure-functions-the-risk-logic)
10. [The decision layer: the recommendation](#10-the-decision-layer-the-recommendation)
11. [Inheritance and polymorphism: hardware adapters](#11-inheritance-and-polymorphism-hardware-adapters)
12. [Machine learning, gently: the sky classifier](#12-machine-learning-gently-the-sky-classifier)
13. [Doing two things at once: threads and the sampler](#13-doing-two-things-at-once-threads-and-the-sampler)
14. [The web layer: FastAPI and Pydantic](#14-the-web-layer-fastapi-and-pydantic)
15. [Proving it works: the tests](#15-proving-it-works-the-tests)
16. [Glossary](#16-glossary)

---

## 1. Orientation: what this program is

The program is an **advisory** assistant for a solar panel. It does three things and combines them:

1. **Sun position** — from a configured location (latitude/longitude) and the current time, it
   computes where the sun is (its compass direction and height above the horizon). Pure maths.
2. **Sky condition** — a camera points at the sky; a small **machine-learning** model decides
   whether the sky is *clear* or *cloudy*. That sets how much energy we'd expect (the "reward").
3. **Storm risk** — a **BME680** sensor measures air pressure; a falling pressure trend signals
   an approaching storm (the "downside").

It then serves an **angle recommendation** plus a **risk assessment** over a **REST API** (a web
interface that returns JSON). It runs on a **Raspberry Pi 4** and never moves the panel — it only
advises (§1).

🔑 **REST API** — a way for programs to talk over HTTP: you send a request to a URL like
`/api/recommendation` and get back structured data (here, JSON). "GET" requests read data; "POST"
requests trigger actions.

🔑 **JSON** — JavaScript Object Notation: a plain-text data format of nested key/value maps and
lists, e.g. `{"mode": "track", "tilt": 50.0}`. It is the lingua franca of web APIs.

### Running it
There is no hardware needed to try it. In **demo mode** the sensor and camera are simulated (the
sky classification still uses the real trained model when a TFLite runtime is installed):

```bash
python3.13 -m venv .venv                 # create an isolated Python (see §2)
.venv/bin/pip install -e ".[dev]"        # install the project + test tools
.venv/bin/python -m solar --config config.demo.toml
```

Then open `http://127.0.0.1:8000/docs` in a browser for an interactive view of every endpoint,
or:

```bash
curl localhost:8000/api/recommendation
.venv/bin/python demo/watch.py --interval 10 --cycle   # watch it change live
```

Keep this mental model as you read: **a background worker collects data on timers into memory;
the web layer just reads that memory.** Everything else is detail.

---

## 2. How a Python project is put together

If you come from Java, you expect `src/main/java`, packages as folders, a `pom.xml` or
`build.gradle`, and a compiler. Python's equivalents are lighter.

### Packages and modules
A **module** is simply a `.py` file. A **package** is a folder of modules. Our code lives in the
`solar/` package:

```
solar/
  __init__.py        # marks the folder as a package; runs when the package is imported
  config.py          # a module → imported as  solar.config   (wiring lives at top level)
  domain/            # a sub-package: the pure logic (no I/O, no threads)
    __init__.py
    sun.py           # solar.domain.sun
    models.py  risk.py  sky.py  recommendation.py
  adapters/          # the hardware/ML surface: the 3 ports + real/simulated/tflite adapters
  api/               # the web layer
    __init__.py
    app.py           # solar.api.app
```

The folder tree mirrors the architecture on purpose (see ARCHITECTURE.md §0): `domain/` is the
pure core, `adapters/` is the hardware boundary, `api/` is the web boundary, and the loose
top-level modules (`__main__`, `config`, `clock`, `errors`, `state`, `sampler`, `factory`,
`demo`) are lifecycle and wiring.

🔑 **`__init__.py`** — a file (often nearly empty) that tells Python "this folder is a package."
Importing the package runs this file. Ours holds the package docstring and the version number.

☕ **From Java** — a module ≈ a `.java` file's worth of top-level declarations; a package ≈ a Java
package (folder). But Python has no `public class` rule: a module can hold many classes,
functions and constants at top level, and any of them can be imported.

🔑 **Import** — `from solar.domain.models import SunPosition` brings a name from another module
into the current one. `import solar.domain.sun` brings in the whole module (used as
`solar.domain.sun.SunCalculator`).

### The virtual environment
```bash
python3.13 -m venv .venv
```
A **virtual environment** (`venv`) is a private copy of Python and its installed libraries, kept
in a `.venv/` folder. It stops this project's dependencies from colliding with other projects' or
the system Python's.

☕ **From Java** — there is no perfect analogue. It is a bit like a per-project local Maven
repository combined with a pinned JDK: dependencies are installed *into the project*, not globally.

⚠️ **Pitfall** — if you type `python` and it is the *system* Python (not `.venv/bin/python`), your
installed libraries won't be found. Always call `.venv/bin/python` (or "activate" the venv).

### `pyproject.toml` — the build/﻿metadata file
This is the project descriptor (like `pom.xml`). It lists dependencies and tool settings:

```toml
[project]
name = "solar-orientation-assistant"
requires-python = ">=3.11"
dependencies = ["fastapi>=0.110", "uvicorn>=0.29", "astral>=3.2", "pillow>=10.0"]

[project.optional-dependencies]
pi  = ["tflite-runtime>=2.14", "numpy>=1.26", "adafruit-circuitpython-bme680",
       "opencv-python-headless>=4.8", "picamera2"]
dev = ["pytest>=8.0", "mypy>=1.8", "httpx>=0.27"]
```

🔑 **Optional-dependencies (extras)** — named groups of dependencies installed on demand:
`pip install -e ".[dev]"` adds the dev tools; `".[pi]"` adds the Raspberry-Pi-only libraries. The
laptop never installs the `pi` extra, which is why the code must import those libraries carefully
(Chapter 11).

🔑 **`-e` (editable install)** — installs the project so that edits to the source take effect
immediately, without re-installing. Ideal during development.

### The entry point: `python -m solar`
```python
# solar/__main__.py  (shortened)
def main() -> None:
    logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT)   # console logging, once
    parser = argparse.ArgumentParser(prog="solar")
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()
    config = load_config(args.config)
    app = create_app(config)
    uvicorn.run(app, host=config.api.host, port=config.api.port)
```

🔑 **`__main__.py`** — when you run a *package* with `python -m solar`, Python executes the
package's `__main__.py`. It is the package's "main method."

☕ **From Java** — `python -m solar` ≈ `java -jar solar.jar`; `__main__.py`'s `main()` ≈
`public static void main(String[] args)`. `argparse` ≈ a command-line-arguments parser library.

---

## 3. Naming things with types

Python does not require you to declare types — but this project does, everywhere (§NFR5). These
are **type hints**: annotations the program ignores at runtime but a checker called **mypy**
verifies ahead of time.

```python
def position(self, when: datetime) -> SunPosition:
    ...
```

`when: datetime` says the parameter is a `datetime`; `-> SunPosition` says the function returns a
`SunPosition`.

🔑 **Type hint** — an annotation like `x: int` or `-> bool`. Python does **not** enforce it while
running; it is documentation that tools check.

🔑 **mypy** — a *static type checker*. `mypy solar` reads the hints and reports mismatches (e.g.
passing a `str` where an `int` is required) without running the code. Our project keeps a clean
mypy run as a rule.

☕ **From Java** — hints look like types but behave differently: Java *erases* generics at runtime
yet *enforces* types at compile time and runtime; Python enforces nothing at runtime but mypy
enforces them before you run. Think "optional compile-time checking, bolted on."

Some hint vocabulary you will meet:

- `str | None` — "a string **or** `None`." `None` is Python's `null`. The `|` means "union of
  types."
- `list[str]` — a list of strings (like `List<String>`).
- `dict[str, Any]` — a map from string to "anything."
- `float | None = None` — an optional parameter defaulting to `None`.

🔑 **`None`** — the single null value in Python (there is exactly one `None` object). `x is None`
tests for it (note `is`, not `==`).

🐍 **Pythonic** — prefer `x | None` (Python 3.10+) over the older `Optional[x]`; they mean the
same. Prefer `is None` / `is not None` for null checks.

---

## 4. Records without boilerplate: dataclasses and enums

Open `solar/domain/models.py`. It is the **Model** layer: the data the program passes around. Two tools
do all the work — *enums* and *dataclasses*.

### Enums for fixed vocabularies
```python
from enum import StrEnum

class RiskLevel(StrEnum):
    UNKNOWN = "unknown"
    LOW = "low"
    ELEVATED = "elevated"
    HIGH = "high"
    SEVERE = "severe"
```

🔑 **Enum** — a type with a fixed set of named values. `RiskLevel.HIGH` is one such value.

🔑 **StrEnum** — (Python 3.11+) an enum whose members *are* strings. `RiskLevel.HIGH == "high"` is
true, and it serialises to JSON as the plain string `"high"` with no conversion code.

☕ **From Java** — like a Java `enum`, but `StrEnum` additionally behaves as its string value, as
if every constant had a built-in `toString()` that is also its wire format.

⚠️ **Pitfall** — compare enum members with `is` (`level is RiskLevel.HIGH`), not by re-typing the
string. `is` checks identity and is unambiguous; it also lets mypy catch typos.

### Dataclasses for value objects
```python
from dataclasses import dataclass

@dataclass(frozen=True)
class SunPosition:
    azimuth: float       # compass degrees: 0=N, 90=E, 180=S, 270=W
    elevation: float     # degrees above the horizon (negative = below)
    is_daytime: bool
```

🔑 **Decorator** — the `@dataclass` line above a class is a *decorator*: a function that wraps the
thing below it to add behaviour. `@dataclass` reads the field annotations and writes the
constructor, equality, and `repr` (string form) for you.

🔑 **dataclass** — a class meant to hold fields. The decorator generates `__init__`, `__eq__` and
`__repr__` from the annotated fields, so you write only the fields.

🔑 **`frozen=True`** — makes instances **immutable**: once built, fields cannot be reassigned
(attempting to do so raises an error). Immutability prevents accidental mutation bugs.

☕ **From Java** — `@dataclass(frozen=True)` ≈ a Java **`record`**: a concise, immutable
data-carrier with auto-generated constructor/equals/toString.

🐍 **Pythonic** — reach for a dataclass whenever a class is "just data." Don't hand-write
`__init__` for such classes.

One field uses a default and a factory:

```python
@dataclass(frozen=True)
class RiskResult:
    level: RiskLevel
    tendency_hpa_3h: float | None
    observed_span_minutes: float | None = None   # how much history backs the tendency
    reasons: list[str] = field(default_factory=list)
```

🔑 **`field(default_factory=list)`** — gives a default value produced by calling `list()` (a fresh
empty list) *each time* an instance is created.

⚠️ **Pitfall (important)** — never write `reasons: list[str] = []`. A bare `[]` default is created
**once** and **shared** by every instance, so appending to one object's list mutates them all.
`default_factory` exists precisely to avoid this classic trap.

**Validating a value object.** A dataclass can still enforce invariants — `EnvReading` (a single
sensor reading) checks its fields the moment it is built:

```python
@dataclass(frozen=True)
class EnvReading:
    temperature_c: float
    humidity_pct: float
    pressure_hpa: float
    gas_resistance_ohms: float

    def __post_init__(self) -> None:
        self._check("pressure_hpa", self.pressure_hpa, 700.0, 1200.0)   # + the other fields
        ...
```

🔑 **`__post_init__`** — a method the dataclass runs *right after* the generated `__init__`. It's
the place to validate (or derive) fields. Here it rejects non-finite or physically-implausible
readings, so an `EnvReading` holding garbage simply cannot exist — every source (real sensor,
simulated, a future API) passes through this one gate, and the real adapter turns the resulting
error into an ordinary failed read (Chapter 11). The bounds are sensor-agnostic Earth-surface
values, not tied to any particular device.

☕ **From Java** — `__post_init__` ≈ validation in a `record`'s compact canonical constructor.

---

## 5. Interfaces the Python way: Protocols

Java uses `interface`. Python can do the same with abstract base classes (Chapter 11), but it also
has a lighter mechanism: **Protocols** plus **duck typing**.

```python
# solar/clock.py
from typing import Protocol

class Clock(Protocol):
    def now(self) -> datetime: ...

class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)

class ManualClock:
    def __init__(self, start: datetime) -> None:
        self._now = start
    def now(self) -> datetime:
        return self._now
    def advance(self, *, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)
```

🔑 **Duck typing** — "if it walks like a duck and quacks like a duck, it's a duck." Python doesn't
care about an object's declared type, only whether it has the methods you call. Anything with a
`now()` method can be used as a clock.

🔑 **Protocol** — a way to give duck typing a *name and type-check it*. `SystemClock` does **not**
say `implements Clock`; it simply has a matching `now()`, so mypy accepts it wherever a `Clock` is
required. This is *structural* typing.

☕ **From Java** — a Protocol is like an interface you don't have to explicitly implement. Java is
*nominal* (you must write `implements Clock`); Python Protocols are *structural* (matching shape is
enough).

**Why a clock at all?** So tests control time (§16). `SystemClock` returns the real time;
`ManualClock` lets a test jump forwards instantly:

```python
clock = ManualClock(datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc))
clock.advance(seconds=90)     # 90 seconds later, with no waiting
```

This pattern — passing a dependency in rather than calling a global — is **dependency injection**.

🔑 **`def advance(self, *, seconds: float)`** — the lone `*` forces `seconds` to be passed *by
name*: `advance(seconds=90)`, never `advance(90)`. It makes call sites self-documenting.

🔑 **`self`** — the explicit reference to the current instance, Python's `this`. Unlike Java it is
written out as the first parameter of every method.

---

## 6. When things go wrong: exceptions

`solar/errors.py` defines a small family of exceptions (§11, curriculum M6):

```python
class AcquisitionError(Exception):
    """Base class for any failure while acquiring data from a source."""

class SensorError(AcquisitionError): ...
class CameraError(AcquisitionError): ...
class ModelError(AcquisitionError): ...

class ConfigError(Exception):
    """Configuration is invalid; the service must not start."""
```

🔑 **Exception** — an object representing an error, "raised" to interrupt normal flow and
"caught" elsewhere. `raise SensorError("bus error")` throws; `except SensorError:` catches.

🔑 **Exception hierarchy** — exceptions related by inheritance. Because `SensorError` *extends*
`AcquisitionError`, code can catch the whole family with `except AcquisitionError` or one specific
kind with `except SensorError`.

☕ **From Java** — identical idea: `class CameraError extends AcquisitionError`. Python writes
inheritance with parentheses: `class CameraError(AcquisitionError)`. `raise`/`except` replace
`throw`/`catch`. There are no checked exceptions — nothing forces you to declare or handle them.

Why split `ConfigError` off from `AcquisitionError`? Because a bad config is a *startup* problem we
**fail fast** on, whereas a failed sensor read is a *runtime* problem we **degrade** from
(Chapter 13). Keeping them in separate trees lets the code treat them differently.

⚠️ **Pitfall** — avoid a bare `except:` (catches *everything*, including bugs and Ctrl-C). Catch
the narrowest type that makes sense. The sampler catches exactly `SensorError`, `CameraError`,
`ModelError` — never a blanket catch.

---

## 7. Reading configuration

`solar/config.py` loads a **TOML** file once at startup into an immutable object, validating every
value (§15).

🔑 **TOML** — a simple configuration file format (sections in `[brackets]`, `key = value` lines).
Python 3.11+ reads it with the built-in `tomllib`, so no extra dependency is needed.

```toml
mode = "demo"          # a top-level key, before any section
[location]
latitude = 50.94
longitude = 6.96
[sampling]
bme680_seconds = 5.0
ml_seconds = 60.0
```

```python
import tomllib

def load_config(path: Path | None = None) -> Config:
    resolved = path or Path(os.environ.get("SOLAR_CONFIG", "config.toml"))
    if not resolved.is_file():
        raise ConfigError(f"Config file not found: {resolved}")
    with resolved.open("rb") as handle:
        data = tomllib.load(handle)        # → a plain dict
    ...
```

🔑 **`with ... as handle:`** — a *context manager*. It guarantees the file is closed when the block
ends, even if an error is raised inside. The cleanup is automatic.

☕ **From Java** — `with open(...) as f:` ≈ try-with-resources `try (var f = ...) { }`. Both close
the resource deterministically.

🔑 **f-string** — a string prefixed with `f` where `{expr}` is replaced by the expression's value:
`f"Config file not found: {resolved}"`. Like Java text blocks with interpolation, but inline.

### Validation that fails fast — with Pydantic

The parsed `data` is a loose `dict[str, Any]`. We turn it into a typed, immutable object using
**Pydantic** — the *same* validation library the web layer already uses for JSON (Chapter 14).
That is deliberate: one validation mechanism in the whole project, learned once.

```python
class _Section(BaseModel):
    """Shared behaviour for every section: immutable, and unknown keys are typos → error."""
    model_config = ConfigDict(frozen=True, extra="forbid")

class LocationConfig(_Section):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

class PanelConfig(_Section):
    fixed_azimuth: float = Field(ge=0, le=360)
    min_tilt: float = Field(ge=0, le=90)
    max_tilt: float = Field(ge=0, le=90)

    @model_validator(mode="after")
    def _tilt_range_ordered(self) -> "PanelConfig":
        if self.min_tilt > self.max_tilt:
            raise ValueError(f"min_tilt ({self.min_tilt}) must not exceed max_tilt ({self.max_tilt})")
        return self

class Config(_Section):
    mode: Mode
    location: LocationConfig
    sampling: SamplingConfig
    panel: PanelConfig
    recommendation: RecommendationConfig
    api: ApiConfig
    model: ModelConfig = ModelConfig()      # optional section with a default
    demo: DemoConfig | None = None          # present (and required) only in demo mode
```

Read `LocationConfig` aloud and you have read its validation rules: *latitude is a float between
−90 and 90*. One call does the whole conversion and every check at once:

```python
    try:
        config = Config.model_validate(data)     # dict in → validated Config out
    except ValidationError as exc:
        raise ConfigError(f"Invalid config {resolved}: {_describe(exc)}") from exc
```

🔑 **Pydantic model** — a class whose fields are declared with type annotations; Pydantic checks
and converts input data against them at runtime. `BaseModel` is its base class,
`model_validate(dict)` the entry point. (The web layer's schemas in Chapter 14 work identically.)

🔑 **Field constraint** — `Field(ge=-90, le=90)` attaches rules to a field (`ge`/`le` = greater/
less-or-equal). Violations are collected into a `ValidationError` that names the exact key —
`location.latitude` — instead of a stack trace.

🔑 **model_validator** — for rules that span *several* fields (no single field owns
"`min_tilt` ≤ `max_tilt`"), a method marked `@model_validator(mode="after")` runs after all
fields are set and can reject the combination.

☕ **From Java** — like Bean Validation (`@Min`, `@Max`, class-level validators) on an immutable
object, driven by annotations instead of hand-written `if` chains.

🔑 **Fail fast** — detect bad input at startup and refuse to run, rather than crash later with a
confusing error. A latitude of 200 is caught immediately with a message naming the field. Two
details worth noticing in `config.py`: `extra="forbid"` makes a *typo'd key* an error instead of
silently ignoring it, and `port` is declared `strict=True` because TOML's `port = true` would
otherwise be coerced from a boolean into the integer 1.

After validation, `load_config` resolves relative paths (the model file, the demo images folder)
against the config file's own directory and checks the demo images actually exist — so a broken
setup fails at startup with a named path, never later in a request.

---

## 8. A little astronomy: the sun wrapper

We do not hand-write solar trigonometry; we wrap the small `astral` library (§13).
`solar/domain/sun.py`:

```python
from astral import Observer
from astral.sun import azimuth, elevation

class SunCalculator:
    def __init__(self, latitude: float, longitude: float) -> None:
        self._observer = Observer(latitude=latitude, longitude=longitude)

    def position(self, when: datetime) -> SunPosition:
        elev = elevation(self._observer, when)
        return SunPosition(
            azimuth=azimuth(self._observer, when),
            elevation=elev,
            is_daytime=elev > 0.0,
        )
```

`astral` already uses our conventions: **azimuth** is the compass bearing of the sun (0°=N, 90°=E,
180°=S, 270°=W) and **elevation** is its height above the horizon in degrees. "Daytime" is simply
"the sun is above the horizon," which is the only fact the recommendation needs at night (there is
nothing to gain, so the panel rests).

🔑 **`self._observer`** — the leading underscore is a *convention* meaning "private; don't touch
from outside." Python does not enforce privacy; the underscore is a polite signal.

☕ **From Java** — there is no real `private` keyword. `_name` ≈ `private` by convention only;
nothing stops a determined caller. Trust over enforcement.

🐍 **Pythonic** — wrap third-party libraries behind a small class of *your* vocabulary
(`SunCalculator.position`) so the rest of the code depends on your interface, not on `astral`'s.

---

## 9. Rolling windows and pure functions: the risk logic

Storm risk comes **only** from the air-pressure *trend* (§9). `solar/domain/risk.py` has two parts: a
rolling 3-hour window of readings, and a pure classifier from "trend" to "risk level."

### The window: a deque
```python
from collections import deque

class PressureWindow:
    def __init__(self) -> None:
        self._samples: deque[tuple[datetime, float]] = deque()

    def add(self, when: datetime, pressure_hpa: float) -> None:
        self._samples.append((when, pressure_hpa))
        cutoff = when - WINDOW                       # WINDOW = 3 hours
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
```

🔑 **deque** ("deck") — a double-ended queue: fast to add/remove at both ends. We append new
readings on the right and drop expired ones from the left, keeping only the last 3 hours.

🔑 **tuple** — an immutable, fixed-length sequence: `(when, pressure_hpa)` packs two values
together. `self._samples[0][0]` reads the first tuple's first element (the oldest timestamp).

☕ **From Java** — `deque` ≈ `ArrayDeque`; a `tuple` ≈ a small immutable record or `Map.Entry`.
`while self._samples` works because an empty collection is "falsy" (see Pitfall below).

⚠️ **Pitfall — truthiness** — `while self._samples:` means "while the deque is non-empty." In
Python, empty collections, `0`, `""` and `None` are all **falsy**; most other values are **truthy**.
This is concise but surprising if you expect a strict boolean like Java.

The trend follows real meteorology: the **WMO 3-hour pressure tendency** is the pressure *now*
minus the pressure *3 hours ago*. Two refinements make it robust to a noisy, sometimes-dropping
sensor. First, each end is the **mean over a 10-minute sub-window** (with its mean timestamp),
so one bad reading can't move an endpoint. Second, three guards return `None` (→ `UNKNOWN`) rather
than a confident-but-untrustworthy number:

```python
def tendency_hpa_3h(self) -> float | None:
    span = self.observed_span()                       # newest − oldest stored reading
    if span is None or span < MIN_SPAN:               # MIN_SPAN = 30 minutes → still warming up
        return None
    expected = span / self.expected_interval
    if len(self._samples) < COVERAGE_FRACTION * expected:   # < 80% of readings → too gappy
        return None
    first_t, last_t = self._samples[0][0], self._samples[-1][0]
    old = self._endpoint(first_t, first_t + ENDPOINT)      # mean of first 10 min, or None if sparse
    recent = self._endpoint(last_t - ENDPOINT, last_t)     # mean of last 10 min, or None if sparse
    if old is None or recent is None:                      # an end too thin to denoise → UNKNOWN
        return None
    old_p, old_t = old
    recent_p, recent_t = recent
    baseline_hours = (recent_t - old_t).total_seconds() / 3600.0
    return (recent_p - old_p) / baseline_hours * 3.0  # rate between the ends, scaled to 3 h
```

🔑 **The coverage guard** — `span / self.expected_interval` is how many readings we'd *expect*
over the observed span at the sampling cadence; if fewer than 80% are actually present (a sensor
that dropped out for long stretches), we don't trust the endpoints and return `None`. This is
why the demo seeds a *dense* 3-hour history rather than a few points (Chapter 14).

⚠️ **Pitfall** — the *overall* coverage guard can pass while all the gaps happen to fall on one
end, leaving that 10-minute average pinned on a single reading. So `_endpoint` applies the *same*
80% check to its own sub-window and returns `None` when it is too thin — each end is denoised, or
the whole tendency is `UNKNOWN`.

🔑 **Returning `None`** — the function returns `float | None`; `None` means "not enough usable
data to say." The caller maps it to `UNKNOWN` (never `LOW`), encoding the "blind sensor" safety
rule directly in the type — mypy enforces the check.

⚠️ **Pitfall — extrapolation** — with only 30 minutes of data we still scale the observed rate to
a 3-hour figure. That's the standard tendency unit, but it's an extrapolation, so the result
carries `observed_span_minutes` and the reason text says "extrapolated from N min" — the honesty
is surfaced, not hidden.

### The classifier: a total pure function
```python
def _classify_tendency(tendency_hpa_3h: float | None) -> RiskLevel:
    if tendency_hpa_3h is None or not isfinite(tendency_hpa_3h):
        return RiskLevel.UNKNOWN          # unusable input → "can't tell", never a wrong band
    fall = -tendency_hpa_3h               # positive when pressure is dropping
    if -_MAX_PLAUSIBLE_TENDENCY <= fall < _ELEVATED_FALL:   # [-50, 1.6)
        return RiskLevel.LOW
    if _ELEVATED_FALL <= fall < _HIGH_FALL:                 # [1.6, 3.6)
        return RiskLevel.ELEVATED
    if _HIGH_FALL <= fall <= _SEVERE_FALL:                  # [3.6, 6.0]
        return RiskLevel.HIGH
    if _SEVERE_FALL < fall <= _MAX_PLAUSIBLE_TENDENCY:      # (6.0, 50] — a real gale
        return RiskLevel.SEVERE
    return RiskLevel.UNKNOWN              # |tendency| > 50 (either sign) → a data artifact
```

🔑 **Pure function** — its output depends only on its input, with no side effects. Easy to test:
feed a number, assert the level (Chapter 15 uses a table). The leading underscore marks it a
module-internal helper — `assess_risk` is the public entry point.

🔑 **Total function** — it returns a valid answer for *every* input, including `None`/`NaN`/`inf`
(→ `UNKNOWN`). A decision function that can retract the panel must never silently return a
plausible-but-wrong band on unexpected input; that's the "make critical leaves total" rule.

⚠️ **Pitfall — what the catch-all should be** — each band is written as an **explicit interval**,
and the fall-through is `UNKNOWN`, *not* `SEVERE`. That's deliberate: if you let the top band be
the default (`... return SEVERE`), then anything the earlier branches miss — an absurd 500 from a
glitching sensor, a future bug — is silently reported as a confident gale. Defaulting to the
*least*-committal answer ("can't tell") is both honest and equally safe (UNKNOWN and SEVERE both
retract). The rule: a catch-all should fall to the safe/neutral state, never to the extreme.

🐍 **Pythonic** — the concerns are split by layer: `assess_risk(window)` owns the *data* UNKNOWN
cases (too little / too sparse history), while the *blind-sensor* UNKNOWN lives in the state layer
(`LatestState.risk`), which owns freshness — the pressure physics never needs to know what "stale"
means. The band thresholds are named constants from the meteorological table (§9).

---

## 10. The decision layer: the recommendation

`solar/domain/recommendation.py` turns the three inputs (sun, sky, risk) into advice by weighing
**reward** against **risk** (§10). It is deliberately separate from *measuring* risk (Chapter 9):
policy can change here without touching the sensor logic.

### Expected yield (the reward)
```python
def expected_yield(sun: SunPosition, sky: SkyResult | None) -> ExpectedYield:
    if not sun.is_daytime:
        return ExpectedYield.NONE
    if sky is None:                       # sky data stale/unavailable
        return ExpectedYield.UNKNOWN
    if sky.condition is SkyCondition.CLEAR and sun.elevation >= MIN_ELEVATION_FOR_HIGH_YIELD:
        return ExpectedYield.HIGH
    return ExpectedYield.LOW
```

### The decision matrix
```python
def decide_mode(risk: RiskLevel, yield_: ExpectedYield) -> RecommendationMode:
    if yield_ is ExpectedYield.NONE:
        return RecommendationMode.REST
    if risk in (RiskLevel.LOW, RiskLevel.ELEVATED):
        return RecommendationMode.TRACK
    if risk is RiskLevel.SEVERE:
        return RecommendationMode.SAFE
    if risk is RiskLevel.HIGH:
        return RecommendationMode.CAUTION if yield_ is ExpectedYield.HIGH else RecommendationMode.SAFE
    return RecommendationMode.CAUTION     # risk is UNKNOWN
```

🔑 **`x in (a, b)`** — membership test against a tuple of options; reads as "x is a or b."

🔑 **Conditional expression** — `A if condition else B` is Python's ternary (Java's
`condition ? A : B`), but word-ordered: the *value* comes first.

This function is **total**: every (risk, yield) pair returns a valid mode, which Chapter 15 proves
by iterating all combinations. `SEVERE` never deploys; `UNKNOWN` never confidently deploys — the
safety rules are visible in the branches.

### A little trigonometry: the single-axis tilt
A panel with a *fixed* compass bearing can still choose its tilt. The best tilt points the panel as
directly at the sun as the fixed bearing allows:

```python
import math

def single_axis_angle(sun, fixed_azimuth, min_tilt, max_tilt) -> Angle:
    elev = math.radians(sun.elevation)
    delta_az = math.radians(sun.azimuth - fixed_azimuth)
    horizontal = math.cos(elev) * math.cos(delta_az)
    vertical = math.sin(elev)
    optimal = math.degrees(math.atan2(horizontal, vertical))
    return Angle(azimuth=fixed_azimuth, tilt=_clamp(optimal, min_tilt, max_tilt))
```

🔑 **`math.radians` / `math.degrees`** — trig functions work in *radians*; we convert from/to
degrees at the edges and keep the maths in radians in between.

🔑 **`_clamp(value, low, high)`** — forces a value into a range. When the sun is behind the panel or
below the horizon the ideal tilt falls outside the panel's travel, so we clamp it to the physical
limits. Chapter 15 asserts the result is *always* within `[min_tilt, max_tilt]`.

### Plain-language rationale
The recommendation also carries a sentence a human can read, and the discretionary `CAUTION` mode
resolves by the caller's `yield_priority`:

```python
if yield_priority is YieldPriority.ENERGY:
    return f"Risky, but potentially worthwhile — {cause}. Proceeding to track because energy ..."
return f"Risky and discretionary — {cause}. Retracting to the safe position because safety ..."
```

So the same `CAUTION` situation reads "Proceeding…" under an energy-first caller and "Retracting…"
under a safety-first caller, while the `mode` field stays the honest `caution`.

---

## 11. Inheritance and polymorphism: hardware adapters

Now the Java-familiar part. The program must run with **real** hardware on the Pi and with
**simulated** hardware on a laptop. It hides each device behind a small interface (§13, M3).

🔑 **ABC (Abstract Base Class)** — a class that cannot be instantiated and declares methods
subclasses must implement. It is Python's `abstract class`/`interface`.

```python
# solar/adapters/base.py — the program's ENTIRE hardware/ML surface, in one small file
from abc import ABC, abstractmethod

class EnvironmentSensor(ABC):
    @abstractmethod
    def read(self) -> EnvReading:
        """Return one reading, or raise SensorError on failure."""

class Camera(ABC):
    @abstractmethod
    def capture(self) -> Image.Image:
        """Capture one frame, or raise CameraError on failure."""

class SkyClassifier(ABC):
    @abstractmethod
    def classify(self, image: Image.Image) -> SkyResult:
        """Return one frame's result, or raise ModelError on failure."""
```

🔑 **`@abstractmethod`** — marks a method that subclasses *must* override. Creating an
`EnvironmentSensor()` directly fails; only complete subclasses can be instantiated.

☕ **From Java** — `class EnvironmentSensor(ABC)` with `@abstractmethod` ≈ an `interface` (or
`abstract class`). The methods here have only a docstring as the body — no implementation.

Two implementations of the same interface:

```python
# adapters/simulated.py — used on the laptop, in demo and in tests
class SimulatedSensor(EnvironmentSensor):
    def read(self) -> EnvReading:
        if self._current is None:
            raise SensorError("simulated sensor has no reading configured yet")
        return self._current

# adapters/real.py — used on the Pi
class RealBme680(EnvironmentSensor):
    def __init__(self) -> None:
        try:
            import adafruit_bme680, board, busio
        except ImportError as exc:
            raise SensorError("BME680 libraries not installed; install the 'pi' extra") from exc
        ...
```

🔑 **Polymorphism** — the sampler (Chapter 13) holds an `EnvironmentSensor` and calls `.read()`
without knowing or caring which subclass it is. Swapping real for simulated changes nothing
upstream. This is the textbook payoff of programming to an interface. The `Camera` port shows
it twice on the real side alone: `RealUsbCamera` (USB webcam via OpenCV — note it must convert
OpenCV's BGR pixel order to RGB, or a blue sky turns orange) and `RealCsiCamera` (Pi camera
module via picamera2) are picked in the factory by `[camera] source`; nothing else changes.

⚠️ **Pitfall — import where you use it** — note the `import` is *inside* `__init__`, not at the top
of the file. The Pi-only libraries (`board`, `picamera2`) don't exist on a laptop, so importing them
at module top would make the whole program un-runnable off-Pi. Importing them only when a real
device is *constructed* keeps the laptop happy and fails with a clear message in live mode if they
are missing.

🐍 **Pythonic** — `import` is an ordinary statement; it can live inside a function and run only when
that function is called. Java's `import` is purely compile-time and cannot do this.

### Who chooses the subclass? The composition root

If the sampler never knows whether it holds a real or a simulated sensor — *someone* must make
that choice. In this project that someone is exactly one function: `build_components` in
`factory.py`.

```python
# solar/factory.py (shortened)
def build_components(config: Config, clock: Clock) -> AppComponents:
    if config.mode is Mode.DEMO:
        sensor = SimulatedSensor()
        camera = SimulatedCamera()
        sampler = Sampler(config, clock, sensor, camera, _demo_classifier(config), ...)
        ...
    else:  # live — imports and constructors that need the 'pi' extra
        from solar.adapters.real import RealBme680, RealCsiCamera, RealUsbCamera
        camera = RealUsbCamera(config.camera.device) if ... else RealCsiCamera()
        sampler = Sampler(config, clock, RealBme680(), camera, TFLiteClassifier(...), ...)
```

🔑 **Composition root** — the single place where the concrete object graph is assembled. Every
"which implementation?" question in the whole program is answered here and nowhere else:
real vs simulated (by `mode`), USB vs CSI camera (by `[camera] source`), trained model vs
brightness heuristic (demo fallback). Everything downstream receives finished objects.

🔑 **Dependency injection** — collaborators are *passed in* through the constructor, never
looked up or created by the class that uses them. `Sampler` gets its sensor handed over; it
could not name the concrete class if it wanted to.

☕ **From Java** — this is what Spring's container does for you, written out by hand: one plain
function playing "application context". For a program this size a framework would be noise —
the whole wiring is 40 readable lines.

---

## 12. Machine learning, gently: the sky classifier

The camera's job is a coarse, robust judgement: **clear or cloudy** (§7). That sets the expected
yield. It is one of three inputs and is advisory only — it never decides storm risk.

### The interface and the smoother
The `SkyClassifier` interface lives with the other two ports in `adapters/base.py` (Chapter 11);
the *pure* pieces every classifier shares live in `domain/sky.py`. A single frame can be noisy
(a bird, a glint), so recent results pass through a smoother that takes the majority vote over a
short window:

```python
# domain/sky.py
class SkySmoother:
    def __init__(self, window_size: int = 5) -> None:
        self._results: deque[SkyResult] = deque(maxlen=window_size)
```

🔑 **`deque(maxlen=5)`** — a deque with a maximum length: appending a 6th item automatically drops
the oldest. A self-trimming sliding window, for free.

### Two implementations again
- `TFLiteClassifier` (`adapters/tflite.py`) runs the real trained model — on the Pi via
  `tflite-runtime`, and in demo mode on a laptop via desktop TFLite wheels, so the demo shows the
  actual ML classifying actual sky photos.
- `SimulatedClassifier` (`adapters/simulated.py`) uses a transparent rule — average image
  brightness — and is clearly *not* the project's ML. It keeps the unit tests fast and lets demo
  mode still run (with a loud warning log) if no TFLite runtime is installed. It is deliberately
  **not** used as a silent live-mode backup: on the Pi a broken model makes the sky source
  `unavailable`, which is honest degradation (§11), not a quiet downgrade.

🔑 **Machine-learning model** — a function whose behaviour was *learned from examples* rather than
hand-coded. Ours was trained on thousands of labelled sky photos to output, for an image, a
probability for each of 12 classes (clear + 11 cloud types).

🔑 **TensorFlow Lite (`.tflite`)** — a compact format for running a trained model on small devices.
The Pi loads `model.tflite` with the lightweight `tflite-runtime`, not the full TensorFlow library
(§NFR1). The model is trained off-Pi (see `training/`) and the small result file is committed.

### From 12 probabilities to a decision
The model returns 12 numbers (probabilities). A pure function collapses them to the clear/cloudy
decision plus the most likely cloud type as *context*:

```python
def collapse(probabilities: list[float], labels: list[str]) -> SkyResult:
    clear_index = labels.index(CLEAR_LABEL)
    p_clear = probabilities[clear_index]
    if p_clear >= 0.5:
        return SkyResult(condition=SkyCondition.CLEAR, confidence=p_clear, cloud_type=None)
    genus_index = max(
        (i for i in range(len(labels)) if i != clear_index),
        key=lambda i: probabilities[i],
    )
    return SkyResult(SkyCondition.CLOUDY, confidence=1.0 - p_clear, cloud_type=labels[genus_index])
```

🔑 **`max(iterable, key=...)`** — finds the largest item, where `key` is a function giving the value
to compare by. Here it finds the index with the highest probability among the non-clear classes.

🔑 **`lambda i: probabilities[i]`** — an anonymous one-expression function. `lambda args: expr` ≈
Java's `i -> probabilities[i]`.

🔑 **Generator expression** — `(i for i in range(...) if i != clear_index)` produces values lazily,
one at a time, without building a list. The surrounding `max(...)` consumes them.

Because `collapse` is pure (numbers in, `SkyResult` out), Chapter 15 tests it directly with made-up
probabilities — no model, no image needed. This is "A1+context": the **decision** is the robust
clear/cloudy collapse; the **genus** rides along as read-only context and never changes the advice.

### Data quality: the hard lesson
The first "clear" dataset was collected by *text-searching* Wikimedia for "clear blue sky" —
and a visual audit later showed ~98% of it was not sky at all (paintings, light bulbs, coats of
arms: images whose *descriptions* mention a clear sky). The model still reported ~97% accuracy,
because it had learned the much easier task "CCSN-style cloud photo vs. anything else." Three
takeaways worth remembering:

- **A good accuracy number can hide a broken dataset.** The metric was real; the task it
  measured was not the task we wanted. Always *look at the data*.
- **Match metadata, get metadata.** The fix was to fetch from human-curated *categories* and
  then screen the *pixels* (top of frame blue and smooth) before accepting an image — plus a
  final audit by eye on contact sheets.
- **Class boundaries are judgement calls.** Some CCSN genera (thin cirrus, Ci) are mostly blue
  sky with faint cloud; the binary collapse counts them as *cloudy*. That is accepted and
  deliberate: it can only underestimate yield (LOW instead of HIGH), never risk — the
  conservative direction. The "clear" class was likewise curated to genuinely cloudless skies.

---

## 13. Doing two things at once: threads and the sampler

This is the architectural heart (§2). Acquiring data is slow (a camera capture, a model inference);
answering an API request must be fast. So the program splits in two:

- A **background sampler** runs on a timer, writing the latest readings into memory.
- The **API** only *reads* that memory. It never captures or infers on request.

### The shared state
```python
# solar/state.py
class SourceState(Generic[T]):
    def __init__(self, freshness_threshold: timedelta) -> None:
        self._threshold = freshness_threshold
        self.value: T | None = None
        self.timestamp: datetime | None = None
        self.failure_count = 0

    def freshness(self, now: datetime) -> Freshness:
        if self.value is None or self.timestamp is None:
            return Freshness.UNAVAILABLE
        if now - self.timestamp <= self._threshold:
            return Freshness.OK
        return Freshness.STALE
```

🔑 **Generic class** — `SourceState[T]` is parameterised by the value type it holds:
`SourceState[EnvReading]`, `SourceState[SkyResult]`. mypy then tracks the real type of `.value`.

☕ **From Java** — `SourceState[T]` ≈ `class SourceState<T>`; `TypeVar("T")` is the `<T>`
declaration. `T | None` ≈ a nullable `T`.

🔑 **Freshness (ok / stale / unavailable)** — the program never fabricates data (§11). If a sample
hasn't updated within its window it ages into *stale*; if there was never a good value it is
*unavailable* (and the API returns `null`). A missed sample simply doesn't update the timestamp, so
staleness happens automatically.

### The sampler and threads
```python
# solar/sampler.py
class Sampler:
    def sample_environment(self) -> None:
        with self.source_lock:               # one thread samples at a time, end-to-end
            now = self._clock.now()
            try:
                reading = self._sensor.read()
            except SensorError as exc:
                logger.warning("environment sample failed: %s", exc)
                with self.state.lock:
                    self.state.environment.record_failure()
                return
            with self.state.lock:            # ...and state writes are atomic
                self.state.environment.update(reading, now)
                self.state.pressure_window.add(now, reading.pressure_hpa)
```

🔑 **Thread** — an independent line of execution within the same program. The sampler loop runs on
its own thread so it can sleep and sample on a timer while the web server answers requests on other
threads.

🔑 **Lock** — `with some_lock:` ensures only one thread runs the block at a time; the `with`
acquires on entry and releases on exit (even on error). There are two locks with two distinct
jobs. `source_lock` serialises *whole sampling operations*: sampling can be triggered both by
the background loop and by a web request (`POST /api/refresh`, demo scenarios), and neither the
camera driver nor the TFLite interpreter is thread-safe — so each sample runs alone from device
read to state write, and the demo controller holds the same lock while it swaps the simulated
inputs, making a scenario change atomic. `state.lock` makes each *write to the shared state*
atomic, so the API never reads a half-updated value.

🔑 **RLock (re-entrant lock)** — `source_lock` is an `RLock`: the thread that already holds it
may acquire it again without deadlocking. Needed because the demo controller calls `sample_*`
(which take the lock) while it is itself holding the lock. A plain `Lock` would freeze there.

☕ **From Java** — `RLock` ≈ `ReentrantLock` (and `synchronized` is reentrant by default);
Python's plain `threading.Lock` is *not* reentrant, which surprises Java developers.

☕ **From Java** — `with lock:` ≈ a `synchronized (lock) { ... }` block. A `threading.Thread` ≈ a
Java `Thread`; `threading.Event` (the loop's off-switch) ≈ a flag you check to stop cleanly.

🔑 **Graceful degradation** — each source is sampled in its *own* `try/except`. If the sensor
throws, we log it, bump a counter, leave the last good value intact, and **return** — the camera
and sun sampling still run. One broken source never crashes the loop or blocks the others (§11).

The loop itself wakes periodically and samples whatever is due:

```python
def _run(self) -> None:
    next_env = self._clock.now()
    next_sky = self._clock.now()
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

The cheap sensor samples often (~5 s); the expensive camera+model samples rarely (~60 s). Tests
never start this thread — they call `sample_environment()` and friends directly and drive the
injected clock, which is why the whole suite runs in milliseconds (Chapter 15).

---

## 14. The web layer: FastAPI and Pydantic

The **Controller** and **View** of MVC. We use **FastAPI**, a typed web framework, with
**Pydantic** models for the JSON shapes.

🔑 **FastAPI** — a Python web framework where you declare endpoints as functions and request/response
shapes as typed models; it validates inputs and generates interactive docs (`/docs`) automatically.

🔑 **Pydantic model** — a class whose typed fields are validated and converted to/from JSON. The
type annotations *are* the schema.

### One envelope for every reading
```python
T = TypeVar("T")

class Reading(BaseModel, Generic[T]):
    status: Freshness
    measured_at: datetime | None = None
    value: T | None = None
```

`Reading[SunPayload]`, `Reading[SkyPayload]`, … reuse one shape: a freshness `status`, a timestamp,
and the `value` (which is `null` when unavailable). Every reading looks the same to a client.

### An endpoint
```python
@router.get("/sun", response_model=Reading[SunPayload])
def sun(request: Request) -> Reading[SunPayload]:
    state = _sampler(request).state
    value = state.sun.value
    payload = None if value is None else SunPayload(
        azimuth=value.azimuth, elevation=value.elevation, is_daytime=value.is_daytime)
    return Reading[SunPayload](
        status=state.sun.freshness(_now(request)), measured_at=state.sun.timestamp, value=payload)
```

🔑 **Route decorator** — `@router.get("/sun", ...)` registers the function to answer `GET /api/sun`.
The `response_model` tells FastAPI the JSON shape (and documents it).

🔑 **Reading from cached state** — note the handler does no sampling. It reads `state.sun.value`,
formats it, and returns. That is why responses are fast and predictable (§2).

The handler reads runtime objects off `request.app.state`, where they were placed at startup:

```python
def create_app(config: Config, clock: Clock | None = None) -> FastAPI:
    clock = clock or SystemClock()
    components = build_components(config, clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        components.sampler.start()      # background thread begins
        try:
            yield                       # ← app serves requests here
        finally:
            components.sampler.stop()    # clean shutdown

    app = FastAPI(title="Solar Orientation Assistant", lifespan=lifespan)
    app.state.config = config
    app.state.sampler = components.sampler
    app.include_router(router)
    if config.mode is Mode.DEMO:
        app.include_router(demo_router)  # scenario endpoint exists only in demo mode
    return app
```

🔑 **lifespan** — FastAPI's startup/shutdown hook. Code before `yield` runs when the app boots
(start the sampler); code after runs at shutdown (stop it). The sampler's life is tied to the app's.

🔑 **`async def` / `await` / `yield`** — `async` marks a function the server can pause and resume
(here, around `yield`). You don't need to master async to read this code; just know the block before
`yield` is "startup" and after is "shutdown."

☕ **From Java** — `lifespan` ≈ a servlet context listener's `contextInitialized` /
`contextDestroyed`, or Spring's `@PostConstruct` / `@PreDestroy`. `app.state` ≈ application-scoped
attributes a handler can reach.

The HTTP convention (§11): every reading returns **200 OK** with the real status *inside* the body
(`ok`/`stale`/`unavailable`), so the response shape never changes. Only `/api/health` returns 503,
and only when the service is fundamentally broken.

### The demo scenario endpoint: driving the system without weather

Demo mode has one extra endpoint, `POST /api/demo/scenario` (`demo.py`). Its problem: risk
comes from a *3-hour* pressure window — waiting 3 hours per demo scenario is obviously out.
Its trick: because the sensor is simulated, the `DemoController` may legitimately *write
history*. It clears the window and refills it with a **dense, back-dated** recording — one
reading per sample interval across the last three hours — interpolated along the scenario's
pressure pattern:

```python
# solar/demo.py — a full, realistic 3-hour recording, not a few sparse points
steps = int(WINDOW / step)
for i in range(steps + 1):
    fraction = i / steps                      # 0.0 = 3 h ago, 1.0 = now
    window.add(now - WINDOW * (1 - fraction), _interpolate(pattern, fraction))
```

It has to be dense, not a handful of points, because the tendency now requires 80% coverage
(Chapter 9) — so the demo produces exactly the kind of data a real sensor would, and the risk
is computed identically to live mode. Then it points the simulated camera at the matching sky
photo, samples once, and the very next
`GET /api/recommendation` reflects the scenario — falling pressure reads as a 3-hour storm
trend that "happened" in a millisecond. The whole application runs under the sampler's
`source_lock`, so a background sample can never interleave with a half-applied scenario
(Chapter 13).

⚠️ **Pitfall** — scenario injection exists **only in demo mode**; the router is not even
mounted in live mode. A live advisory must never contain fabricated readings (§8) — the
mechanism's honesty depends on the sources being simulated ones.

🐍 **Pythonic** — note what the trick relies on: time is *data* here. Because everything asks
the injectable `Clock` (Chapter 5) and the window stores plain timestamps, "three hours ago"
is just an argument, not a wait.

Tests live in `tests/` and run with **pytest**. Because the hardware is behind interfaces and time
is injected, the entire suite runs off-Pi in well under a second.

🔑 **pytest** — Python's de-facto test framework. Any function named `test_*` is a test; a plain
`assert` checks a condition (pytest rewrites it to show a helpful message on failure).

```python
def test_classify_tendency_bands(tendency: float, expected: RiskLevel) -> None:
    assert classify_tendency(tendency) is expected
```

🔑 **`assert`** — raises an error (failing the test) if its condition is false. In tests, that is
the whole point. (Outside tests, asserts are for "this cannot happen" guards.)

### Fixtures and parametrize
```python
@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(REFERENCE_TIME)

@pytest.mark.parametrize(("tendency", "expected"), [
    (0.0, RiskLevel.LOW), (-1.6, RiskLevel.ELEVATED), (-6.1, RiskLevel.SEVERE),
])
def test_bands(tendency, expected): ...
```

🔑 **Fixture** — a reusable piece of test setup. A test that has a `clock` parameter automatically
receives the object the `clock` fixture returns. This is dependency injection for tests.

🔑 **Parametrize** — runs the same test once per row of data. One function becomes many cases (one
per band edge here), each reported separately.

☕ **From Java** — a fixture ≈ a JUnit `@BeforeEach`-produced object (but requested by parameter
name); `@parametrize` ≈ JUnit's `@ParameterizedTest` with `@MethodSource`.

### Invariant tests
Some tests assert *properties that must always hold*, rather than re-deriving an expected output:

```python
def test_single_axis_tilt_always_within_limits() -> None:
    rng = random.Random(1234)
    for _ in range(2000):
        ... # random sun position and random panel limits
        assert min_tilt <= angle.tilt <= max_tilt
```

🐍 **Pythonic / good practice** — asserting *invariants* over random inputs ("tilt is always in
range", "SEVERE never deploys", "the matrix is total") proves the logic generalises, instead of
over-fitting to hand-picked examples. The seed (`random.Random(1234)`) keeps failures reproducible.

### Integration test through the real web app
```python
@pytest.fixture
def client() -> TestClient:
    app = create_app(load_config(Path("config.demo.toml")), clock=ManualClock(DAYTIME))
    return TestClient(app)

def test_scenario_storm_is_safe(client: TestClient) -> None:
    body = client.post("/api/demo/scenario", json=STORM).json()
    assert body["recommendation"]["mode"] == "safe"
```

🔑 **TestClient** — FastAPI's in-process HTTP client. It calls the real app (routing, validation,
serialisation) without opening a real network port, so an integration test reads like a real client
but runs instantly. A daytime clock is injected so the sun is up and the recommendation is
meaningful (at night every mode is `REST`).

This is the project's integration test *and* its demo, from one set of scenario fixtures (§16) —
one source, two uses.

---

## 16. Glossary

| Term | Meaning |
|---|---|
| **ABC (abstract base class)** | A class that can't be instantiated and declares methods subclasses must implement; Python's `interface`/`abstract class`. |
| **`async` / `await`** | Marks functions a server can pause/resume; here only seen around the lifespan `yield`. |
| **azimuth / elevation** | Sun's compass bearing (0°=N…270°=W) and height above the horizon, in degrees. |
| **context manager (`with`)** | A block that guarantees setup/teardown (e.g. closing a file, releasing a lock), even on error. ≈ try-with-resources. |
| **dataclass** | A class whose `__init__`/`__eq__`/`__repr__` are generated from annotated fields; ≈ a Java `record`. |
| **decorator** | A function applied with `@name` above a definition to wrap/modify it (e.g. `@dataclass`, `@router.get`). |
| **deque** | Double-ended queue (`collections.deque`); fast at both ends; `maxlen` makes a self-trimming window. |
| **dependency injection** | Passing collaborators (clock, sensor) in, rather than calling globals — so tests can substitute fakes. |
| **duck typing** | Using an object based on the methods it has, not its declared type. |
| **enum / StrEnum** | A fixed set of named values; `StrEnum` members are also their string value (clean JSON). |
| **exception hierarchy** | Exceptions related by inheritance, so you can catch a family or one specific kind. |
| **extras** | Named optional dependency groups (`.[dev]`, `.[pi]`). |
| **f-string** | `f"...{expr}..."` string interpolation. |
| **fail fast** | Detect bad config/state at startup and refuse to run, with a clear message. |
| **fixture** | Reusable pytest setup, requested by parameter name. |
| **frozen** | `@dataclass(frozen=True)` → immutable instances. |
| **generic / TypeVar** | Type parameterisation: `SourceState[T]`, `Reading[SunPayload]`; ≈ Java generics. |
| **graceful degradation** | One failing data source degrades to stale/unavailable without crashing the rest. |
| **import (local)** | An `import` inside a function, run only when called — used to keep Pi-only libraries off the laptop. |
| **lambda** | An anonymous one-expression function: `lambda i: probs[i]`. |
| **lifespan** | FastAPI startup/shutdown hook (code before/after `yield`). |
| **lock** | Mutual-exclusion guard so only one thread mutates shared state at a time. |
| **module / package** | A `.py` file / a folder of them (with `__init__.py`). |
| **mypy** | Static type checker that verifies the type hints. |
| **None** | Python's `null`; test with `is None`. |
| **parametrize** | Run one test once per row of input data. |
| **Protocol** | A *structural* interface: matching method shape is enough, no `implements` needed. |
| **pure function** | Output depends only on input, no side effects; trivially testable. |
| **Pydantic model** | A typed class FastAPI validates/serialises to JSON. |
| **REST API / JSON** | HTTP request/response interface returning structured text data. |
| **self** | The current instance (Python's explicit `this`). |
| **TestClient** | In-process HTTP client that exercises the real FastAPI app without a network port. |
| **thread / Event** | Independent line of execution / a flag used to stop a loop cleanly. |
| **TOML / tomllib** | Config file format / Python's built-in reader for it. |
| **truthiness** | Empty collections, `0`, `""`, `None` are "falsy"; used in `while deque:`. |
| **tuple / unpacking** | Fixed-length immutable sequence `(a, b)` / assigning its parts: `a, b = pair`. |
| **type hint** | An annotation (`x: int`, `-> bool`) checked by mypy, ignored at runtime. |
| **TensorFlow Lite (`.tflite`)** | Compact on-device model format; run on the Pi with `tflite-runtime`. |
| **venv** | Per-project private Python + libraries (`.venv/`). |

---

*End of textbook. The code it describes lives in `solar/`; the model-training scripts in
`training/`; the agreed scope in `REQUIREMENTS.md`.*
