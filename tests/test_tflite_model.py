"""End-to-end test of the real TFLite model through the runtime classifier (REQUIREMENTS §7).

On the Pi the model runs via ``tflite-runtime``; off-Pi these tests use ``ai-edge-litert`` (same
Interpreter API). They exercise the *actual* committed ``model.tflite`` along the full runtime
path — load → preprocess → infer → collapse to clear/cloudy + genus — which the demo/integration
tests (using the simulated classifier) do not cover.

If no LiteRT runtime is installed, the model tests skip; the fail-fast test needs no runtime.
"""

from pathlib import Path

import pytest

from solar.errors import ModelError
from solar.domain.models import SkyCondition

MODEL = Path("model.tflite")
CLEAR_IMAGE = Path("demo/scenarios/images/clear.jpg")

# These tests need a LiteRT runtime (tflite-runtime on the Pi, or ai-edge-litert off-Pi).
litert = pytest.importorskip("ai_edge_litert.interpreter")
pytestmark = pytest.mark.skipif(not MODEL.is_file(), reason="model.tflite not present")


def test_missing_model_fails_fast() -> None:
    # The file check happens before any runtime import, so this needs no interpreter.
    from solar.adapters.tflite import TFLiteClassifier

    with pytest.raises(ModelError, match="model file not found"):
        TFLiteClassifier(Path("does/not/exist.tflite"))


def test_real_model_classifies_an_image() -> None:
    from PIL import Image

    from solar.adapters.tflite import TFLiteClassifier

    classifier = TFLiteClassifier(MODEL)
    result = classifier.classify(Image.open(CLEAR_IMAGE))

    # The demo image is a real clear-sky photo, so the trained model should call it clear.
    assert result.condition is SkyCondition.CLEAR
    assert 0.5 <= result.confidence <= 1.0          # collapse always reports the winning side
    assert result.cloud_type is None                # genus context exists only for cloudy skies
