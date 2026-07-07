"""Unit tests for the recommendation policy (§10, §16): the expected-yield rules, one case
per decision-matrix cell, yield_priority flipping CAUTION, and known single-axis tilts."""

import pytest

from solar.domain.models import (
    ExpectedYield,
    RecommendationMode,
    RiskLevel,
    RiskResult,
    SkyCondition,
    SkyResult,
    SunPosition,
    YieldPriority,
)
from solar.domain.recommendation import (
    build_recommendation,
    decide_mode,
    expected_yield,
    single_axis_angle,
)

CLEAR = SkyResult(SkyCondition.CLEAR, confidence=0.9)
CLOUDY = SkyResult(SkyCondition.CLOUDY, confidence=0.9)


def sun(elevation: float, azimuth: float = 180.0) -> SunPosition:
    return SunPosition(azimuth=azimuth, elevation=elevation, is_daytime=elevation > 0.0)


def risk(level: RiskLevel) -> RiskResult:
    return RiskResult(level=level, tendency_hpa_3h=-2.0, reasons=["pressure falling 2.0 hPa/3h"])


# --- expected yield -------------------------------------------------------------------------


def test_yield_none_at_night() -> None:
    assert expected_yield(sun(-5.0), CLEAR) is ExpectedYield.NONE


def test_yield_unknown_when_sky_missing() -> None:
    assert expected_yield(sun(40.0), None) is ExpectedYield.UNKNOWN


def test_yield_high_clear_and_high_sun() -> None:
    assert expected_yield(sun(40.0), CLEAR) is ExpectedYield.HIGH


def test_yield_low_when_cloudy() -> None:
    assert expected_yield(sun(40.0), CLOUDY) is ExpectedYield.LOW


def test_yield_low_when_sun_too_low_even_if_clear() -> None:
    assert expected_yield(sun(3.0), CLEAR) is ExpectedYield.LOW


# --- decision matrix: one case per §10 cell -------------------------------------------------

M = RecommendationMode


@pytest.mark.parametrize(
    ("level", "yld", "mode"),
    [
        (RiskLevel.LOW, ExpectedYield.NONE, M.REST),
        (RiskLevel.LOW, ExpectedYield.LOW, M.TRACK),
        (RiskLevel.LOW, ExpectedYield.HIGH, M.TRACK),
        (RiskLevel.ELEVATED, ExpectedYield.NONE, M.REST),
        (RiskLevel.ELEVATED, ExpectedYield.LOW, M.TRACK),
        (RiskLevel.ELEVATED, ExpectedYield.HIGH, M.TRACK),
        (RiskLevel.HIGH, ExpectedYield.NONE, M.REST),
        (RiskLevel.HIGH, ExpectedYield.LOW, M.SAFE),
        (RiskLevel.HIGH, ExpectedYield.HIGH, M.CAUTION),
        (RiskLevel.SEVERE, ExpectedYield.NONE, M.REST),
        (RiskLevel.SEVERE, ExpectedYield.LOW, M.SAFE),
        (RiskLevel.SEVERE, ExpectedYield.HIGH, M.SAFE),
        (RiskLevel.UNKNOWN, ExpectedYield.NONE, M.REST),
        (RiskLevel.UNKNOWN, ExpectedYield.LOW, M.CAUTION),
        (RiskLevel.UNKNOWN, ExpectedYield.HIGH, M.CAUTION),
    ],
)
def test_decision_matrix_cell(level: RiskLevel, yld: ExpectedYield, mode: M) -> None:
    assert decide_mode(level, yld) is mode


# --- yield_priority resolves CAUTION --------------------------------------------------------


def test_caution_resolution_differs_by_priority() -> None:
    # HIGH risk + clear high sun → CAUTION (a discretionary cell).
    energy = build_recommendation(sun(40.0), CLEAR, risk(RiskLevel.HIGH),
                                  YieldPriority.ENERGY, 180.0, 0.0, 90.0)
    safety = build_recommendation(sun(40.0), CLEAR, risk(RiskLevel.HIGH),
                                  YieldPriority.SAFETY, 180.0, 0.0, 90.0)
    assert energy.mode is M.CAUTION and safety.mode is M.CAUTION  # mode is the honest state
    assert "Proceeding" in energy.rationale     # energy-first → deploy
    assert "Retracting" in safety.rationale     # safety-first → retract


# --- single-axis tilt: known cases ----------------------------------------------------------


def test_single_axis_matches_dual_when_azimuth_aligned() -> None:
    # Panel azimuth == sun azimuth → optimal tilt is exactly 90 − elevation.
    angle = single_axis_angle(sun(40.0, azimuth=180.0), fixed_azimuth=180.0,
                              min_tilt=0.0, max_tilt=90.0)
    assert angle.tilt == pytest.approx(50.0)
    assert angle.azimuth == 180.0


def test_single_axis_clamps_when_sun_behind_panel() -> None:
    # Sun in the north, panel faces south → optimal tilt is negative → clamp to min_tilt.
    angle = single_axis_angle(sun(20.0, azimuth=0.0), fixed_azimuth=180.0,
                              min_tilt=5.0, max_tilt=85.0)
    assert angle.tilt == 5.0
