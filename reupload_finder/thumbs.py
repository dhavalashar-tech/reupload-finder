"""Thumbnail similarity with perceptual hashes (no API needed)."""
from __future__ import annotations

import io

import requests


def load_image(url: str, session: requests.Session | None = None):
    """Download an image and return a PIL image, or None if it can't be fetched."""
    if not url:
        return None
    try:
        from PIL import Image
        resp = (session or requests).get(url, timeout=15)
        if resp.status_code != 200:
            return None
        return Image.open(io.BytesIO(resp.content)).convert("RGB")
    except Exception:
        return None


def _crop_letterbox(img):
    """YouTube 4:3 thumbnails ('hqdefault') carry black bars; crop to the 16:9 middle."""
    w, h = img.size
    if h and abs(w / h - 4 / 3) < 0.05:
        bar = int((h - w * 9 / 16) / 2)
        if bar > 0:
            img = img.crop((0, bar, w, h - bar))
    return img


def similarity(a, b) -> int | None:
    """0-100. Combines pHash and dHash, and also checks a mirrored copy (a common re-upload trick)."""
    if a is None or b is None:
        return None
    import imagehash
    from PIL import ImageOps

    a, b = _crop_letterbox(a), _crop_letterbox(b)
    best = 0.0
    for bb in (b, ImageOps.mirror(b)):
        p = 1 - (imagehash.phash(a) - imagehash.phash(bb)) / 64
        d = 1 - (imagehash.dhash(a) - imagehash.dhash(bb)) / 64
        best = max(best, 0.6 * p + 0.4 * d)
    # Unrelated images still score ~50% on hash bits; rescale so 50% -> 0 and 100% -> 100.
    return max(0, min(100, round((best - 0.5) / 0.5 * 100)))
