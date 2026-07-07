"""The real TFLite sky classifier for the Raspberry Pi (REQUIREMENTS §7, NFR1).

This runs the MobileNetV2 model (transfer-trained on CCSN, exported to TFLite) on the Pi via
``tflite-runtime`` — not full TensorFlow (NFR1). Like ``adapters/real.py``, the heavy Pi-only
imports happen inside ``__init__`` so this module imports cleanly off-Pi.

Status: the implementation is complete and ready, but the trained ``model.tflite`` itself is
produced in a **separate build-phase step** (§7, §13) and is not part of this code build. In
live mode a missing model file fails fast at startup (§11); dev/demo use ``SimulatedClassifier``.

🔑 **Interpreter** — TFLite's lightweight runtime that loads a ``.tflite`` file and runs
   inference; we feed it the input tensor and read the output probabilities.
"""

import logging
from pathlib import Path

from PIL import Image

from solar.adapters.base import SkyClassifier
from solar.domain.models import SkyResult
from solar.domain.sky import CLEAR_LABEL, collapse
from solar.errors import ModelError

logger = logging.getLogger(__name__)

# MobileNetV2's expected input size. The model outputs 12 classes (clear + 11 CCSN genera);
# the class order is read from a labels.txt sitting next to the model file.
_INPUT_SIZE = (224, 224)


class TFLiteClassifier(SkyClassifier):
    """Runs the trained ``.tflite`` model on a single frame and collapses it to clear/cloudy
    plus a genus for context (FR2, §7, A1+context)."""

    def __init__(self, model_path: Path) -> None:
        if not model_path.is_file():
            raise ModelError(f"model file not found: {model_path}")
        labels_path = model_path.with_name("labels.txt")
        if not labels_path.is_file():
            raise ModelError(f"labels file not found next to the model: {labels_path}")
        self._labels = labels_path.read_text().split()
        # Use the Pi's tflite-runtime if present, else the modern LiteRT runtime (ai-edge-litert),
        # which also has desktop wheels — handy for validating the model off-Pi. Both expose the
        # same Interpreter API.
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:
            try:
                from ai_edge_litert.interpreter import Interpreter
            except ImportError as exc:
                raise ModelError(
                    "no TFLite runtime found; install the 'pi' extra (tflite-runtime) on the "
                    "Raspberry Pi, or ai-edge-litert for off-Pi use"
                ) from exc
        try:
            self._interpreter = Interpreter(model_path=str(model_path))
            self._interpreter.allocate_tensors()
            self._input = self._interpreter.get_input_details()[0]
            self._output = self._interpreter.get_output_details()[0]
        except Exception as exc:  # a truncated/corrupt file raises the runtime's own errors
            raise ModelError(f"could not load model {model_path}: {exc}") from exc

        # Fail fast on a labels/model mismatch (e.g. labels.txt from a different training run):
        # classify() indexes probabilities by label position and looks up the clear class.
        expected = int(self._output["shape"][-1])
        if len(self._labels) != expected:
            raise ModelError(
                f"labels file lists {len(self._labels)} classes but the model outputs "
                f"{expected}: {labels_path}")
        if CLEAR_LABEL not in self._labels:
            raise ModelError(f"labels file has no '{CLEAR_LABEL}' class: {labels_path}")

    def classify(self, image: Image.Image) -> SkyResult:
        try:
            import numpy as np

            # Preprocess: centre-square crop, resize to the model's input, scale to [-1, 1].
            # The training images are square (CCSN is 256×256; the clear set is square crops),
            # so squashing a rectangular camera frame straight to 224×224 would distort the
            # cloud texture the model learned from. The largest centre square avoids that and
            # matches the sun-aimed camera's central region.
            frame = image.convert("RGB")
            width, height = frame.size
            side = min(width, height)
            frame = frame.crop(((width - side) // 2, (height - side) // 2,
                                (width + side) // 2, (height + side) // 2))
            frame = frame.resize(_INPUT_SIZE)
            tensor = (np.asarray(frame, dtype=np.float32) / 127.5) - 1.0
            tensor = np.expand_dims(tensor, axis=0)  # add the batch dimension

            self._interpreter.set_tensor(self._input["index"], tensor)
            self._interpreter.invoke()
            probabilities = self._interpreter.get_tensor(self._output["index"])[0]
            return collapse([float(p) for p in probabilities], self._labels)
        except Exception as exc:
            raise ModelError(f"inference failed: {exc}") from exc
