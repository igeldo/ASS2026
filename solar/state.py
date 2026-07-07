"""The in-memory "latest state" the API serves (REQUIREMENTS §2, §11, §14).

The sampler writes here; the REST API only reads from here. Everything lives in RAM (§14) —
no database, no disk writes. Each source keeps its last-good value, the timestamp of that
value, and a failure counter, and reports a freshness state (ok / stale / unavailable, §11).

🔑 **Generic class** — ``SourceState[T]`` is parameterised by the value type it holds (an
   ``EnvReading``, a ``SkyResult``, ...), so the type checker tracks the real type. (See
   textbook: "Generics & TypeVar".)
☕ **From Java** — ``SourceState<T>``; ``TypeVar('T')`` is the ``<T>`` declaration.
"""

import threading
from datetime import datetime, timedelta
from typing import Generic, TypeVar

from solar.domain.models import (
    EnvReading,
    Freshness,
    Mode,
    RiskLevel,
    RiskResult,
    SkyResult,
    SunPosition,
)
from solar.domain.risk import PressureWindow, assess_risk

T = TypeVar("T")


class SourceState(Generic[T]):
    """The last-good value of one data source, its timestamp, and its failure count (§11)."""

    def __init__(self, freshness_threshold: timedelta) -> None:
        self._threshold = freshness_threshold
        self.value: T | None = None
        self.timestamp: datetime | None = None
        self.failure_count = 0

    def update(self, value: T, when: datetime) -> None:
        """Record a successful sample (this is what advances the freshness clock)."""
        self.value = value
        self.timestamp = when

    def record_failure(self) -> None:
        """Note a failed sample. The last-good value is left untouched, so it ages into stale
        on its own — a missed sample simply doesn't update the timestamp (§11)."""
        self.failure_count += 1

    def freshness(self, now: datetime) -> Freshness:
        if self.value is None or self.timestamp is None:
            return Freshness.UNAVAILABLE
        if now - self.timestamp <= self._threshold:
            return Freshness.OK
        return Freshness.STALE


class LatestState:
    """All sources' latest state plus the rolling pressure window for risk (§2, §9, §14)."""

    def __init__(self, mode: Mode, env_threshold: timedelta, sky_threshold: timedelta,
                 sample_interval: timedelta = timedelta(seconds=5)) -> None:
        self.mode = mode
        # Sun is pure maths and is refreshed every cycle, so it reuses the environment window.
        self.sun: SourceState[SunPosition] = SourceState(env_threshold)
        self.environment: SourceState[EnvReading] = SourceState(env_threshold)
        self.sky: SourceState[SkyResult] = SourceState(sky_threshold)
        self.pressure_window = PressureWindow(sample_interval)
        # The sampler runs in a background thread; guard mutations with a lock (§2).
        self.lock = threading.Lock()

    def risk(self, now: datetime) -> RiskResult:
        """The current risk (§9), forced to UNKNOWN when the sensor is stale/unavailable (§11).

        Staleness is this layer's concern (it owns freshness), so the blind-sensor case is
        decided here; the pressure physics (``assess_risk``) handle the too-little/too-sparse
        data cases. A blind sensor is not a safe sensor: even if the window still holds aged
        readings, we refuse a confident level once the environment source is no longer fresh.
        """
        if self.environment.freshness(now) is not Freshness.OK:
            return RiskResult(
                level=RiskLevel.UNKNOWN,
                tendency_hpa_3h=None,
                reasons=["environment sensor stale or unavailable — storm guard is blind"],
            )
        return assess_risk(self.pressure_window)
