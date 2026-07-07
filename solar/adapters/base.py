"""The three ports — the system's entire hardware/ML surface in one file (REQUIREMENTS §13, M3).

Each external capability (sensor, camera, sky model) sits behind a tiny interface so the rest
of the system depends on the *interface*, not the concrete device. The Pi uses the real
implementations (``real.py``, ``tflite.py``); dev/demo/tests use simulated ones
(``simulated.py``). This is the inheritance-and-polymorphism topic (M3): the sampler calls
``sensor.read()`` without knowing or caring which subclass it holds.

🔑 **ABC (Abstract Base Class)** — a class that cannot be instantiated and declares methods
   subclasses *must* implement (via ``@abstractmethod``). (See textbook: "Abstract base classes".)
☕ **From Java** — exactly an ``interface`` (or ``abstract class``) with abstract methods.
"""

from abc import ABC, abstractmethod

from PIL import Image

from solar.domain.models import EnvReading, SkyResult


class EnvironmentSensor(ABC):
    """A source of BME680-style environment readings (FR3)."""

    @abstractmethod
    def read(self) -> EnvReading:
        """Return one reading, or raise :class:`~solar.errors.SensorError` on failure."""


class Camera(ABC):
    """A source of sky images for the classifier (FR2)."""

    @abstractmethod
    def capture(self) -> Image.Image:
        """Capture one frame, or raise :class:`~solar.errors.CameraError` on failure."""


class SkyClassifier(ABC):
    """Classifies a single sky image as clear or cloudy (FR2, §7)."""

    @abstractmethod
    def classify(self, image: Image.Image) -> SkyResult:
        """Return one frame's result, or raise :class:`~solar.errors.ModelError` on failure."""
