"""Demo-mode scenarios (REQUIREMENTS §4, §8).

Demo mode runs the *whole* pipeline on a laptop with no hardware: simulated sensor + camera
behind the same interfaces as the real ones, and (when a TFLite runtime is installed) the real
trained model classifying real sky photos. The :class:`DemoController` implements the scenario
endpoint (``POST /api/demo/scenario``, §8): it seeds the 3-hour pressure window with back-dated
readings so risk reflects a pattern *immediately* (no real-time wait), and points the simulated
camera at a real clear or cloudy sky photo.

⚠️ **Pitfall** — scenario injection exists only in demo mode. In live mode we must never inject
   fake readings into a real advisory (§8), so the route is absent there.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from solar.adapters.simulated import SimulatedCamera, SimulatedSensor
from solar.clock import Clock
from solar.domain.models import EnvReading, SkyCondition
from solar.domain.risk import WINDOW
from solar.domain.sky import SkySmoother
from solar.sampler import Sampler

logger = logging.getLogger(__name__)

# Plausible non-pressure values for synthetic readings (only pressure drives risk, §9).
_DEFAULT_TEMPERATURE_C = 20.0
_DEFAULT_HUMIDITY_PCT = 55.0
_DEFAULT_GAS_OHMS = 50_000.0


def _interpolate(pattern: list[float], fraction: float) -> float:
    """Piecewise-linear value along ``pattern`` at ``fraction`` in [0, 1] (0 = first, 1 = last)."""
    if len(pattern) == 1:
        return pattern[0]
    x = fraction * (len(pattern) - 1)
    i = min(int(x), len(pattern) - 2)  # segment index, clamped so i+1 is valid at fraction == 1
    return pattern[i] + (pattern[i + 1] - pattern[i]) * (x - i)


@dataclass(frozen=True)
class Scenario:
    """A curated demo scenario: a pressure pattern (oldest→newest) and which sky to show (§8)."""

    name: str
    description: str
    pressure_pattern: list[float]
    sky: SkyCondition


# A few curated scenarios that walk the risk levels and recommendation modes (§4, §16).
_CURATED = [
    Scenario("calm_clear", "Steady pressure, clear sky → LOW risk, TRACK.",
             [1018.0, 1018.1, 1018.0, 1018.1], SkyCondition.CLEAR),
    Scenario("storm_incoming", "Pressure falling fast, cloudy → SEVERE risk, SAFE.",
             [1018.0, 1014.0, 1010.0, 1005.0], SkyCondition.CLOUDY),
    Scenario("clear_but_falling", "Clear sky but pressure falling hard → HIGH risk, CAUTION.",
             [1016.0, 1013.5, 1011.5, 1010.5], SkyCondition.CLEAR),
    Scenario("overcast_calm", "Steady pressure, cloudy → LOW risk, TRACK (low yield).",
             [1012.0, 1012.1, 1012.0, 1011.9], SkyCondition.CLOUDY),
    Scenario("elevated_falling", "Clear sky, pressure falling moderately → ELEVATED risk, TRACK.",
             [1015.0, 1014.2, 1013.5, 1013.0], SkyCondition.CLEAR),
]
SCENARIOS: dict[str, Scenario] = {scenario.name: scenario for scenario in _CURATED}


def sky_image(images_dir: Path, condition: SkyCondition) -> Image.Image:
    """The real sky photo the simulated camera should show for ``condition`` (§4).

    ``<images_dir>/<condition>.jpg`` is guaranteed to exist by config validation (§15).
    """
    return Image.open(images_dir / f"{condition.value}.jpg")


class DemoController:
    """Applies scenarios to the simulated sources and re-runs the pipeline (§8)."""

    def __init__(
        self,
        images_dir: Path,
        clock: Clock,
        sampler: Sampler,
        sensor: SimulatedSensor,
        camera: SimulatedCamera,
        smoother: SkySmoother,
    ) -> None:
        self._images_dir = images_dir
        self._clock = clock
        self._sampler = sampler
        self._sensor = sensor
        self._camera = camera
        self._smoother = smoother

    def apply(self, pressure_pattern: list[float], sky: SkyCondition) -> None:
        """Seed the pressure window from the pattern, point the camera at ``sky``, recompute.

        Everything happens under the sampler's ``source_lock`` so a concurrently running
        background sample can neither crash on the smoother being cleared under it, nor append
        a pre-scenario reading into the freshly seeded window.
        """
        with self._sampler.source_lock:
            self._seed_pressure_window(pressure_pattern)
            self._sensor.set_current(self._reading(pressure_pattern[-1]))
            self._camera.set_current(sky_image(self._images_dir, sky))
            # Refresh the environment source so it is fresh (and risk is no longer blind, §11).
            self._sampler.sample_environment()
            # Empty the smoothing window, then classify the new sky once — the majority of a
            # single frame is itself, so the smoothed result reflects the scenario at once.
            self._smoother.clear()
            self._sampler.sample_sky()
            self._sampler.sample_sun()
        logger.info("applied scenario: %d pressure points, sky=%s", len(pressure_pattern), sky.value)

    def _seed_pressure_window(self, pattern: list[float]) -> None:
        """Replace the window with a realistic dense 3-hour history following ``pattern``.

        The pattern gives the pressure at evenly-spaced points from 3 h ago to now; we fill the
        window with one reading per sample interval, interpolated along it — i.e. a plausible
        real recording, not a few sparse points. That way the demo passes the same coverage
        check as live mode (§9) and the tendency is computed exactly as it is on the Pi.
        """
        now = self._clock.now()
        window = self._sampler.state.pressure_window
        step = window.expected_interval
        steps = max(int(WINDOW / step), 1)
        with self._sampler.state.lock:
            window.clear()
            for i in range(steps + 1):
                fraction = i / steps  # 0.0 = oldest (3 h ago), 1.0 = newest (now)
                window.add(now - WINDOW * (1 - fraction), _interpolate(pattern, fraction))

    def _reading(self, pressure_hpa: float) -> EnvReading:
        return EnvReading(
            temperature_c=_DEFAULT_TEMPERATURE_C,
            humidity_pct=_DEFAULT_HUMIDITY_PCT,
            pressure_hpa=pressure_hpa,
            gas_resistance_ohms=_DEFAULT_GAS_OHMS,
        )
