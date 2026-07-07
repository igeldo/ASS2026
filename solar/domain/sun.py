"""Sun position from location + time (REQUIREMENTS FR1, §13).

This is pure maths and effectively never fails, so it is always available (§11). We wrap the
small ``astral`` library rather than hand-rolling solar trigonometry. ``astral`` already uses
our conventions: azimuth in compass degrees (0=N, 90=E, 180=S, 270=W) and elevation in degrees
above the horizon.

🔑 **Observer** — astral's value object for a place on Earth (latitude, longitude). We build one
   per configured location and reuse it for every timestamp.
"""

import logging
from datetime import datetime

from astral import Observer
from astral.sun import azimuth, elevation

from solar.domain.models import SunPosition

logger = logging.getLogger(__name__)


class SunCalculator:
    """Computes the sun's position for a fixed location, at any timestamp."""

    def __init__(self, latitude: float, longitude: float) -> None:
        self._observer = Observer(latitude=latitude, longitude=longitude)

    def position(self, when: datetime) -> SunPosition:
        """Return the sun's azimuth, elevation and a daytime flag at ``when`` (UTC-aware).

        Daytime is simply "the sun is above the horizon" (elevation > 0). That is the
        condition that matters for the recommendation: below the horizon there is no energy
        to gain, so the mode is REST (§10).
        """
        elev = elevation(self._observer, when)
        return SunPosition(
            azimuth=azimuth(self._observer, when),
            elevation=elev,
            is_daytime=elev > 0.0,
        )
