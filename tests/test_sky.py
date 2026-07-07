"""Tests for the simulated classifier (image → condition) and the smoothing window (§7)."""

import pytest
from PIL import Image

from solar.domain.models import SkyCondition, SkyResult
from solar.domain.sky import SkySmoother, collapse
from solar.adapters.simulated import SimulatedClassifier

# A representative label order (clear + a few CCSN genera) for the collapse tests.
LABELS = ["clear", "Ac", "Cb", "Cu", "Ci"]


def solid(brightness: int) -> Image.Image:
    """A 16×16 grey image of the given 0–255 brightness."""
    return Image.new("RGB", (16, 16), (brightness, brightness, brightness))


def test_bright_image_is_clear() -> None:
    result = SimulatedClassifier().classify(solid(220))
    assert result.condition is SkyCondition.CLEAR
    assert result.confidence > 0.5


def test_dark_image_is_cloudy() -> None:
    result = SimulatedClassifier().classify(solid(40))
    assert result.condition is SkyCondition.CLOUDY
    assert result.confidence > 0.5


def test_smoother_takes_majority_vote() -> None:
    smoother = SkySmoother(window_size=5)
    for _ in range(3):
        smoother.add(SkyResult(SkyCondition.CLEAR, 0.8))
    smoothed = smoother.add(SkyResult(SkyCondition.CLOUDY, 0.9))  # 3 clear vs 1 cloudy
    assert smoothed.condition is SkyCondition.CLEAR


def test_smoother_window_drops_old_results() -> None:
    smoother = SkySmoother(window_size=3)
    smoother.add(SkyResult(SkyCondition.CLEAR, 0.8))
    smoother.add(SkyResult(SkyCondition.CLOUDY, 0.9))
    smoother.add(SkyResult(SkyCondition.CLOUDY, 0.9))
    smoothed = smoother.add(SkyResult(SkyCondition.CLOUDY, 0.9))  # oldest CLEAR falls out
    assert smoothed.condition is SkyCondition.CLOUDY


# --- collapse: 12-class probabilities → clear/cloudy decision + genus context ---------------


def test_collapse_clear_when_clear_dominant() -> None:
    probs = [0.8, 0.05, 0.05, 0.05, 0.05]  # clear index 0
    result = collapse(probs, LABELS)
    assert result.condition is SkyCondition.CLEAR
    assert result.confidence == pytest.approx(0.8)
    assert result.cloud_type is None


def test_collapse_cloudy_reports_top_genus() -> None:
    probs = [0.1, 0.2, 0.5, 0.1, 0.1]  # clear small; "Cb" (index 2) is the top cloud
    result = collapse(probs, LABELS)
    assert result.condition is SkyCondition.CLOUDY
    assert result.confidence == pytest.approx(0.9)  # 1 - P(clear)
    assert result.cloud_type == "Cb"


def test_collapse_boundary_half_is_clear() -> None:
    probs = [0.5, 0.2, 0.2, 0.05, 0.05]
    assert collapse(probs, LABELS).condition is SkyCondition.CLEAR


def test_smoother_reports_majority_genus() -> None:
    smoother = SkySmoother(window_size=5)
    smoother.add(SkyResult(SkyCondition.CLOUDY, 0.8, cloud_type="Cu"))
    smoother.add(SkyResult(SkyCondition.CLOUDY, 0.8, cloud_type="Cu"))
    smoothed = smoother.add(SkyResult(SkyCondition.CLOUDY, 0.8, cloud_type="Cb"))
    assert smoothed.condition is SkyCondition.CLOUDY
    assert smoothed.cloud_type == "Cu"  # most common genus among the cloudy frames
