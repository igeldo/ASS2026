# Model training (off-Pi build phase)

This directory builds the sky classifier that the runtime loads as `model.tflite`. It is
**separate from the runtime**: the `solar` package never imports anything here, and the
Raspberry Pi only needs `tflite-runtime` (not TensorFlow). See REQUIREMENTS §7.

## What it produces
A 12-class image classifier — `clear` + the 11 CCSN cloud genera (Ac, As, Cb, Cc, Ci, Cs, Ct,
Cu, Ns, Sc, St) — as a dynamic-range-quantized `model.tflite` plus `labels.txt`, written to the
repository root. At runtime the genus is collapsed to **clear/cloudy** for the recommendation
and reported as read-only **context** (A1+context).

## Data
- **Cloudy:** the [CCSN database](https://doi.org/10.7910/DVN/CADDPD) (11 genera, 2,543 images) —
  **CC0 1.0** (verified via the Harvard Dataverse record; a GitHub mirror exists at
  [Callmewuxin/CCSN_dataset](https://github.com/Callmewuxin/CCSN_dataset)).
- **Clear:** free-licensed sky photos (CC0 / public domain / CC BY / CC BY-SA — NC/ND rejected)
  fetched from human-curated Wikimedia Commons *categories* by `fetch_clear_sky.py`, then passed
  through a pixel-level sky-likeness screen and a manual contact-sheet audit. Per-image
  provenance (title, page, license, author) is recorded in `clear_sky_provenance.csv`.

Datasets live under `data/` and are **git-ignored** — they are used locally for training and
never redistributed; the repo commits provenance, not bytes. Anything that *is* committed (the
two demo images) must be CC0/PD — check its provenance row first.

⚠️ **Lesson learned (kept for the write-up):** the first version of `fetch_clear_sky.py` used a
free-text *search* for "clear blue sky", which matches descriptions, not content — the result
was ~98% non-sky images (paintings, light bulbs, coats of arms) and an inflated, meaningless
accuracy number. The rebuilt fetch walks curated categories and screens the pixels; the rejected
originals are kept locally in `data/rejected_not_sky/` for comparison.

The MobileNetV2 base weights are the ImageNet weights shipped via Keras (Apache 2.0).

## How to run
```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt        # full TensorFlow — large, off-Pi only

# 1. Get the data
git clone --depth 1 https://github.com/Callmewuxin/CCSN_dataset data/ccsn-repo
.venv/bin/python fetch_clear_sky.py              # curated + screened sky images → data/clear_sky/

# 2. Train + export (writes ../model.tflite and ../labels.txt)
.venv/bin/python train.py
```

The training run prints a held-out accuracy for both the 12-class genus task and the
clear-vs-cloudy collapse (the metric that actually drives the recommendation). Model *accuracy*
is intentionally out of the pytest suite (§16); the runtime code that consumes the model
(`collapse`, the schema field) is unit-tested.

**Why train at all?** Measured on the same held-out split (533 images), the brightness
heuristic (`SimulatedClassifier`'s rule) scores **42.6%** clear-vs-cloudy — worse than a coin
flip, because most CCSN cloud photos are *bright white*, so "bright = clear" is systematically
wrong. The trained head scores **~99%**. Training only the 12-way softmax head on frozen
MobileNetV2 features (~15k learned parameters) is the smallest learning step that meets the
"real ML on the Pi" requirement; the feature extractor itself is never trained.

## Sun robustness (measured)

The sun appears in many CCSN *cloudy* photos but — by curation — in none of the clear crops,
so the first model learned the shortcut "bright sun/flare → cloud" (it filed sun glare under
the hazy genera Cc/Cs). `train.py` therefore composites a synthetic sun onto ~30% of training
images **of both classes** (labels unchanged), making "sun present" carry no class information.
`sun_probe.py` is the regression test, run against the exported artifact with deliberately
harsher sun parameters than training used:

| Check (all on held-out data) | before | after |
|---|---|---|
| clear-vs-cloudy accuracy (533 images) | 99.1% | 98.9% |
| clear+sun images flipping to cloudy | 89.3% | **3.8%** |
| sunny-*cloudy* images still correct (148 real CCSN suns) | 100% | 100% |

The third row guards against the reverse shortcut ("sun → clear"): balanced augmentation did
not introduce it. Remaining caveat: the synthetic sun is a model of the real one — the field
test with the real webcam is the final check.
