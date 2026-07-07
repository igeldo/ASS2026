"""Transfer-train the sky classifier and export it to TFLite (REQUIREMENTS §7).

Approach (standard, lightweight transfer learning):
  1. Use a frozen ImageNet-pretrained **MobileNetV2** as a fixed feature extractor.
  2. Compute its 1280-d feature for every training image **once** (fast on CPU — the base is
     never re-run per epoch), then train a small softmax **head** on those features.
  3. Recombine base + head into one model and export it to a dynamic-range-quantized
     `model.tflite` (≈4× smaller, fast on the Pi CPU; NFR1/NFR2), plus a `labels.txt`.

Classes = "clear" (curated Wikimedia sky crops) + the 11 CCSN cloud genera → 12 classes. The
runtime collapses the genus to clear/cloudy for the decision and reports the genus as context
(A1+context).

Sun augmentation: the sun appears in many CCSN *cloudy* photos but (by curation) in none of the
clear crops, so a naive model learns the shortcut "bright sun/flare → cloud" — measured as 92%
of clear images flipping to cloudy when a synthetic sun is composited in. The fix is to make
the sun feature carry **no class information**: during training, a synthetic sun (randomised
position, size, intensity) is composited onto a fraction of images of *both* classes, keeping
their labels. The model then has to base the decision on actual cloud texture.
``sun_probe.py`` verifies this measurably; the held-out split stays un-augmented.

Run from training/ with the training venv:  .venv/bin/python train.py
"""

import random
from pathlib import Path

import numpy as np
import tensorflow as tf
from PIL import Image

# Anchored at this file, so the script works regardless of the current working directory.
_HERE = Path(__file__).resolve().parent
CCSN_ROOT = _HERE / "data/ccsn-repo"
CLEAR_DIR = _HERE / "data/clear_sky"
OUT_MODEL = _HERE.parent / "model.tflite"
OUT_LABELS = _HERE.parent / "labels.txt"

IMG_SIZE = (224, 224)
SEED = 42
VAL_FRACTION = 0.2
EPOCHS = 25
BATCH = 32

# Fraction of *training* images (any class) that additionally contribute a sun-augmented copy.
SUN_AUGMENT_FRACTION = 0.3

CLEAR_LABEL = "clear"

# The committed demo images are held out of training, so the demo shows the model generalising
# to unseen photos rather than recalling its own training data. The clear demo photo is not in
# the dataset at all; the cloudy one (CCSN Cb-N001) is skipped here.
DEMO_IMAGES = {"Cb-N001.jpg"}


def gather_samples() -> tuple[list[Path], list[str], list[str]]:
    """Collect (image_path, label) pairs and the sorted class-name list."""
    samples: list[tuple[Path, str]] = []
    for image in CLEAR_DIR.glob("*.jpg"):
        samples.append((image, CLEAR_LABEL))
    for class_dir in sorted(p for p in CCSN_ROOT.iterdir() if p.is_dir()):
        for image in class_dir.glob("*.jpg"):
            if image.name not in DEMO_IMAGES:
                samples.append((image, class_dir.name))

    class_names = sorted({label for _, label in samples})
    paths = [p for p, _ in samples]
    labels = [label for _, label in samples]
    return paths, labels, class_names


def stratified_split(labels: list[str]) -> tuple[list[int], list[int]]:
    """Per-class 80/20 split so every class appears in both train and validation."""
    by_class: dict[str, list[int]] = {}
    for index, label in enumerate(labels):
        by_class.setdefault(label, []).append(index)
    rng = random.Random(SEED)
    train_idx: list[int] = []
    val_idx: list[int] = []
    for indices in by_class.values():
        rng.shuffle(indices)
        cut = max(1, int(len(indices) * VAL_FRACTION))
        val_idx.extend(indices[:cut])
        train_idx.extend(indices[cut:])
    return train_idx, val_idx


def load_image(path: tf.Tensor) -> tf.Tensor:
    """Read, decode, resize and MobileNetV2-preprocess one image (scale to [-1, 1])."""
    raw = tf.io.read_file(path)
    image = tf.image.decode_image(raw, channels=3, expand_animations=False)
    image = tf.image.resize(image, IMG_SIZE)
    return tf.keras.applications.mobilenet_v2.preprocess_input(tf.cast(image, tf.float32))


def add_synthetic_sun(pixels: np.ndarray, rng: random.Random) -> np.ndarray:
    """Composite a synthetic sun (saturated disc + wide soft glare) onto an RGB float image.

    Parameters are randomised so the sun carries no consistent pattern: position anywhere in
    the upper two thirds, disc radius 6–16 % of the frame, glare strength varied. Used for
    both classes with the same probability, so "sun present" is useless as a class shortcut.
    """
    height, width = pixels.shape[:2]
    cx = rng.uniform(0.15, 0.85) * width
    cy = rng.uniform(0.10, 0.60) * height
    radius = rng.uniform(0.06, 0.16) * min(width, height)
    glare = rng.uniform(0.4, 0.9)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    r = np.hypot(xx - cx, yy - cy) / radius
    core = np.clip(1.2 - r, 0, 1) ** 0.5                 # the saturated disc
    bloom = np.exp(-0.5 * (r / 3.0) ** 2) * glare        # the wide soft glare around it
    weight = np.clip(core + bloom, 0, 1)[..., None]
    sun_color = np.array([255.0, 250.0, 235.0])          # white with a warm cast
    return pixels * (1 - weight) + sun_color * weight


