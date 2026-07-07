"""Shared pytest fixtures.

The most important one is an injectable clock (REQUIREMENTS §16): tests that involve time
spans (the 3-hour pressure window, freshness ageing) use :class:`ManualClock` so they can
jump time forward instantly instead of sleeping.
"""

from datetime import datetime, timezone

import pytest

from solar.clock import ManualClock

# A fixed, timezone-aware reference instant used across time-based tests.
REFERENCE_TIME = datetime(2026, 6, 30, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def clock() -> ManualClock:
    """A clock starting at REFERENCE_TIME that tests advance by hand."""
    return ManualClock(REFERENCE_TIME)
