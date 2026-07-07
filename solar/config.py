"""Configuration loading and validation (REQUIREMENTS §15, fail-fast per §11).

A TOML file is parsed once at startup with the stdlib :mod:`tomllib` (Python 3.11+, no extra
dependency) into frozen Pydantic models — the *same* validation mechanism the API layer already
uses for JSON (``api/schemas.py``): the type annotations plus ``Field`` constraints *are* the
schema. If anything is wrong the loader raises :class:`~solar.errors.ConfigError` and the
service never starts on bad config. Risk bands (§9) and freshness thresholds (§11) are
deliberately *not* configurable — they are grounded code constants and would only add bloat.

🔑 **Field constraint** — ``Field(ge=-90, le=90)`` declares the valid range next to the type;
   Pydantic enforces it and reports which key failed. (See textbook: "Reading configuration".)
🔑 **model_validator** — a check that runs after all fields, for rules that span several fields
   (here: ``min_tilt <= max_tilt``). (See textbook: "Reading configuration".)
☕ **From Java** — like Bean Validation annotations (``@Min``/``@Max``) on an immutable config
   object, instead of hand-written ``if`` checks in a builder.
"""

import os
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from solar.domain.models import Mode, SkyCondition, YieldPriority
from solar.errors import ConfigError

DEFAULT_CONFIG_PATH = Path("config.toml")
_ENV_VAR = "SOLAR_CONFIG"


class _Section(BaseModel):
    """Shared behaviour for every section: immutable, and unknown keys are typos → error."""

    model_config = ConfigDict(frozen=True, extra="forbid")


# All numeric fields are strict: without it Pydantic would coerce a TOML boolean into a number
# (`latitude = true` → 1.0) and the service would start with silently wrong geometry. Strict
# floats still accept TOML integers (`min_tilt = 0` is fine) — only booleans are rejected.


class LocationConfig(_Section):
    latitude: float = Field(ge=-90, le=90, strict=True)
    longitude: float = Field(ge=-180, le=180, strict=True)


class SamplingConfig(_Section):
    bme680_seconds: float = Field(gt=0, strict=True)
    ml_seconds: float = Field(gt=0, strict=True)


class PanelConfig(_Section):
    fixed_azimuth: float = Field(ge=0, le=360, strict=True)  # compass: 0=N, 90=E, 180=S, 270=W
    min_tilt: float = Field(ge=0, le=90, strict=True)
    max_tilt: float = Field(ge=0, le=90, strict=True)

    @model_validator(mode="after")
    def _tilt_range_ordered(self) -> "PanelConfig":
        if self.min_tilt > self.max_tilt:
            raise ValueError(f"min_tilt ({self.min_tilt}) must not exceed max_tilt ({self.max_tilt})")
        return self


class RecommendationConfig(_Section):
    default_yield_priority: YieldPriority


class ApiConfig(_Section):
    host: str
    port: int = Field(ge=1, le=65535, strict=True)


class ModelConfig(_Section):
    path: Path = Path("model.tflite")  # the trained .tflite; resolved against the config file


class CameraSource(StrEnum):
    """Which physical camera live mode uses (§3)."""

    USB = "usb"  # a USB webcam (the project's Logitech C270), via OpenCV/V4L2
    CSI = "csi"  # a Raspberry Pi camera module on the ribbon connector, via picamera2


class CameraConfig(_Section):
    # The service opens a camera ONLY if this is true. With OpenCV installed that works on any
    # machine, not just a Pi — so it must be a deliberate operator choice, never a side effect
    # of switching the mode.
    enabled: bool = False
    source: CameraSource = CameraSource.USB  # the project hardware is a USB webcam
    device: int = Field(default=0, ge=0, strict=True)  # USB device index (/dev/video<N>)


class DemoConfig(_Section):
    images_dir: Path  # must hold one real sky photo per condition: clear.jpg, cloudy.jpg (§4)


class Config(_Section):
    """The whole validated configuration; the fields mirror the TOML sections (§15)."""

    mode: Mode
    location: LocationConfig
    sampling: SamplingConfig
    panel: PanelConfig
    recommendation: RecommendationConfig
    api: ApiConfig
    model: ModelConfig = ModelConfig()
    camera: CameraConfig = CameraConfig()  # only consulted in live mode
    demo: DemoConfig | None = None  # present (and required) only in demo mode

    @model_validator(mode="after")
    def _demo_section_matches_mode(self) -> "Config":
        if self.mode is Mode.DEMO and self.demo is None:
            raise ValueError("mode = 'demo' requires a [demo] section")
        return self

    @model_validator(mode="after")
    def _live_mode_requires_camera_consent(self) -> "Config":
        if self.mode is Mode.LIVE and not self.camera.enabled:
            raise ValueError(
                "mode = 'live' requires [camera] enabled = true — opening a camera must be an "
                "explicit choice, not a side effect of the mode")
        return self


def load_config(path: Path | None = None) -> Config:
    """Load, parse and validate the config file; raise :class:`ConfigError` on any problem.

    Path resolution: explicit ``path`` argument, else the ``SOLAR_CONFIG`` env var, else
    ``config.toml`` (§15). Relative paths *inside* the file (model, demo images) are resolved
    against the config file's own directory, so the service runs the same from any cwd.
    """
    resolved = path or Path(os.environ.get(_ENV_VAR, DEFAULT_CONFIG_PATH))
    if not resolved.is_file():
        raise ConfigError(f"Config file not found: {resolved}")

    try:
        with resolved.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Config file {resolved} is not valid TOML: {exc}") from exc

    try:
        config = Config.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Invalid config {resolved}: {_describe(exc)}") from exc

    return _check_paths(config, base_dir=resolved.resolve().parent)


def _describe(exc: ValidationError) -> str:
    """Flatten Pydantic's error list into one readable line per problem."""
    problems = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "(top level)"
        problems.append(f"{location}: {error['msg']}")
    return "; ".join(problems)


def _check_paths(config: Config, base_dir: Path) -> Config:
    """Anchor relative paths at the config file and fail fast on missing demo images (§11).

    The model file itself is *not* checked here: it is only needed when a TFLite classifier is
    actually constructed, which fails fast with its own message (see ``adapters/tflite.py``).
    """
    updates: dict[str, Any] = {"model": ModelConfig(path=_anchor(base_dir, config.model.path))}
    if config.demo is not None:
        images_dir = _anchor(base_dir, config.demo.images_dir)
        # demo.sky_image() loads "<condition>.jpg" — make sure every condition has its photo.
        # Only checked in demo mode: a leftover [demo] section must not stop a live Pi start.
        if config.mode is Mode.DEMO:
            for condition in SkyCondition:
                if not (images_dir / f"{condition.value}.jpg").is_file():
                    raise ConfigError(
                        f"demo images_dir is missing {condition.value}.jpg: {images_dir}")
        updates["demo"] = DemoConfig(images_dir=images_dir)
    # The sections are frozen, so changed paths mean building a modified copy, not mutating.
    return config.model_copy(update=updates)


def _anchor(base_dir: Path, candidate: Path) -> Path:
    return candidate if candidate.is_absolute() else base_dir / candidate
