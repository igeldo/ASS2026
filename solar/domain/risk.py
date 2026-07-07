"""Storm-risk assessment from the pressure tendency (REQUIREMENTS §9, FR4).

Risk comes **solely** from the pressure *tendency* — how fast pressure is changing — expressed
in hPa per 3 h, the standard WMO synoptic period. This is a pure *measurement*; the
recommendation policy (§10) decides what to *do* with it. The camera never lowers risk.

Method (kept close to meteorological practice): the WMO 3-hour tendency is the difference
between the pressure *now* and *3 hours ago*. We take each end as the **mean over a 10-minute
sub-window** (so a single noisy reading can't move it), use the rate between those two averaged
endpoints, and scale it to the 3-hour period. Four guards keep it honest (§9, §11):
  * too short a span (< 30 min) → ``None`` → UNKNOWN (warming up);
  * too *sparse* a window overall (< 80% of the readings we'd expect over the span, e.g. a
    sensor that dropped out for long stretches) → ``None`` → UNKNOWN, never a number from holes;
  * too *sparse an endpoint* (< 80% coverage within either 10-minute end) → ``None`` → UNKNOWN,
    so neither averaged end is a lone, un-denoised reading even if the overall gate passes;
  * a blind/stale sensor → UNKNOWN, decided by the caller in the state layer (staleness is not a
    pressure concern, so it lives in :meth:`LatestState.risk`, not here).

🔑 **deque** — a "double-ended queue": a list-like collection optimised for adding/removing at
   both ends, ideal for a rolling time window. (See textbook: "collections".)
⚠️ **Pitfall** — a blind sensor is *not* a safe sensor: too little/too-sparse history gives
   ``UNKNOWN``, never ``LOW`` (§9, §11).
"""

import logging
from collections import deque
from datetime import datetime, timedelta

from solar.domain.models import RiskLevel, RiskResult

logger = logging.getLogger(__name__)

# The synoptic period and the minimum history before a tendency is meaningful (§9).
WINDOW = timedelta(hours=3)
MIN_SPAN = timedelta(minutes=30)
# Each end of the tendency is averaged over this much data (denoises the endpoints); 2×this is
# below MIN_SPAN, so the two ends never overlap.
ENDPOINT = timedelta(minutes=10)
# Require at least this fraction of the readings we'd expect over the observed span — otherwise
# the window is too gappy to trust and we report UNKNOWN.
COVERAGE_FRACTION = 0.8
# Fallback sample cadence if a window is built without one (real state passes the configured one).
DEFAULT_INTERVAL = timedelta(seconds=5)

# Falling-tendency bands (hPa / 3 h), straight from the §9 table. The number is the *fall*
# (a positive magnitude of pressure drop); steady/rising pressure falls into LOW.
_ELEVATED_FALL = 1.6   # at/above this fall → at least ELEVATED
_HIGH_FALL = 3.6       # at/above this fall → at least HIGH
_SEVERE_FALL = 6.0     # above this fall → SEVERE (gale)
# No real 3-hour surface tendency approaches this (the "bomb cyclone" threshold is ~3 hPa/3h,
# the most violent systems stay well under ~25). A larger magnitude is a data artifact, not
# weather, so we report UNKNOWN rather than a confident band — either sign.
_MAX_PLAUSIBLE_TENDENCY = 50.0

# Synoptic wording per level, reported as a reason (§9).
_SYNOPTIC_TERM = {
    RiskLevel.LOW: "steady or falling slowly",
    RiskLevel.ELEVATED: "falling",
    RiskLevel.HIGH: "falling quickly",
    RiskLevel.SEVERE: "falling very rapidly (gale)",
}


