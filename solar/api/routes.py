"""REST endpoint handlers — the *Controller* of MVC (REQUIREMENTS §8, §11).

Handlers never sample hardware; they only read the cached :class:`~solar.state.LatestState`
the background sampler maintains (§2), so responses are fast and predictable. Every reading is
returned in the shared :class:`Reading` envelope with HTTP 200 and an in-body ``status`` (§11);
``/api/health`` is the only endpoint that returns 503.

Runtime objects (config, clock, sampler, demo controller) live on ``request.app.state`` and are
wired up in :mod:`solar.api.app`.
"""

import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from solar.config import Config
from solar.demo import SCENARIOS
from solar.domain.models import Freshness, YieldPriority
from solar.domain.recommendation import build_recommendation
from solar.sampler import Sampler
from solar.state import SourceState
from solar.api.schemas import (
    AnglePayload,
    EnvironmentPayload,
    HealthResponse,
    Reading,
    RecommendationResponse,
    RiskPayload,
    ScenarioRequest,
    ScenarioResponse,
    ScenarioSummary,
    SkyPayload,
    SourceStatus,
    StatusResponse,
    SunPayload,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")
demo_router = APIRouter(prefix="/api/demo")


# --- small typed accessors for the runtime objects on app.state ----------------------------
# app.state is untyped (Starlette stores arbitrary attributes on it), so these one-liners are
# the single place where its contents get their real types back.


def _sampler(request: Request) -> Sampler:
    sampler: Sampler = request.app.state.sampler
    return sampler


def _config(request: Request) -> Config:
    config: Config = request.app.state.config
    return config


def _now(request: Request) -> datetime:
    now: datetime = request.app.state.clock.now()
    return now


# --- health & status -----------------------------------------------------------------------


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    """Liveness. 503 only if fundamentally broken — here, if even the sun (pure maths) is
    missing, which means the sampler never primed the state (§8)."""
    if _sampler(request).state.sun.value is None:
        raise HTTPException(status_code=503, detail="service not ready")
    return HealthResponse(status="ok")


@router.get("/status", response_model=StatusResponse)
def status(request: Request) -> StatusResponse:
    """Mode plus each source's freshness, failure count and last-sample time (§8)."""
    state = _sampler(request).state
    now = _now(request)

    def source(holder: SourceState[Any]) -> SourceStatus:
        # One mapping shared by all three sources; Any because the payload type is irrelevant.
        return SourceStatus(
            status=holder.freshness(now),
            failure_count=holder.failure_count,
            last_sample=holder.timestamp,
        )

    return StatusResponse(
        mode=state.mode,
        sources={
            "sun": source(state.sun),
            "environment": source(state.environment),
            "sky": source(state.sky),
        },
    )


# --- per-source readings -------------------------------------------------------------------


@router.get("/sun", response_model=Reading[SunPayload])
def sun(request: Request) -> Reading[SunPayload]:
    state = _sampler(request).state
    value = state.sun.value
    payload = None if value is None else SunPayload(
        azimuth=value.azimuth, elevation=value.elevation, is_daytime=value.is_daytime)
    return Reading[SunPayload](
        status=state.sun.freshness(_now(request)), measured_at=state.sun.timestamp, value=payload)


@router.get("/environment", response_model=Reading[EnvironmentPayload])
def environment(request: Request) -> Reading[EnvironmentPayload]:
    state = _sampler(request).state
    value = state.environment.value
    payload = None if value is None else EnvironmentPayload(
        temperature_c=value.temperature_c, humidity_pct=value.humidity_pct,
        pressure_hpa=value.pressure_hpa, gas_resistance_ohms=value.gas_resistance_ohms)
    return Reading[EnvironmentPayload](
        status=state.environment.freshness(_now(request)),
        measured_at=state.environment.timestamp, value=payload)


@router.get("/sky", response_model=Reading[SkyPayload])
def sky(request: Request) -> Reading[SkyPayload]:
    state = _sampler(request).state
    value = state.sky.value
    payload = None if value is None else SkyPayload(
        condition=value.condition, confidence=value.confidence, cloud_type=value.cloud_type)
    return Reading[SkyPayload](
        status=state.sky.freshness(_now(request)), measured_at=state.sky.timestamp, value=payload)


@router.get("/risk", response_model=Reading[RiskPayload])
def risk(request: Request) -> Reading[RiskPayload]:
    state = _sampler(request).state
    now = _now(request)
    result = state.risk(now)  # always present (UNKNOWN when the sensor is blind)
    payload = RiskPayload(
        level=result.level, tendency_hpa_3h=result.tendency_hpa_3h,
        observed_span_minutes=result.observed_span_minutes, reasons=result.reasons)
    # Risk inherits the environment's freshness — it is only as fresh as the sensor behind it.
    return Reading[RiskPayload](
        status=state.environment.freshness(now), measured_at=state.environment.timestamp,
        value=payload)


# --- recommendation (always available — sun is pure maths, §11) ----------------------------


@router.get("/recommendation", response_model=RecommendationResponse)
def recommendation(
    request: Request,
    yield_priority: YieldPriority | None = Query(
        default=None, description="Per-request risk appetite; falls back to the config default."),
) -> RecommendationResponse:
    return _recommendation(request, yield_priority)


@router.post("/refresh", response_model=StatusResponse)
def refresh(request: Request) -> StatusResponse:
    """Force an immediate sampling cycle, then report the new per-source status (§8)."""
    _sampler(request).cycle()
    return status(request)


# --- demo-only scenario control (registered only in demo mode, §8) -------------------------


@demo_router.get("/scenarios", response_model=list[ScenarioSummary])
def scenarios() -> list[ScenarioSummary]:
    """List the curated scenarios that ``POST /api/demo/scenario`` accepts by name (§4, §8)."""
    return [
        ScenarioSummary(name=s.name, description=s.description,
                        pressure_pattern=s.pressure_pattern, sky=s.sky)
        for s in SCENARIOS.values()
    ]


@demo_router.post("/scenario", response_model=ScenarioResponse)
def scenario(request: Request, body: ScenarioRequest) -> ScenarioResponse:
    controller = request.app.state.demo
    if controller is None:  # belt-and-braces: this router isn't mounted in live mode
        raise HTTPException(status_code=404, detail="demo scenarios are not available")

    # Resolve either a curated scenario name, or an inline pressure_pattern + sky.
    name: str | None = None
    if body.name is not None:
        curated = SCENARIOS.get(body.name)
        if curated is None:
            known = ", ".join(SCENARIOS)
            raise HTTPException(status_code=422, detail=f"unknown scenario '{body.name}'; known: {known}")
        pattern, sky, name = curated.pressure_pattern, curated.sky, curated.name
    elif body.pressure_pattern and body.sky is not None:
        pattern, sky = body.pressure_pattern, body.sky
    else:
        raise HTTPException(
            status_code=422,
            detail="provide either a scenario 'name', or both 'pressure_pattern' and 'sky'")

    try:
        controller.apply(pattern, sky)
    except OSError as exc:  # a demo image deleted/unreadable after startup validation (§15)
        raise HTTPException(status_code=500, detail=f"demo sky image unavailable: {exc}") from exc
    return ScenarioResponse(applied=True, scenario=name, recommendation=_recommendation(request, None))


# --- shared recommendation builder ---------------------------------------------------------


def _recommendation(request: Request, yield_priority: YieldPriority | None) -> RecommendationResponse:
    state = _sampler(request).state
    config = _config(request)
    now = _now(request)

    sun_value = state.sun.value
    if sun_value is None:  # only if the sampler never primed — health would already be 503
        raise HTTPException(status_code=503, detail="sun position not available")

    # A stale/unavailable sky is treated as no sky → expected_yield becomes UNKNOWN (§11).
    sky_fresh = state.sky.freshness(now)
    sky_value = state.sky.value if sky_fresh is Freshness.OK else None

    priority = yield_priority or config.recommendation.default_yield_priority
    rec = build_recommendation(
        sun=sun_value, sky=sky_value, risk=state.risk(now), yield_priority=priority,
        fixed_azimuth=config.panel.fixed_azimuth, min_tilt=config.panel.min_tilt,
        max_tilt=config.panel.max_tilt)

    return RecommendationResponse(
        mode=rec.mode, expected_yield=rec.expected_yield, risk_level=rec.risk_level,
        yield_priority=rec.yield_priority,
        sky_condition=sky_value.condition if sky_value is not None else None,
        sky_status=sky_fresh,
        dual_axis=AnglePayload(azimuth=rec.dual_axis.azimuth, tilt=rec.dual_axis.tilt),
        single_axis=AnglePayload(azimuth=rec.single_axis.azimuth, tilt=rec.single_axis.tilt),
        rationale=rec.rationale)
