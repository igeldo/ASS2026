"""Pydantic response/request models — the *View* of MVC (REQUIREMENTS §8, §11).

These define the JSON shapes FastAPI validates and serialises. Every per-source reading is
wrapped in the same :class:`Reading` envelope: a freshness ``status``, the measurement
timestamp, and the ``value`` (``null`` when unavailable — never faked, §11). The HTTP status is
always 200 with the status carried *inside* the body (§11); ``/api/health`` is the exception.

🔑 **Pydantic model** — a class whose fields are validated and (de)serialised to/from JSON by
   FastAPI; the type annotations *are* the schema. (See textbook: "Pydantic & FastAPI".)
🔑 **Generic model** — ``Reading[SunPayload]`` reuses one envelope for every payload type, so
   all sources share an identical shape. (See ``state.py`` for the Generic note.)
"""

from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel

from solar.domain.models import (
    ExpectedYield,
    Freshness,
    Mode,
    RecommendationMode,
    RiskLevel,
    SkyCondition,
    YieldPriority,
)

T = TypeVar("T")


class Reading(BaseModel, Generic[T]):
    """The shared envelope for every per-source reading (§11)."""

    status: Freshness
    measured_at: datetime | None = None
    value: T | None = None


# --- Per-source payloads -------------------------------------------------------------------


class SunPayload(BaseModel):
    azimuth: float
    elevation: float
    is_daytime: bool


class EnvironmentPayload(BaseModel):
    temperature_c: float
    humidity_pct: float
    pressure_hpa: float
    gas_resistance_ohms: float


class SkyPayload(BaseModel):
    condition: SkyCondition
    confidence: float
    cloud_type: str | None = None  # predicted CCSN genus, context only (A1+context, §7)


class RiskPayload(BaseModel):
    level: RiskLevel
    tendency_hpa_3h: float | None
    observed_span_minutes: float | None  # how much history backs the tendency (extrapolation cue)
    reasons: list[str]


# --- Recommendation (always available — sun is pure maths, §11) ----------------------------


class AnglePayload(BaseModel):
    azimuth: float
    tilt: float


class RecommendationResponse(BaseModel):
    mode: RecommendationMode
    expected_yield: ExpectedYield
    risk_level: RiskLevel
    yield_priority: YieldPriority
    sky_condition: SkyCondition | None  # the reward qualifier; null if sky is unavailable
    sky_status: Freshness
    dual_axis: AnglePayload
    single_axis: AnglePayload
    rationale: str


# --- Health & status -----------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: str  # "ok"; the endpoint returns HTTP 503 when fundamentally broken (§8)


class SourceStatus(BaseModel):
    status: Freshness
    failure_count: int
    last_sample: datetime | None


class StatusResponse(BaseModel):
    mode: Mode
    sources: dict[str, SourceStatus]


# --- Demo scenario control (demo mode only, §8) --------------------------------------------


class ScenarioRequest(BaseModel):
    """Inject a scenario into the simulated sources (§8).

    Provide **either** a curated scenario ``name`` (see ``GET /api/demo/scenarios``), **or** an
    inline scenario: a ``pressure_pattern`` (hPa, oldest → newest, spread across the last ~3 h to
    seed the window so risk reflects it at once) plus a ``sky`` for the simulated camera.
    If both are given, the curated ``name`` wins.
    """

    name: str | None = None
    pressure_pattern: list[float] | None = None
    sky: SkyCondition | None = None


class ScenarioSummary(BaseModel):
    """A curated scenario, as listed by ``GET /api/demo/scenarios``."""

    name: str
    description: str
    pressure_pattern: list[float]
    sky: SkyCondition


class ScenarioResponse(BaseModel):
    applied: bool
    scenario: str | None  # the curated name, if one was used
    recommendation: RecommendationResponse