class PressureWindow:
    """A rolling 3-hour history of pressure readings, yielding the tendency in hPa/3h."""

    def __init__(self, expected_interval: timedelta = DEFAULT_INTERVAL) -> None:
        # Each entry is (timestamp, pressure_hpa). Oldest at the left, newest at the right.
        self._samples: deque[tuple[datetime, float]] = deque()
        # The cadence readings are expected to arrive at — used only to judge coverage.
        self.expected_interval = expected_interval

    def add(self, when: datetime, pressure_hpa: float) -> None:
        """Record a reading and drop anything older than the 3-hour window.

        Values are already validated at the boundary (:class:`~solar.domain.models.EnvReading`),
        so everything stored here is a finite, plausible pressure.
        """
        self._samples.append((when, pressure_hpa))
        cutoff = when - WINDOW
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()

    def clear(self) -> None:
        """Discard all readings (used when the demo seeds a fresh scenario)."""
        self._samples.clear()

    def observed_span(self) -> timedelta | None:
        """Time between the oldest and newest stored reading, or ``None`` if fewer than two."""
        if len(self._samples) < 2:
            return None
        return self._samples[-1][0] - self._samples[0][0]

    def tendency_hpa_3h(self) -> float | None:
        """Signed pressure change scaled to hPa/3h (negative = falling), or ``None``.

        ``None`` (→ UNKNOWN) means the history is unusable: fewer than two readings, a span
        under :data:`MIN_SPAN`, overall coverage under :data:`COVERAGE_FRACTION` (too gappy), or
        either 10-minute endpoint too sparse to denoise (see :meth:`_endpoint`).
        """
        span = self.observed_span()
        if span is None or span < MIN_SPAN:
            return None
        # Coverage guard: enough readings actually present over the span to be trusted.
        expected = span / self.expected_interval
        if len(self._samples) < COVERAGE_FRACTION * expected:
            return None

        first_t = self._samples[0][0]
        last_t = self._samples[-1][0]
        old = self._endpoint(first_t, first_t + ENDPOINT)
        recent = self._endpoint(last_t - ENDPOINT, last_t)
        if old is None or recent is None:
            return None  # an end too sparse to average → UNKNOWN, not a shaky number
        old_p, old_t = old
        recent_p, recent_t = recent
        baseline_hours = (recent_t - old_t).total_seconds() / 3600.0
        if baseline_hours <= 0:  # defensive; MIN_SPAN keeps the two ends well apart
            return None
        # Rate between the two averaged endpoints, scaled to the 3-hour synoptic period.
        return (recent_p - old_p) / baseline_hours * 3.0

    def _endpoint(self, start: datetime, end: datetime) -> tuple[float, datetime] | None:
        """Mean pressure and mean timestamp of the samples in ``[start, end]``, or ``None``.

        Returns ``None`` when this 10-minute sub-window is itself too sparse — under
        :data:`COVERAGE_FRACTION` of the readings expected across it. The overall coverage gate
        in :meth:`tendency_hpa_3h` can pass while the gaps happen to fall on one end; this makes
        sure *each* averaged endpoint is well-populated, so neither end is a single reading.
        """
        points = [(t, p) for (t, p) in self._samples if start <= t <= end]
        expected = ENDPOINT / self.expected_interval
        if len(points) < COVERAGE_FRACTION * expected:
            return None
        mean_p = sum(p for _, p in points) / len(points)
        mean_offset = sum((t - start).total_seconds() for t, _ in points) / len(points)
        return mean_p, start + timedelta(seconds=mean_offset)


def _classify_tendency(tendency_hpa_3h: float | None) -> RiskLevel:
    """Map a tendency (hPa/3h, negative = falling) to a risk level (§9 band table).

    Total by design, and — deliberately — the catch-all is the *least-committal* answer, not the
    most extreme. Each band is an **explicit interval** within the physically-plausible range;
    anything that matches none of them (``None``, non-finite, or a magnitude beyond
    ±:data:`_MAX_PLAUSIBLE_TENDENCY` — a data artifact, either sign) falls through to ``UNKNOWN``.
    We never *default* to SEVERE. Pure and side-effect-free, so tests drive it with bare numbers.
    """
    from math import isfinite

    if tendency_hpa_3h is None or not isfinite(tendency_hpa_3h):
        return RiskLevel.UNKNOWN
    fall = -tendency_hpa_3h  # positive when pressure is dropping
    if -_MAX_PLAUSIBLE_TENDENCY <= fall < _ELEVATED_FALL:
        return RiskLevel.LOW
    if _ELEVATED_FALL <= fall < _HIGH_FALL:
        return RiskLevel.ELEVATED
    if _HIGH_FALL <= fall <= _SEVERE_FALL:
        return RiskLevel.HIGH
    if _SEVERE_FALL < fall <= _MAX_PLAUSIBLE_TENDENCY:
        return RiskLevel.SEVERE
    return RiskLevel.UNKNOWN  # |tendency| beyond real weather → can't tell, not a false gale


def assess_risk(window: PressureWindow) -> RiskResult:
    """Build the :class:`RiskResult` from the pressure window (§9).

    Handles the *data* UNKNOWN cases — too little history (warming up) or too sparse (gappy
    sensor). The *blind-sensor* UNKNOWN is the caller's concern: staleness lives in the state
    layer (:meth:`LatestState.risk`), not in the pressure physics.
    """
    span = window.observed_span()
    span_minutes = None if span is None else span.total_seconds() / 60.0
    tendency = window.tendency_hpa_3h()
    level = _classify_tendency(tendency)
    if level is RiskLevel.UNKNOWN or tendency is None:
        return RiskResult(RiskLevel.UNKNOWN, None, span_minutes,
                          ["insufficient or too-sparse pressure history (warming up or gappy)"])
    return RiskResult(level, tendency, span_minutes, [_describe(level, tendency, span_minutes)])


def _describe(level: RiskLevel, tendency: float, span_minutes: float | None) -> str:
    """A one-line reason, e.g. 'pressure falling 4.2 hPa/3h (falling quickly)', noting when the
    value is extrapolated from a short window."""
    term = _SYNOPTIC_TERM[level]
    if tendency < 0:
        text = f"pressure falling {abs(tendency):.1f} hPa/3h ({term})"
    elif tendency > 0:
        text = f"pressure rising {tendency:.1f} hPa/3h ({term})"
    else:
        text = f"pressure steady ({term})"
    if span_minutes is not None and span_minutes < WINDOW.total_seconds() / 60.0 - 1:
        text += f" (extrapolated from {span_minutes:.0f} min of data)"
    return text
