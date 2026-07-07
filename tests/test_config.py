"""Tests for the config loader: a valid load, plus one case per validation failure (§16)."""

from pathlib import Path

import pytest

from solar.config import load_config
from solar.errors import ConfigError
from solar.domain.models import Mode, YieldPriority

# A minimal, valid live-mode config. Tests start from this and break one thing at a time.
VALID_LIVE = """
mode = "live"
[location]
latitude = 50.94
longitude = 6.96
[sampling]
bme680_seconds = 5.0
ml_seconds = 60.0
[panel]
fixed_azimuth = 180.0
min_tilt = 0.0
max_tilt = 90.0
[recommendation]
default_yield_priority = "safety"
[api]
host = "127.0.0.1"
port = 8000
[camera]
enabled = true
"""


def write(tmp_path: Path, text: str, name: str = "config.toml") -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def write_demo_images(tmp_path: Path) -> None:
    """Create an images dir with the clear.jpg/cloudy.jpg files demo mode requires."""
    from PIL import Image

    (tmp_path / "images").mkdir()
    for name in ("clear.jpg", "cloudy.jpg"):
        Image.new("RGB", (8, 8)).save(tmp_path / "images" / name)


def test_valid_live_config_loads(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, VALID_LIVE))
    assert config.mode is Mode.LIVE
    assert config.location.latitude == 50.94
    assert config.sampling.ml_seconds == 60.0
    assert config.panel.fixed_azimuth == 180.0
    assert config.recommendation.default_yield_priority is YieldPriority.SAFETY
    assert config.api.port == 8000
    assert config.demo is None  # no [demo] needed in live mode


def test_model_path_defaults_when_absent(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, VALID_LIVE))
    assert config.model.path == (tmp_path / "model.tflite")  # resolved next to the config file


def test_model_path_from_config(tmp_path: Path) -> None:
    text = VALID_LIVE + '[model]\npath = "models/sky.tflite"\n'
    config = load_config(write(tmp_path, text))
    assert config.model.path == (tmp_path / "models/sky.tflite")


def test_valid_demo_config_loads(tmp_path: Path) -> None:
    write_demo_images(tmp_path)
    text = VALID_LIVE.replace('mode = "live"', 'mode = "demo"') + '[demo]\nimages_dir = "images"\n'
    config = load_config(write(tmp_path, text))
    assert config.mode is Mode.DEMO
    assert config.demo is not None
    assert config.demo.images_dir == tmp_path / "images"


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


def test_invalid_toml_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(write(tmp_path, "this is = = not toml"))


@pytest.mark.parametrize(
    ("find", "replace", "match"),
    [
        ("latitude = 50.94", "latitude = 200.0", "location.latitude"),
        ("longitude = 6.96", "longitude = -999.0", "location.longitude"),
        ("ml_seconds = 60.0", "ml_seconds = 0.0", "sampling.ml_seconds"),
        ("fixed_azimuth = 180.0", "fixed_azimuth = 400.0", "panel.fixed_azimuth"),
        ('mode = "live"', 'mode = "satellite"', "mode"),
        ('default_yield_priority = "safety"', 'default_yield_priority = "yolo"',
         "recommendation.default_yield_priority"),
        ("port = 8000", "port = true", "api.port"),
        ("host = \"127.0.0.1\"", "host = \"127.0.0.1\"\ntypo_key = 1", "typo_key"),
    ],
)
def test_validation_failures(tmp_path: Path, find: str, replace: str, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        load_config(write(tmp_path, VALID_LIVE.replace(find, replace)))


def test_min_tilt_above_max_tilt_raises(tmp_path: Path) -> None:
    text = VALID_LIVE.replace("max_tilt = 90.0", "max_tilt = 10.0")  # min 0 ok, set max below min
    text = text.replace("min_tilt = 0.0", "min_tilt = 40.0")
    with pytest.raises(ConfigError, match="min_tilt"):
        load_config(write(tmp_path, text))


def test_demo_mode_without_demo_section_raises(tmp_path: Path) -> None:
    text = VALID_LIVE.replace('mode = "live"', 'mode = "demo"')
    with pytest.raises(ConfigError, match=r"\[demo\]"):
        load_config(write(tmp_path, text))


def test_live_mode_requires_explicit_camera_consent(tmp_path: Path) -> None:
    # Without [camera] enabled = true, live mode must refuse to start — opening a camera is a
    # deliberate operator choice, never a side effect of switching the mode.
    text = VALID_LIVE.replace("[camera]\nenabled = true\n", "")
    with pytest.raises(ConfigError, match="enabled = true"):
        load_config(write(tmp_path, text))


def test_demo_mode_needs_no_camera_consent(tmp_path: Path) -> None:
    write_demo_images(tmp_path)
    text = VALID_LIVE.replace('mode = "live"', 'mode = "demo"')
    text = text.replace("[camera]\nenabled = true\n", "") + '[demo]\nimages_dir = "images"\n'
    assert load_config(write(tmp_path, text)).camera.enabled is False  # loads fine regardless


def test_demo_images_must_exist(tmp_path: Path) -> None:
    (tmp_path / "images").mkdir()  # exists, but holds no clear.jpg / cloudy.jpg
    text = VALID_LIVE.replace('mode = "live"', 'mode = "demo"') + '[demo]\nimages_dir = "images"\n'
    with pytest.raises(ConfigError, match="missing clear.jpg"):
        load_config(write(tmp_path, text))
