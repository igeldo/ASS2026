"""Tests for the risk logic (§9, §16): the band classifier on direct values, and the rolling
window's warm-up / coverage / tendency behaviour driven by injected timestamps.

The window now requires *dense* coverage (§9), so tests fill it with a realistic stream of
readings at the sampling cadence rather than a couple of sparse points."""

from datetime import timedelta

import pytest

from solar.domain.models import RiskLevel
from solar.domain.risk import (
    DEFAULT_INTERVAL,
    WINDOW,
    PressureWindow,
    _classify_tendency,
    assess_risk,
)
from tests.conftest import REFERENCE_TIME


def fill(window: PressureWindow, start_p: float, end_p: float, span: timedelta) -> None:
    """Add a dense linear pressure ramp from ``start_p`` to ``end_p`` over ``span``."""
    steps = int(span / DEFAULT_INTERVAL)
    for i in range(steps + 1):
        pressure = start_p + (end_p - start_p) * (i / steps)
        window.add(REFERENCE_TIME + DEFAULT_INTERVAL * i, pressure)


@pytest.mark.parametrize(
    ("tendency", "expected"),
    [
        (0.0, RiskLevel.LOW),       # steady
        (5.0, RiskLevel.LOW),       # rising
        (-1.5, RiskLevel.LOW),      # falling slowly
        (-1.6, RiskLevel.ELEVATED), # band edge
        (-3.5, RiskLevel.ELEVATED),
        (-3.6, RiskLevel.HIGH),     # band edge
        (-6.0, RiskLevel.HIGH),
        (-6.1, RiskLevel.SEVERE),
        (-12.0, RiskLevel.SEVERE),
    ],
)
def test_classify_tendency_bands(tendency: float, expected: RiskLevel) -> None:
    assert _classify_tendency(tendency) is expected


def test_classify_tendency_none_or_nan_is_unknown() -> None:
    # Total by design: unusable input maps to UNKNOWN, never a silently-wrong band.
    assert _classify_tendency(None) is RiskLevel.UNKNOWN
    assert _classify_tendency(float("nan")) is RiskLevel.UNKNOWN
    assert _classify_tendency(float("inf")) is RiskLevel.UNKNOWN


def test_classify_tendency_implausible_magnitude_is_unknown() -> None:
    # Beyond any real 3-hour tendency (either sign) → UNKNOWN (a data artifact), not a
    # confident SEVERE from a falling value nor LOW from an absurd rise.
    assert _classify_tendency(-500.0) is RiskLevel.UNKNOWN   # absurd fall, not SEVERE
    assert _classify_tendency(500.0) is RiskLevel.UNKNOWN    # absurd rise, not LOW
    # Just inside the ceiling still classifies normally.
    assert _classify_tendency(-49.0) is RiskLevel.SEVERE


def test_empty_window_is_unknown() -> None:
    assert PressureWindow().tendency_hpa_3h() is None
    assert assess_risk(PressureWindow()).level is RiskLevel.UNKNOWN


def test_too_short_a_span_is_unknown() -> None:
    window = PressureWindow()
    fill(window, 1015.0, 1010.0, timedelta(minutes=10))  # < 30 min span
    result = assess_risk(window)
    assert result.level is RiskLevel.UNKNOWN
    assert result.tendency_hpa_3h is None


def test_too_sparse_a_window_is_unknown() -> None:
    # Only a handful of readings over a 3-hour span → well under 80% coverage → UNKNOWN,
    # even though the span and endpoints look fine.
    window = PressureWindow()
    for i in range(4):
        window.add(REFERENCE_TIME + timedelta(hours=i), 1015.0 - i)
    assert window.tendency_hpa_3h() is None
    assert assess_risk(window).level is RiskLevel.UNKNOWN


def test_starved_endpoint_is_unknown_even_if_overall_coverage_passes() -> None:
    # A window can be dense enough overall (> 80% across the span) yet have almost no readings
    # in one 10-minute end — a lone reading there can't be denoised, so the tendency must be
    # UNKNOWN, not a shaky number pinned on that single point.
    window = PressureWindow()
    window.add(REFERENCE_TIME, 1016.0)  # lone anchor in the first 10-minute endpoint
    # Dense readings from 10 min onward to the 3-hour mark (fills the middle and the recent end).
    offset = timedelta(minutes=10)
    steps = int((WINDOW - offset) / DEFAULT_INTERVAL)
    for i in range(steps + 1):
        window.add(REFERENCE_TIME + offset + DEFAULT_INTERVAL * i, 1010.0)
    assert window.tendency_hpa_3h() is None
    assert assess_risk(window).level is RiskLevel.UNKNOWN


def test_falling_pressure_over_window_classifies_high() -> None:
    window = PressureWindow()
    fill(window, 1015.0, 1013.0, timedelta(minutes=90))  # -2 hPa over 1.5 h → -4.0/3h
    result = assess_risk(window)
    assert result.tendency_hpa_3h == pytest.approx(-4.0, abs=0.05)
    assert result.level is RiskLevel.HIGH
    assert "falling" in result.reasons[0]


def test_short_window_reports_its_span_and_extrapolation() -> None:
    window = PressureWindow()
    fill(window, 1016.0, 1014.0, timedelta(minutes=45))
    result = assess_risk(window)
    assert result.observed_span_minutes == pytest.approx(45.0, abs=0.5)
    assert "extrapolated" in result.reasons[0]


def test_old_readings_are_pruned_from_window() -> None:
    window = PressureWindow()
    fill(window, 1015.0, 1013.0, timedelta(hours=1))
    # Add readings ~4 h later; everything older than 3 h before the newest must be gone.
    later = REFERENCE_TIME + timedelta(hours=4)
    steps = int(timedelta(minutes=40) / DEFAULT_INTERVAL)
    for i in range(steps + 1):
        window.add(later + DEFAULT_INTERVAL * i, 1000.0)
    span = window.observed_span()
    assert span is not None
    assert span <= timedelta(hours=3)  # the 1015 ramp aged out
