"""Randomized / exhaustive invariant tests (§16).

These assert *properties* that must hold for every input — never re-derived expected outputs —
so they prove the logic generalises rather than overfitting to fixtures. We use the stdlib
``random`` with a fixed seed for reproducibility.
"""

import random

from solar.domain.models import (
    ExpectedYield,
    RecommendationMode,
    RiskLevel,
    SunPosition,
)
from solar.domain.recommendation import decide_mode, single_axis_angle

ALL_YIELDS = list(ExpectedYield)
ALL_RISKS = list(RiskLevel)

# "Safety" ranking: how retracted/parked a mode is. TRACK deploys (least safe); SAFE and REST
# are both non-deployed (most safe); CAUTION sits between.
SAFETY_RANK = {
    RecommendationMode.TRACK: 0,
    RecommendationMode.CAUTION: 1,
    RecommendationMode.SAFE: 2,
    RecommendationMode.REST: 2,
}

# The genuine severity progression (excludes UNKNOWN, which means "can't tell", not a severity).
SEVERITY = [RiskLevel.LOW, RiskLevel.ELEVATED, RiskLevel.HIGH, RiskLevel.SEVERE]


def test_matrix_is_total() -> None:
    # Every (risk, yield) pair returns a valid mode — no gaps, no exceptions.
    for level in ALL_RISKS:
        for yld in ALL_YIELDS:
            assert isinstance(decide_mode(level, yld), RecommendationMode)


def test_severe_never_deploys() -> None:
    # The safety floor: under SEVERE risk the panel is never deployed (SAFE, or REST at night).
    for yld in ALL_YIELDS:
        assert decide_mode(RiskLevel.SEVERE, yld) in (RecommendationMode.SAFE, RecommendationMode.REST)


def test_monotonic_in_risk() -> None:
    # For a fixed yield, higher real risk is never *less* safe.
    for yld in ALL_YIELDS:
        ranks = [SAFETY_RANK[decide_mode(level, yld)] for level in SEVERITY]
        assert ranks == sorted(ranks), f"non-monotonic for yield {yld}: {ranks}"


def test_single_axis_tilt_always_within_limits() -> None:
    rng = random.Random(1234)
    for _ in range(2000):
        elevation = rng.uniform(-90.0, 90.0)
        sun = SunPosition(
            azimuth=rng.uniform(0.0, 360.0),
            elevation=elevation,
            is_daytime=elevation > 0.0,
        )
        min_tilt = rng.uniform(0.0, 45.0)
        max_tilt = rng.uniform(min_tilt, 90.0)
        angle = single_axis_angle(sun, rng.uniform(0.0, 360.0), min_tilt, max_tilt)
        assert min_tilt <= angle.tilt <= max_tilt
