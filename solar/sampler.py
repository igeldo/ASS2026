"""The background sampler (REQUIREMENTS §2, FR7, §11).

This is the *expensive, periodic* half of the system. On timers it reads each source into the
shared :class:`~solar.state.LatestState`; the REST API never samples on request, it just reads
that cached state. The cost-dominant camera + ML step is deliberately throttled (≈1/min) while
the cheap BME680 is read often (≈every 5 s) (§2).

Resilience (§11): each source is sampled in its own ``try/except`` for *that source's* error
type — never a bare ``except``. A failure is logged, increments a per-source counter, and
leaves the last-good value untouched, so one failing source never crashes the loop or blocks
the others.

Concurrency: sampling can be triggered from two threads — the background loop, and a web
request (``POST /api/refresh``, or a demo scenario). The camera driver and the TFLite
interpreter are **not** thread-safe, so each ``sample_*`` runs *end-to-end* (device read →
smoothing → state write) under one public ``source_lock``; whichever thread samples, it is the
only one sampling at that moment, and a half-finished sample can never interleave with a demo
scenario being applied (the demo controller holds the same lock while it swaps the inputs).

🔑 **Thread + Event** — the sampling loop runs on a background thread; a ``threading.Event`` is
   the off-switch the loop checks so it can stop cleanly at shutdown. (See textbook: "Threads".)
🔑 **RLock** — a *re-entrant* lock: the thread already holding it may acquire it again. Needed
   because the demo controller holds ``source_lock`` while calling ``sample_*``, which acquire
   it too. (See textbook: "Threads".)
"""

import logging
import threading
from datetime import timedelta

from solar.adapters.base import Camera, EnvironmentSensor, SkyClassifier
from solar.clock import Clock
from solar.config import Config
from solar.domain.sky import SkySmoother
from solar.domain.sun import SunCalculator
from solar.errors import CameraError, ModelError, SensorError
from solar.state import LatestState

logger = logging.getLogger(__name__)


class Sampler:
    """Owns the data sources and periodically refreshes :class:`LatestState`."""

    def __init__(
        self,
        config: Config,
        clock: Clock,
        sensor: EnvironmentSensor,
        camera: Camera,
        classifier: SkyClassifier,
        state: LatestState,
        smoother: SkySmoother | None = None,
    ) -> None:
        self._config = config
        self._clock = clock
        self._sensor = sensor
        self._camera = camera
        self._classifier = classifier
        self._smoother = smoother or SkySmoother()
        self._sun = SunCalculator(config.location.latitude, config.location.longitude)
        self.state = state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Serialises whole sampling operations: picamera2 and the TFLite interpreter are not
        # thread-safe, and both the background loop and a web request may sample (§2). Public
        # (like state.lock) so the demo controller can apply a scenario atomically. Re-entrant,
        # because that controller calls sample_* while already holding it.
        self.source_lock = threading.RLock()

    # --- individual samples: each catches its own source's error and never re-raises -------

    def sample_sun(self) -> None:
        """Recompute the sun position (pure maths — effectively never fails, §11)."""
        now = self._clock.now()
        position = self._sun.position(now)
        with self.state.lock:
            self.state.sun.update(position, now)

    def sample_environment(self) -> None:
        """Read the BME680 and feed the pressure window (FR3, FR4)."""
        with self.source_lock:
            now = self._clock.now()
            try:
                reading = self._sensor.read()
            except SensorError as exc:
                logger.warning("environment sample failed: %s", exc)
                with self.state.lock:
                    self.state.environment.record_failure()
                return
            with self.state.lock:
                self.state.environment.update(reading, now)
                self.state.pressure_window.add(now, reading.pressure_hpa)

    def sample_sky(self) -> None:
        """Capture a frame, classify it, and store the smoothed result (FR2, §7)."""
        with self.source_lock:
            now = self._clock.now()
            try:
                image = self._camera.capture()
                result = self._classifier.classify(image)
                smoothed = self._smoother.add(result)  # the smoother is shared — keep it locked
            except (CameraError, ModelError) as exc:
                logger.warning("sky sample failed: %s", exc)
                with self.state.lock:
                    self.state.sky.record_failure()
                return
            with self.state.lock:
                self.state.sky.update(smoothed, now)

    def cycle(self) -> None:
        """Sample every source once. Used to prime startup and by ``POST /api/refresh`` (§8)."""
        self.sample_sun()
        self.sample_environment()
        self.sample_sky()

    # --- background loop -------------------------------------------------------------------

    def start(self) -> None:
        """Prime the state with one cycle, then run the sampling loop on a background thread."""
        self.cycle()
        self._thread = threading.Thread(target=self._run, name="sampler", daemon=True)
        self._thread.start()
        logger.info("sampler started (mode=%s)", self._config.mode.value)

    def stop(self) -> None:
        """Signal the loop to finish and wait briefly for the thread to exit."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def _run(self) -> None:
        bme = self._config.sampling.bme680_seconds
        ml = self._config.sampling.ml_seconds
        next_env = self._clock.now()
        next_sky = self._clock.now()
        tick = min(bme, 1.0)  # how often the loop wakes to check what is due
        while not self._stop.is_set():
            now = self._clock.now()
            if now >= next_env:
                self.sample_environment()
                self.sample_sun()
                next_env = now + timedelta(seconds=bme)
            if now >= next_sky:
                self.sample_sky()
                next_sky = now + timedelta(seconds=ml)
            self._stop.wait(timeout=tick)
