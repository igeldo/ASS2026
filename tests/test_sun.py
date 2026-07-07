"""Tests for the sun wrapper: the day/night flag plus one known-good midday value.

We trust ``astral`` for precise astronomy, so we only check that our wrapper reports sane,
correctly-oriented values — not exact arc-seconds.
"""

from datetime import datetime, timezone

from solar.domain.sun import SunCalculator

# Cologne, Germany.
COLOGNE = SunCalculator(latitude=50.94, longitude=6.96)


def test_daytime_at_summer_midday() -> None:
    # ~Solar noon at 6.96°E is ≈ 11:30 UTC; near the summer solstice the sun is high and south.
    pos = COLOGNE.position(datetime(2026, 6, 30, 11, 30, tzinfo=timezone.utc))
    assert pos.is_daytime is True
    assert pos.elevation > 55.0           # high summer sun for this latitude
    assert 160.0 < pos.azimuth < 200.0    # roughly due south


def test_nighttime_flag() -> None:
    pos = COLOGNE.position(datetime(2026, 6, 30, 0, 0, tzinfo=timezone.utc))
    assert pos.is_daytime is False
    assert pos.elevation < 0.0
