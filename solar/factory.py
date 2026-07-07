"""Wiring: build the sampler (and demo controller) for the configured mode (REQUIREMENTS §13).

This is the **composition root** — the one place that chooses *real* vs *simulated*
implementations. Everything downstream depends only on the interfaces, so the choice lives here
and nowhere else. Freshness thresholds are derived from the sample intervals (≈3×) and kept as
code constants (§11, §15).
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from solar.adapters.base import Camera, SkyClassifier
from solar.adapters.simulated import SimulatedCamera, SimulatedClassifier, SimulatedSensor
from solar.clock import Clock
from solar.config import CameraSource, Config
from solar.demo import SCENARIOS, DemoController
from solar.domain.models import Mode
from solar.domain.sky import SkySmoother
from solar.errors import ModelError
from solar.sampler import Sampler
from solar.state import LatestState

logger = logging.getLogger(__name__)

# Freshness threshold = this many sample intervals (§11). A value older than 3 intervals has
# missed ~3 samples, so it is treated as stale.
FRESHNESS_MULTIPLIER = 3


@dataclass
class AppComponents:
    """What the API needs at runtime: the sampler, and (demo only) the scenario controller."""

    sampler: Sampler
    demo: DemoController | None


def build_state(config: Config) -> LatestState:
    env = timedelta(seconds=config.sampling.bme680_seconds * FRESHNESS_MULTIPLIER)
    sky = timedelta(seconds=config.sampling.ml_seconds * FRESHNESS_MULTIPLIER)
    interval = timedelta(seconds=config.sampling.bme680_seconds)  # cadence for coverage checks
    return LatestState(config.mode, env, sky, interval)


def build_components(config: Config, clock: Clock) -> AppComponents:
    """Construct the sampler with real or simulated sources, per ``config.mode``."""
    state = build_state(config)
    smoother = SkySmoother()

    if config.mode is Mode.DEMO:
        assert config.demo is not None  # guaranteed by config validation (§15)
        sensor = SimulatedSensor()
        camera = SimulatedCamera()
        sampler = Sampler(config, clock, sensor, camera, _demo_classifier(config), state, smoother)
        demo = DemoController(config.demo.images_dir, clock, sampler, sensor, camera, smoother)
        # Seed a calm initial scenario so the very first responses are already meaningful.
        first = SCENARIOS["calm_clear"]
        demo.apply(first.pressure_pattern, first.sky)
        return AppComponents(sampler=sampler, demo=demo)

    # Live mode: real Pi hardware. These imports and constructors need the 'pi' extra and the
    # trained model, and fail fast with a clear message if anything is missing (§11).
    from solar.adapters.real import RealBme680, RealCsiCamera, RealUsbCamera
    from solar.adapters.tflite import TFLiteClassifier

    if config.camera.source is CameraSource.USB:
        camera_adapter: Camera = RealUsbCamera(config.camera.device)
    else:
        camera_adapter = RealCsiCamera()
    real_sampler = Sampler(
        config, clock, RealBme680(), camera_adapter,
        TFLiteClassifier(config.model.path), state, smoother,
    )
    return AppComponents(sampler=real_sampler, demo=None)


def _demo_classifier(config: Config) -> SkyClassifier:
    """The best classifier available in demo mode: the real trained model, else the heuristic.

    Demo mode should show the *real* ML on the laptop (§4) — TFLite runtimes have desktop
    wheels, so this normally works. Only if the model or runtime is missing do we fall back to
    the brightness heuristic; loudly, so nobody mistakes it for the trained model. Live mode
    never falls back — on the Pi a missing model is a startup failure (§11).
    """
    from solar.adapters.tflite import TFLiteClassifier

    try:
        classifier: SkyClassifier = TFLiteClassifier(config.model.path)
        logger.info("demo classifier: trained TFLite model (%s)", config.model.path.name)
    except ModelError as exc:
        classifier = SimulatedClassifier()
        logger.warning("demo classifier: brightness heuristic — real model unavailable (%s)", exc)
    return classifier
