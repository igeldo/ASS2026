"""The recommendation policy — the decision layer (REQUIREMENTS §10, FR5).

This turns the three pure inputs (sun, sky, risk) into advice by weighing **reward** (expected
yield) against **risk**. It is kept separate from the risk *measurement* (§9): policy can change
here without touching how risk is measured.

Three parts:
  1. :func:`expected_yield` — the reward (NONE / LOW / HIGH / UNKNOWN).
  2. :func:`decide_mode` — the §10 decision matrix (risk × yield → mode).
  3. angle maths — :func:`dual_axis_angle` and :func:`single_axis_angle`.
:func:`build_recommendation` ties them together and writes the plain-language rationale.

⚠️ **Pitfall** — sky is *reward* context, never a safety authority. A clear sky never lowers
   risk; it only raises the expected yield (§9).
"""

import math

from solar.domain.models import (
    Angle,
    ExpectedYield,
    Recommendation,
    RecommendationMode,
    RiskLevel,
    RiskResult,
    SkyCondition,
    SkyResult,
    SunPosition,
    YieldPriority,
)

# Below this solar elevation, even a clear sky yields little — treat as LOW, not HIGH (§10).
MIN_ELEVATION_FOR_HIGH_YIELD = 10.0


# --- 1. Expected yield (the reward) --------------------------------------------------------


def expected_yield(sun: SunPosition, sky: SkyResult | None) -> ExpectedYield:
    """How much energy we'd expect right now (§10). ``sky=None`` means stale/unavailable (§11)."""
    if not sun.is_daytime:
        return ExpectedYield.NONE
    if sky is None:
        return ExpectedYield.UNKNOWN  # daytime, but we can't see the sky
    if sky.condition is SkyCondition.CLEAR and sun.elevation >= MIN_ELEVATION_FOR_HIGH_YIELD:
        return ExpectedYield.HIGH
    return ExpectedYield.LOW  # cloudy, or sun very low


# --- 2. Decision matrix (risk × yield → mode) ----------------------------------------------


def decide_mode(risk: RiskLevel, yield_: ExpectedYield) -> RecommendationMode:
    """The §10 decision matrix, as readable branches. Total over every (risk, yield) pair.

    Mapping (mirrors the §10 table; UNKNOWN yield is treated conservatively, like LOW —
    daytime but no clear-sky bonus, so it never earns the discretionary CAUTION at HIGH risk):

        yield NONE (night)            → REST, always
        risk LOW / ELEVATED           → TRACK
        risk SEVERE                   → SAFE   (the safety floor — retract regardless)
        risk HIGH                     → CAUTION if yield HIGH else SAFE
        risk UNKNOWN (blind guard)    → CAUTION (never confidently deploys)
    """
    if yield_ is ExpectedYield.NONE:
        return RecommendationMode.REST
    if risk in (RiskLevel.LOW, RiskLevel.ELEVATED):
        return RecommendationMode.TRACK
    if risk is RiskLevel.SEVERE:
        return RecommendationMode.SAFE
    if risk is RiskLevel.HIGH:
        return RecommendationMode.CAUTION if yield_ is ExpectedYield.HIGH else RecommendationMode.SAFE
    # risk is UNKNOWN
    return RecommendationMode.CAUTION


# --- 3. Angle maths ------------------------------------------------------------------------


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def dual_axis_angle(sun: SunPosition) -> Angle:
    """Point straight at the sun: azimuth = sun azimuth, tilt = 90° − elevation (FR5).

    Tilt is clamped to the physical [0°, 90°] range so a below-horizon sun doesn't produce a
    nonsensical angle (the mode will be REST at night anyway).
    """
    tilt = _clamp(90.0 - sun.elevation, 0.0, 90.0)
    return Angle(azimuth=sun.azimuth, tilt=tilt)


