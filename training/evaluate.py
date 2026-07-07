"""Held-out accuracy check for the exported model.tflite (REQUIREMENTS §7, §16).

Runs the *actual exported TFLite model* (the artifact the Pi loads) over the same held-out
validation split used in training, and reports both the 12-class genus accuracy and the
clear-vs-cloudy collapse accuracy — the metric that drives the recommendation.

Run from training/ with the training venv:  .venv/bin/python evaluate.py
"""

from pathlib import Path

import numpy as np
import tensorflow as tf
from PIL import Image

from train import CLEAR_LABEL, IMG_SIZE, gather_samples, stratified_split

# Anchored at this file, so the script works regardless of the current working directory.
MODEL = Path(__file__).resolve().parent.parent / "model.tflite"
LABELS = Path(__file__).resolve().parent.parent / "labels.txt"


def preprocess(path: Path) -> np.ndarray:
    """Exactly the runtime TFLiteClassifier preprocessing: RGB, centre-square crop, resize,
    scale to [-1, 1]. (The datasets are square, so the crop is a no-op here — it matters for
    the Pi camera's rectangular frames.)"""
    frame = Image.open(path).convert("RGB")
    width, height = frame.size
    side = min(width, height)
    frame = frame.crop(((width - side) // 2, (height - side) // 2,
                        (width + side) // 2, (height + side) // 2)).resize(IMG_SIZE)
    tensor = (np.asarray(frame, dtype=np.float32) / 127.5) - 1.0
    return np.expand_dims(tensor, axis=0)


def main() -> None:
    paths, labels, _ = gather_samples()
    _, val_idx = stratified_split(labels)
    model_labels = LABELS.read_text().split()

    interpreter = tf.lite.Interpreter(model_path=str(MODEL))
    interpreter.allocate_tensors()
    in_index = interpreter.get_input_details()[0]["index"]
    out_index = interpreter.get_output_details()[0]["index"]

    correct_full = 0
    correct_binary = 0
    for i in val_idx:
        interpreter.set_tensor(in_index, preprocess(paths[i]))
        interpreter.invoke()
        probs = interpreter.get_tensor(out_index)[0]
        predicted = model_labels[int(np.argmax(probs))]
        actual = labels[i]
        correct_full += predicted == actual
        correct_binary += (predicted == CLEAR_LABEL) == (actual == CLEAR_LABEL)

    n = len(val_idx)
    print(f"held-out set: {n} images")
    print(f"12-class genus accuracy:        {correct_full / n:.3f}")
    print(f"clear-vs-cloudy accuracy:       {correct_binary / n:.3f}  (the decision metric)")


if __name__ == "__main__":
    main()
