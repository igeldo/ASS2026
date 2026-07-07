"""Real Raspberry Pi hardware adapters (REQUIREMENTS §3, live mode).

These run only on the Pi and depend on libraries from the ``pi`` install extra. The heavy,
Pi-only imports happen *inside* ``__init__`` so this module imports cleanly off-Pi (where the
libraries are absent) — only constructing an adapter requires them. If a library is missing in
live mode the constructor fails fast with a clear message (§11).

⚠️ **Pitfall** — never import ``board``/``picamera2`` at module top level: that would make the
   whole package unimportable on a development laptop. Import at point of use instead.
"""

import logging

from PIL import Image

from solar.adapters.base import Camera, EnvironmentSensor
from solar.errors import CameraError, SensorError
from solar.domain.models import EnvReading

logger = logging.getLogger(__name__)


class RealBme680(EnvironmentSensor):
    """Reads a Bosch BME680 over I2C using Adafruit's CircuitPython driver (FR3)."""

    def __init__(self) -> None:
        try:
            import adafruit_bme680
            import board
            import busio
        except ImportError as exc:
            raise SensorError(
                "BME680 libraries not installed; install the 'pi' extra on the Raspberry Pi"
            ) from exc
        i2c = busio.I2C(board.SCL, board.SDA)
        self._device = adafruit_bme680.Adafruit_BME680_I2C(i2c)

    def read(self) -> EnvReading:
        try:
            return EnvReading(
                temperature_c=self._device.temperature,
                humidity_pct=self._device.relative_humidity,
                pressure_hpa=self._device.pressure,
                gas_resistance_ohms=self._device.gas,
            )
        except Exception as exc:  # the driver raises plain OSError/RuntimeError on bus errors
            raise SensorError(f"BME680 read failed: {exc}") from exc


class RealCsiCamera(Camera):
    """Captures a frame from a Pi camera *module* (CSI ribbon connector) via picamera2 (FR2)."""

    def __init__(self) -> None:
        try:
            from picamera2 import Picamera2
        except ImportError as exc:
            raise CameraError(
                "picamera2 not installed; install the 'pi' extra on the Raspberry Pi"
            ) from exc
        self._camera = Picamera2()
        self._camera.configure(self._camera.create_still_configuration())
        self._camera.start()

    def capture(self) -> Image.Image:
        try:
            array = self._camera.capture_array()
            return Image.fromarray(array)
        except Exception as exc:
            raise CameraError(f"camera capture failed: {exc}") from exc


class RealUsbCamera(Camera):
    """Captures a frame from a USB webcam (the project's Logitech C270) via OpenCV/V4L2 (FR2).

    picamera2 only drives CSI camera modules, so USB webcams get their own adapter — the same
    ``Camera`` port, a different device stack. Nothing outside this class knows the difference.
    """

    def __init__(self, device_index: int = 0) -> None:
        try:
            import cv2
        except ImportError as exc:
            raise CameraError(
                "OpenCV not installed; install the 'pi' extra (opencv-python-headless)"
            ) from exc
        self._cv2 = cv2
        self._capture = cv2.VideoCapture(device_index)
        if not self._capture.isOpened():
            raise CameraError(f"could not open USB camera /dev/video{device_index}")
        # Webcams buffer frames internally; with our ~60 s sampling interval a plain read()
        # would return a stale buffered frame. Keep the buffer as small as the driver allows.
        self._capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    def capture(self) -> Image.Image:
        ok, frame = self._capture.read()
        if not ok or frame is None:
            raise CameraError("USB camera returned no frame (unplugged or in use?)")
        # ⚠️ OpenCV returns pixels in BGR order — convert, or every image is colour-swapped
        # (and a blue sky turns orange for the classifier).
        return Image.fromarray(self._cv2.cvtColor(frame, self._cv2.COLOR_BGR2RGB))
