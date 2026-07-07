"""Fetch free-licensed clear-sky images from Wikimedia Commons (REQUIREMENTS §7).

CCSN provides only *cloudy* images (11 cloud genera), so the "clear" class needs a separate,
license-clean source. Two lessons from the first attempt are baked in here:

1. **Search by category, not by text.** A relevance *search* for "clear blue sky" returns any
   image whose description mentions those words — buildings, paintings, light bulbs — because it
   matches text, not content. Commons *categories* under ``Category:Blue sky`` are curated by
   humans looking at the image, so they are the right starting point. We walk them recursively.

2. **Keep the sky, not the scene.** Even curated categories are mostly scenes *under* a blue
   sky (bridges, fields, skylines). The camera this model serves sees *sky*, so from every
   candidate we extract a square top-center **crop** and keep it only if the crop itself is
   genuinely cloudless: almost entirely blue-dominant, smooth (sky has no texture), and free of
   bright desaturated patches (clouds are white). Thresholds were calibrated on hand-audited
   examples, and the final dataset is still audited by eye (contact sheets) — the screen just
   removes the bulk.

Licenses: any *free* Commons license is acceptable for local training (the dataset is
git-ignored and never redistributed; only this provenance CSV is committed). NC/ND variants are
rejected. Per-image provenance (title, page URL, license, author) goes to
``clear_sky_provenance.csv`` so the licensing is fully auditable.

Run from the training/ directory with the training venv:
    .venv/bin/python fetch_clear_sky.py
"""

import csv
import io
import re
import sys
import time
from pathlib import Path

import numpy as np
import requests
from PIL import Image

API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia's User-Agent policy requires a contact URL; a vague UA gets rate-limited (HTTP 429).
HEADERS = {
    "User-Agent": "solar-orientation-assistant/0.1 "
                  "(https://github.com/example/solar-orientation-assistant)"
}
_SESSION = requests.Session()
_SESSION.headers.update(HEADERS)
DOWNLOAD_DELAY = 0.6  # seconds between downloads — stay within Wikimedia's robot policy

# Human-curated content categories (walked recursively up to MAX_DEPTH).
SEED_CATEGORIES = [
    "Category:Blue sky background",
    "Category:Blue sky in unidentified locations",
    "Category:Blue sky with the Moon",
    "Category:Blue sky by country",
    "Category:Blue sky by city",
]
MAX_DEPTH = 2

OUTPUT_DIR = Path("data/clear_sky")
# Provenance lives outside data/ (which is git-ignored) so the license audit trail is committed.
PROVENANCE_CSV = Path("clear_sky_provenance.csv")
MAX_IMAGES = 250
THUMB_WIDTH = 256

# The committed demo image (demo/scenarios/images/clear.jpg) comes from these same categories.
# It is deliberately held out of training (the demo shows generalisation), so a re-run of this
# script must never pull it back into the dataset.
EXCLUDE_TITLES = {"File:Sky - Blue - by Canon PowerShot A470 - Nishapur.JPG"}

# Cloudless-crop screen thresholds, calibrated on hand-audited examples. Two subtleties learned
# the hard way: the blueness test must demand blue *exceeding* red (grey planes/poles/clouds
# count as "blue-dominant" under a mere b >= r test), and texture (the gradient) is what
# separates real cloud from blue sky once small clouds blur away at screening resolution —
# audited clouds/objects scored gradient >= 1.78, clean skies <= 1.08.
CROP_FRACTIONS = (0.55, 0.35)  # try a deep top crop first, then a shallower one
SKY_BLUE_MIN = 0.97    # fraction of genuinely blue pixels (blue - red >= 12) in the crop
GRADIENT_MAX = 1.5     # mean horizontal brightness gradient in the crop (texture)


def polite_get(url: str, **kwargs: object) -> requests.Response:
    """GET with retry + exponential backoff on HTTP 429 (rate limiting)."""
    for attempt in range(5):
        response = _SESSION.get(url, timeout=60, **kwargs)  # type: ignore[arg-type]
        if response.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        response.raise_for_status()
        return response
    response.raise_for_status()
    return response


