"""An injectable clock, so time is *data* the tests can control (REQUIREMENTS §16).

The risk logic depends on timestamps spanning hours (the 3-hour pressure window) and on
"how old is this reading?" freshness checks. If the code called ``datetime.now()`` directly
we could only test it in real time. Instead every component that needs the current time
takes a ``Clock`` and asks it. Production uses :class:`SystemClock`; tests use
:class:`ManualClock` to jump time forward instantly.

🔑 **Protocol** — Python's structural interface: any class with a matching ``now()`` method
   *is* a ``Clock``, no explicit ``implements`` needed. (See textbook: "Duck typing & Protocols".)
☕ **From Java** — like a ``Clock`` interface you inject for testability, but you don't have
   to declare "implements Clock" on the implementation.
"""

from datetime import datetime, timedelta, timezone
from typing import Protocol


class Clock(Protocol):
    """Anything that can tell the current time as a timezone-aware UTC datetime."""

    def now(self) -> datetime:
        ...


class SystemClock:
    """The real clock: the wall-clock time, in UTC. Used in production."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class ManualClock:
    """A clock the tests advance by hand, so time spans are built instantly (§16).

    >>> clock = ManualClock(datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc))
    >>> clock.advance(seconds=90)
    >>> clock.now()
    datetime.datetime(2026, 6, 30, 12, 1, 30, tzinfo=datetime.timezone.utc)
    """

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, *, seconds: float) -> None:
        """Move the clock forward by ``seconds`` (the only way time passes for this clock)."""
        self._now = self._now + timedelta(seconds=seconds)
