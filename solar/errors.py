"""Custom exception hierarchy for data acquisition (REQUIREMENTS §11, curriculum M6).

The sampler reads three sources (environment sensor, camera, model). Each can fail on its
own, and the sampler must be able to catch *that source's* failure specifically without a
bare ``except`` swallowing unrelated bugs. A small hierarchy gives us exactly that: catch
``AcquisitionError`` to handle "any source failed", or a subclass for a specific source.

🔑 **Exception hierarchy** — a family of exception classes related by inheritance, so a
   single ``except BaseClass`` catches the whole family while specific subclasses stay
   available for finer handling. (See textbook: "Errors and exceptions".)
☕ **From Java** — same idea as ``class CameraError extends AcquisitionError``; Python just
   spells inheritance with parentheses and uses ``raise`` / ``except`` instead of
   ``throw`` / ``catch``.
"""


class AcquisitionError(Exception):
    """Base class for any failure while acquiring data from a source."""


class SensorError(AcquisitionError):
    """The environment sensor (BME680) could not be read."""


class CameraError(AcquisitionError):
    """The camera could not capture an image."""


class ModelError(AcquisitionError):
    """The sky-classification model could not produce a result."""


class ConfigError(Exception):
    """Configuration is invalid; the service must not start (fail-fast, §11/§15).

    Deliberately *not* an ``AcquisitionError``: a bad config is a startup problem, not a
    runtime read that we degrade gracefully.
    """
