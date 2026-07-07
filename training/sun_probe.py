"""Sun-robustness probe for the exported model.tflite (the regression test for §7's sun bias).

Two measurements the plain held-out split cannot see:

  A. **Clear + sun flip rate** — composite a synthetic sun onto held-out *clear* images and
     count how many predictions flip to cloudy. Before augmentation this was 92%; the goal is
     near zero. To avoid testing the model on exactly its own training augmentation, the probe
     samples sun parameters from a deliberately *wider* range (larger discs, stronger glare)
     and a different seed.

  B. **Sunny-cloudy accuracy** — accuracy on the held-out *cloudy* images that contain a
     sun-like bright region (real suns/bright patches from CCSN). This guards against the
     reverse shortcut ("sun visible → clear"): if augmentation taught that, this number drops.

Run from training/ with the training venv:  .venv/bin/python sun_probe.py
"""

import random
from pathlib import Path

import numpy as np
import tensorflow as tf
from PIL import Image

from train import CLEAR_LABEL, IMG_SIZE, gather_samples, stratified_split

MODEL = Path(__file__).resolve().parent.parent / "model.tflite"
LABELS = Path(__file__).resolve().parent.parent / "labels.txt"

PROBE_SEED = 1337  # distinct from training's SEED on purpose


def has_sun_like_region(path: Path) -> bool:
    """A saturated near-white region of plausible sun size (0.3–20 % of the frame)."""
    pixels = np.asarray(Image.open(path).convert("RGB").resize((64, 64)), dtype=np.float32)
    fraction = (pixels.min(axis=2) > 235).mean()
    return 0.003 <= fraction <= 0.20


def probe_sun(pixels: np.ndarray, rng: random.Random) -> np.ndarray:
    """Same optics as the training augmentation, but sampled from a wider, harsher range —
    so the probe is not merely replaying the distribution the model was trained on."""
    height, width = pixels.shape[:2]
    cx = rng.uniform(0.10, 0.90) * width
    cy = rng.uniform(0.05, 0.70) * height
    radius = rng.uniform(0.08, 0.20) * min(width, height)     # up to larger than trained
    glare = rng.uniform(0.5, 1.0)                             # up to stronger than trained
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    r = np.hypot(xx - cx, yy - cy) / radius
    core = np.clip(1.2 - r, 0, 1) ** 0.5
    bloom = np.exp(-0.5 * (r / 3.0) ** 2) * glare
    weight = np.clip(core + bloom, 0, 1)[..., None]
    return pixels * (1 - weight) + np.array([255.0, 250.0, 235.0]) * weight


def main() -> None:
    paths, labels, _ = gather_samples()
    _, val_idx = stratified_split(labels)
    model_labels = LABELS.read_text().split()

    interpreter = tf.lite.Interpreter(model_path=str(MODEL))
    interpreter.allocate_tensors()
    in_index = interpreter.get_input_details()[0]["index"]
    out_index = interpreter.get_output_details()[0]["index"]

    def predict_is_clear(pixels: np.ndarray) -> bool:
        tensor = np.expand_dims(pixels / 127.5 - 1.0, axis=0).astype(np.float32)
        interpreter.set_tensor(in_index, tensor)
        interpreter.invoke()
        probabilities = interpreter.get_tensor(out_index)[0]
        return model_labels[int(np.argmax(probabilities))] == CLEAR_LABEL

    rng = random.Random(PROBE_SEED)

    # A. clear + synthetic sun → must stay clear
    clear_val = [i for i in val_idx if labels[i] == CLEAR_LABEL]
    flips = kept = baseline_wrong = 0
    for i in clear_val:
        frame = Image.open(paths[i]).convert("RGB").resize(IMG_SIZE)
        pixels = np.asarray(frame, dtype=np.float32)
        if not predict_is_clear(pixels):
            baseline_wrong += 1
            continue
        for _ in range(3):  # three independent sun placements per image
            if predict_is_clear(probe_sun(pixels, rng)):
                kept += 1
            else:
                flips += 1
    trials = kept + flips
    print(f"A. clear+sun: {flips}/{trials} flipped to cloudy "
          f"({flips / trials:.1%}; baseline misses skipped: {baseline_wrong})")

    # B. cloudy val images that contain a real sun-like region → must stay cloudy
    sunny_cloudy = [i for i in val_idx
                    if labels[i] != CLEAR_LABEL and has_sun_like_region(paths[i])]
    correct = 0
    for i in sunny_cloudy:
        frame = Image.open(paths[i]).convert("RGB").resize(IMG_SIZE)
        correct += not predict_is_clear(np.asarray(frame, dtype=np.float32))
    print(f"B. sunny-cloudy subset: {correct}/{len(sunny_cloudy)} correct "
          f"({correct / len(sunny_cloudy):.1%})")


if __name__ == "__main__":
    main()