def single_axis_angle(sun: SunPosition, fixed_azimuth: float, min_tilt: float,
                      max_tilt: float) -> Angle:
    """Optimal tilt for the panel's *fixed* azimuth (FR5) — a richer calc than dual-axis.

    The panel can only change tilt; its azimuth is fixed. We pick the tilt that points the
    panel normal as close to the sun as possible. Maximising the alignment
    ``cos(elev)·cos(Δaz)·sin(tilt) + sin(elev)·cos(tilt)`` gives
    ``tilt* = atan2(cos(elev)·cos(Δaz), sin(elev))`` where Δaz is the azimuth mismatch.
    When the sun is behind the panel or below the horizon this can fall outside the panel's
    travel, so we clamp to [min_tilt, max_tilt].
    """
    elev = math.radians(sun.elevation)
    delta_az = math.radians(sun.azimuth - fixed_azimuth)
    horizontal = math.cos(elev) * math.cos(delta_az)
    vertical = math.sin(elev)
    optimal = math.degrees(math.atan2(horizontal, vertical))
    return Angle(azimuth=fixed_azimuth, tilt=_clamp(optimal, min_tilt, max_tilt))


# --- 4. Assemble the recommendation + rationale --------------------------------------------


def build_recommendation(
    sun: SunPosition,
    sky: SkyResult | None,
    risk: RiskResult,
    yield_priority: YieldPriority,
    fixed_azimuth: float,
    min_tilt: float,
    max_tilt: float,
) -> Recommendation:
    """Combine the inputs into the full advice (FR5). Angles are always the tracking optimum;
    the *mode* says whether to deploy to them, retract, or rest."""
    reward = expected_yield(sun, sky)
    mode = decide_mode(risk.level, reward)
    return Recommendation(
        mode=mode,
        expected_yield=reward,
        risk_level=risk.level,
        yield_priority=yield_priority,
        dual_axis=dual_axis_angle(sun),
        single_axis=single_axis_angle(sun, fixed_azimuth, min_tilt, max_tilt),
        rationale=_rationale(mode, risk, reward, yield_priority, sky_known=sky is not None),
    )


def _rationale(
    mode: RecommendationMode,
    risk: RiskResult,
    reward: ExpectedYield,
    yield_priority: YieldPriority,
    sky_known: bool,
) -> str:
    """A plain-language explanation of the advice (§10), tailored to the mode."""
    if mode is RecommendationMode.REST:
        note = " Risk is elevated, but there is nothing to deploy at night." if risk.level in (
            RiskLevel.HIGH, RiskLevel.SEVERE) else ""
        return "Sun is below the horizon — nothing to gain; panel parked." + note

    if mode is RecommendationMode.SAFE:
        return f"Storm risk {risk.level.value} ({risk.reasons[0]}) — retract to the safe flat position."

    if mode is RecommendationMode.TRACK:
        if risk.level is RiskLevel.UNKNOWN:
            return ("Deploying to track the sun, but the storm guard is blind "
                    "(insufficient pressure history) — risk is UNKNOWN, not low.")
        risk_phrase = ("low storm risk" if risk.level is RiskLevel.LOW
                       else "storm risk elevated but not dangerous")
        reward_phrase = {
            ExpectedYield.HIGH: "clear sky",
            ExpectedYield.LOW: "limited yield (cloudy or low sun)",
            ExpectedYield.UNKNOWN: "sky data stale, so yield is unknown",
        }[reward]
        return f"Deploy and track the sun — {risk_phrase}, {reward_phrase}."

    # mode is CAUTION — discretionary, resolved by yield_priority (§10).
    blind = risk.level is RiskLevel.UNKNOWN
    cause = ("the storm guard is blind (risk UNKNOWN)" if blind
             else f"storm risk is {risk.level.value} ({risk.reasons[0]})")
    if yield_priority is YieldPriority.ENERGY:
        return (f"Risky, but potentially worthwhile — {cause}. "
                "Proceeding to track because energy generation is the priority.")
    return (f"Risky and discretionary — {cause}. "
            "Retracting to the safe position because safety is the priority.")