def compute_sun_augmented_features(base: tf.keras.Model, paths: list[Path],
                                   rng: random.Random) -> np.ndarray:
    """Features for sun-augmented copies of ``paths`` (plain batched loop, PIL + numpy)."""
    features = []
    for start in range(0, len(paths), BATCH):
        batch = []
        for path in paths[start:start + BATCH]:
            frame = Image.open(path).convert("RGB").resize(IMG_SIZE)
            pixels = add_synthetic_sun(np.asarray(frame, dtype=np.float32), rng)
            batch.append(pixels / 127.5 - 1.0)           # MobileNetV2 preprocessing
        features.append(base.predict(np.stack(batch), verbose=0))
    return np.concatenate(features)


def compute_features(base: tf.keras.Model, paths: list[Path]) -> np.ndarray:
    """Run the frozen base over every image once to get 1280-d feature vectors."""
    dataset = (
        tf.data.Dataset.from_tensor_slices([str(p) for p in paths])
        .map(load_image, num_parallel_calls=tf.data.AUTOTUNE)
        .batch(BATCH)
        .prefetch(tf.data.AUTOTUNE)
    )
    return base.predict(dataset, verbose=1)


def main() -> None:
    tf.random.set_seed(SEED)
    paths, labels, class_names = gather_samples()
    label_to_index = {name: i for i, name in enumerate(class_names)}
    y = np.array([label_to_index[label] for label in labels], dtype=np.int64)
    print(f"{len(paths)} images, {len(class_names)} classes: {class_names}")

    train_idx, val_idx = stratified_split(labels)

    # 1. Frozen feature extractor (global-average-pooled MobileNetV2 → 1280-d vector).
    base = tf.keras.applications.MobileNetV2(
        include_top=False, weights="imagenet", input_shape=(*IMG_SIZE, 3), pooling="avg")
    base.trainable = False

    # 2. Compute features once, then train the small head on them.
    print("extracting features (frozen base, one pass)...")
    features = compute_features(base, paths)
    x_train, y_train = features[train_idx], y[train_idx]
    x_val, y_val = features[val_idx], y[val_idx]

    # 2b. Sun augmentation (training split only; the held-out split stays pristine): a random
    # ~30% of training images — of BOTH classes, so the sun is class-uninformative — contribute
    # an extra copy with a synthetic sun composited in, keeping their original label.
    rng = random.Random(SEED)
    augmented_idx = [i for i in train_idx if rng.random() < SUN_AUGMENT_FRACTION]
    print(f"sun-augmenting {len(augmented_idx)} training images...")
    x_aug = compute_sun_augmented_features(base, [paths[i] for i in augmented_idx], rng)
    x_train = np.concatenate([x_train, x_aug])
    y_train = np.concatenate([y_train, y[augmented_idx]])

    head = tf.keras.Sequential([
        tf.keras.layers.Input(shape=(features.shape[1],)),
        tf.keras.layers.Dropout(0.2),
        tf.keras.layers.Dense(len(class_names), activation="softmax"),
    ])
    head.compile(optimizer="adam", loss="sparse_categorical_crossentropy", metrics=["accuracy"])
    head.fit(x_train, y_train, validation_data=(x_val, y_val), epochs=EPOCHS, batch_size=BATCH,
             verbose=2)

    # Held-out accuracy: full 12-class, and the clear-vs-cloudy collapse that drives the decision.
    val_pred = head.predict(x_val, verbose=0).argmax(axis=1)
    full_acc = float((val_pred == y_val).mean())
    clear_index = label_to_index[CLEAR_LABEL]
    binary_acc = float(((val_pred == clear_index) == (y_val == clear_index)).mean())
    print(f"\nheld-out accuracy: {full_acc:.3f} (12-class genus)")
    print(f"held-out accuracy: {binary_acc:.3f} (clear-vs-cloudy collapse — the decision metric)")

    # 3. Recombine base + head into one image→probabilities model and export to TFLite.
    combined = tf.keras.Model(base.input, head(base.output))
    converter = tf.lite.TFLiteConverter.from_keras_model(combined)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]  # dynamic-range quantization
    OUT_MODEL.write_bytes(converter.convert())
    OUT_LABELS.write_text("\n".join(class_names) + "\n")
    print(f"\nwrote {OUT_MODEL} ({OUT_MODEL.stat().st_size // 1024} KiB) and {OUT_LABELS}")


if __name__ == "__main__":
    main()
