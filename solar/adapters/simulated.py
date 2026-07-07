"""Simulated implementations of all three ports, for dev/demo/tests (REQUIREMENTS §4, M3).

These stand in for the real hardware so the whole system — and the test suite — runs off-Pi.
The sensor and camera hold a "current" value that the demo layer updates (§8); the classifier
uses a transparent brightness rule instead of the trained model. They implement the same
interfaces as the real devices, so the rest of the system cannot tell the difference.
"""

import logging

from PIL import Image, ImageStat

from solar.adapters.base import Camera, EnvironmentSensor, SkyClassifier
from solar.errors import CameraError, ModelError, SensorError
from solar.domain.models import EnvReading, SkyCondition, SkyResult

logger = logging.getLogger(__name__)

# Mean 8-bit brightness (0–255) above which a frame is treated as a clear sky.
_BRIGHTNESS_THRESHOLD = 128.0


class SimulatedSensor(EnvironmentSensor):
    """Returns whatever reading it has most recently been given (FR3, demo)."""

    def __init__(self, initial: EnvReading | None = None) -> None:
        self._current = initial

    def set_current(self, reading: EnvReading) -> None:
        """Update the value future ``read()`` calls will return (used by the demo layer)."""
        self._current = reading

    def read(self) -> EnvReading:
        if self._current is None:
            raise SensorError("simulated sensor has no reading configured yet")
        return self._current


class SimulatedCamera(Camera):
    """Returns whatever image it has most recently been given (FR2, demo)."""

    def __init__(self, initial: Image.Image | None = None) -> None:
        self._current = initial

    def set_current(self, image: Image.Image) -> None:
        """Update the frame future ``capture()`` calls will return."""
        self._current = image

    def capture(self) -> Image.Image:
        if self._current is None:
            raise CameraError("simulated camera has no image configured yet")
        return self._current


class SimulatedClassifier(SkyClassifier):
    """Brightness-based stand-in for the trained model (clearly not real ML).

    A bright frame is called CLEAR, a dark one CLOUDY. It exists so unit tests are fast and
    demo mode still runs if no TFLite runtime is installed — the real model is MobileNetV2
    transfer-trained on CCSN (§7), used on the Pi and (when available) in demo mode too.
    """

    def classify(self, image: Image.Image) -> SkyResult:
        try:
            grayscale = image.convert("L")          # collapse to a single brightness channel
            mean_brightness = ImageStat.Stat(grayscale).mean[0]
        except Exception as exc:
            raise ModelError(f"could not analyse image: {exc}") from exc

        if mean_brightness >= _BRIGHTNESS_THRESHOLD:
            condition = SkyCondition.CLEAR
            span = 255.0 - _BRIGHTNESS_THRESHOLD
            distance = mean_brightness - _BRIGHTNESS_THRESHOLD
        else:
            condition = SkyCondition.CLOUDY
            span = _BRIGHTNESS_THRESHOLD
            distance = _BRIGHTNESS_THRESHOLD - mean_brightness

        # Confidence: 0.5 at the threshold, rising to 1.0 at the brightness extremes.
        confidence = 0.5 + 0.5 * (distance / span if span else 0.0)
        return SkyResult(condition=condition, confidence=confidence)
