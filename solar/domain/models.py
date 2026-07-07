"""Domain data models — the *Model* layer of MVC (REQUIREMENTS §13).

These are plain, immutable value objects: enums for the fixed vocabularies (risk levels,
modes, ...) and frozen dataclasses for readings and results. They carry no behaviour and no
framework types — the REST layer converts them to its own Pydantic response shapes at the
boundary, keeping the domain independent of FastAPI.

🔑 **dataclass** — a decorator that writes the boilerplate ``__init__``/``__repr__``/``__eq__``
   for a class whose job is to hold fields. ``frozen=True`` makes instances immutable (like a
   record). (See textbook: "Dataclasses".)
🔑 **StrEnum** — an enum whose members *are* strings, so they serialise straight to clean JSON
   (e.g. ``"clear"``) with no extra conversion. (Python 3.11+.)
☕ **From Java** — dataclasses ≈ records; StrEnum ≈ an enum whose ``toString`` is the wire value.
"""

import math
from dataclasses import dataclass, field
from enum import StrEnum


# --- Fixed vocabularies (enums) ------------------------------------------------------------


class Mode(StrEnum):
    """Which data sources the service runs against (§4)."""

    LIVE = "live"
    DEMO = "demo"


class YieldPriority(StrEnum):
    """The caller's risk appetite, used to resolve a CAUTION recommendation (§10)."""

    SAFETY = "safety"
    ENERGY = "energy"


class SkyCondition(StrEnum):
    """The coarse, robust sky judgement from the camera/ML (§7)."""

    CLEAR = "clear"
    CLOUDY = "cloudy"


class RiskLevel(StrEnum):
    """Storm-risk level from the pressure tendency (§9).

    Severity order is UNKNOWN < LOW < ELEVATED < HIGH < SEVERE.
    UNKNOWN means "we cannot tell" (blind sensor / warm-up) and is never treated as LOW.
    """

    UNKNOWN = "unknown"
    LOW = "low"
    ELEVATED = "elevated"
    HIGH = "high"
    SEVERE = "severe"


class ExpectedYield(StrEnum):
    """The reward side of the decision: how much energy we'd expect right now (§10)."""

    NONE = "none"        # night — sun below the horizon
    LOW = "low"          # daytime but cloudy, or sun very low
    HIGH = "high"        # daytime, clear sky, sun reasonably high
    UNKNOWN = "unknown"  # sky data stale/unavailable (§11)


class RecommendationMode(StrEnum):
    """The advice the policy produces (§10)."""

    TRACK = "track"      # deploy, face the sun
    SAFE = "safe"        # retract to the protective flat position
    REST = "rest"        # night — parked; nothing to gain
    CAUTION = "caution"  # risky but maybe worthwhile — resolved by yield_priority


class Freshness(StrEnum):
    """Per-source freshness state in the API envelope (§11)."""

    OK = "ok"                    # sampled within its freshness window
    STALE = "stale"              # last-good value served, but aged past the threshold
    UNAVAILABLE = "unavailable"  # no good value yet → value is null, never faked


# --- Value objects (frozen dataclasses) ----------------------------------------------------


@dataclass(frozen=True)
class SunPosition:
    """Where the sun is, from time + location (FR1). Angles in degrees."""

    azimuth: float       # compass degrees: 0=N, 90=E, 180=S, 270=W
    elevation: float     # degrees above the horizon (negative = below)
    is_daytime: bool


@dataclass(frozen=True)
class EnvReading:
    """A single environment reading (FR3).

    The value object every source must produce, whatever the hardware behind the port. It
    validates on construction, so an implausible or non-numeric reading can never enter the
    system: any source that would emit one raises here, and the sampler treats that like any
    failed read (§11). Bounds are sensor-agnostic, physically-reasonable Earth-surface values.

    🔑 **__post_init__** — a hook dataclasses run right after the generated ``__init__``; used
       here to validate the fields. (See textbook: "Dataclasses".)
    """

    temperature_c: float
    humidity_pct: float
    pressure_hpa: float
    gas_resistance_ohms: float

    def __post_init__(self) -> None:
        self._check("temperature_c", self.temperature_c, -100.0, 80.0)
        self._check("humidity_pct", self.humidity_pct, 0.0, 100.0)
        self._check("pressure_hpa", self.pressure_hpa, 700.0, 1200.0)
        if not math.isfinite(self.gas_resistance_ohms) or self.gas_resistance_ohms <= 0.0:
            raise ValueError(f"gas_resistance_ohms out of range: {self.gas_resistance_ohms!r} "
                             "(expected > 0)")

    @staticmethod
    def _check(name: str, value: float, low: float, high: float) -> None:
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{name} out of range: {value!r} (expected {low}..{high})")


@dataclass(frozen=True)
class SkyResult:
    """The smoothed sky classification + how confident the model was (FR2, §7).

    ``cloud_type`` is the predicted CCSN cloud genus (e.g. "Cu", "Cb") reported as read-only
    *context* (A1+context) — it never affects the recommendation, which uses only the
    clear/cloudy ``condition``. It is ``None`` for clear skies and for the simulated classifier,
    which has no genus.
    """

    condition: SkyCondition
    confidence: float           # 0.0–1.0
    cloud_type: str | None = None


@dataclass(frozen=True)
class RiskResult:
    """The storm-risk assessment (FR4, §9): a level plus human-readable reasons."""

    level: RiskLevel
    tendency_hpa_3h: float | None  # signed pressure change; None when it can't be computed
    observed_span_minutes: float | None = None  # how much history backs it (extrapolation cue)
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Angle:
    """A panel orientation. Azimuth in compass degrees, tilt in degrees from horizontal."""

    azimuth: float
    tilt: float


@dataclass(frozen=True)
class Recommendation:
    """The combined advice (FR5, §10): a mode, both angle variants, and a rationale."""

    mode: RecommendationMode
    expected_yield: ExpectedYield
    risk_level: RiskLevel
    yield_priority: YieldPriority
    dual_axis: Angle     # point straight at the sun
    single_axis: Angle   # optimal tilt for the panel's fixed azimuth
    rationale: str