def is_free_license(license_short: str) -> bool:
    """Accept CC0 / public domain / CC BY / CC BY-SA; reject NC/ND and anything unknown."""
    text = license_short.lower()
    if "nc" in text or "nd" in text:
        return False
    return any(token in text for token in ("cc0", "public domain", "pd", "cc by"))


def is_cloudless_sky(crop: Image.Image) -> bool:
    """The pixel screen: genuinely blue everywhere, and smooth (sky has no texture)."""
    pixels = np.asarray(crop.convert("RGB").resize((64, 64)), dtype=np.float32)
    sky_blue = (pixels[..., 2] - pixels[..., 0] >= 12).mean()  # blue clearly above red
    gradient = np.abs(np.diff(pixels.mean(axis=2), axis=1)).mean()
    return sky_blue >= SKY_BLUE_MIN and gradient <= GRADIENT_MAX


def extract_sky_crop(image_bytes: bytes) -> Image.Image | None:
    """A square top-center crop of the image, if a genuinely cloudless one can be found."""
    try:
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    except Exception:
        return None
    width, height = image.size
    for fraction in CROP_FRACTIONS:
        side = min(width, max(32, int(height * fraction)))
        crop = image.crop(((width - side) // 2, 0, (width + side) // 2, side))
        if is_cloudless_sky(crop):
            return crop
    return None


def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text).strip()


def category_files(category: str, depth: int, visited: set[str]):
    """Yield (title, imageinfo) for every file in ``category``, recursing into subcategories."""
    if category in visited or depth > MAX_DEPTH:
        return
    visited.add(category)
    params = {
        "action": "query", "format": "json", "generator": "categorymembers",
        "gcmtitle": category, "gcmtype": "subcat|file", "gcmlimit": "100",
        "prop": "imageinfo", "iiprop": "url|extmetadata|mime", "iiurlwidth": str(THUMB_WIDTH),
    }
    while True:
        data = polite_get(API, params=params).json()
        for page in data.get("query", {}).get("pages", {}).values():
            title = page["title"]
            if title.startswith("Category:"):
                yield from category_files(title, depth + 1, visited)
            elif page.get("imageinfo"):
                yield title, page["imageinfo"][0]
        if "continue" in data:
            params.update(data["continue"])
            time.sleep(0.3)  # be polite to the API
        else:
            return


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    visited: set[str] = set()
    rows: list[dict[str, str]] = []
    screened_out = 0

    for seed in SEED_CATEGORIES:
        if len(rows) >= MAX_IMAGES:
            break
        print(f"category walk: {seed}")
        for title, info in category_files(seed, depth=0, visited=visited):
            if len(rows) >= MAX_IMAGES:
                break  # stop the walk outright — continuing would keep hitting the API for nothing
            if title in seen or title in EXCLUDE_TITLES:
                continue
            seen.add(title)
            if info.get("mime") not in ("image/jpeg", "image/png"):
                continue
            meta = info.get("extmetadata", {})
            license_short = meta.get("LicenseShortName", {}).get("value", "")
            if not is_free_license(license_short):
                continue
            thumb = info.get("thumburl")
            if not thumb:
                continue
            try:
                image = polite_get(thumb)
            except requests.RequestException as exc:
                print(f"  skip {title}: {exc}")
                continue
            time.sleep(DOWNLOAD_DELAY)

            crop = extract_sky_crop(image.content)
            if crop is None:
                screened_out += 1
                continue

            name = f"clear_{len(rows):04d}.jpg"
            crop.save(OUTPUT_DIR / name, quality=92)
            rows.append({
                "file": name,
                "title": title,
                "page": info.get("descriptionurl", ""),
                "license": license_short,
                "author": strip_html(meta.get("Artist", {}).get("value", "")),
            })
            if len(rows) % 25 == 0:
                print(f"  kept {len(rows)} (screened out {screened_out})")

    with PROVENANCE_CSV.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["file", "title", "page", "license", "author"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"done: kept {len(rows)} sky images in {OUTPUT_DIR} "
          f"(pixel screen rejected {screened_out}); provenance in {PROVENANCE_CSV}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
