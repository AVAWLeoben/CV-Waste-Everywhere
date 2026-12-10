# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reference photos for scripts/colour_profile_test.mjs and scripts/model_input_e2e_test.mjs.

Writes phone-style photos (sizes taken from the training set: 4032x3024, and 24 MP 5712x4284 stored landscape with EXIF
Orientation 6 like an iPhone does), and for each
  NAME.jpg|png   the photo
  NAME.ref.rgb   what Ultralytics feeds a 640x640 TFLite model for it: cv2.imread (EXIF applied, colour profile IGNORED)
                 -> LetterBox(INTER_LINEAR, pad 114, centred) -> RGB
Images are noise on a gradient on purpose: noise is the worst case for any resampling difference.

The reference is Ultralytics' own `LetterBox` when `ultralytics` is installed; otherwise a verbatim copy of its
geometry/resize/pad logic (ultralytics 8.4.231, ultralytics/data/augment.py, LetterBox.get_params + apply_image).

    python scripts/make_reference_fixtures.py build/fixtures
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

SIZE = 640


def _embedded_letterbox(bgr):
    """Verbatim logic of ultralytics.data.augment.LetterBox (center=True, auto=False, scale_fill=False, scaleup=True)."""
    shape = bgr.shape[:2]
    new_shape = (SIZE, SIZE)
    r = min(new_shape[0] / shape[0], new_shape[1] / shape[1])
    new_unpad = max(round(shape[1] * r), 1), max(round(shape[0] * r), 1)
    dw, dh = new_shape[1] - new_unpad[0], new_shape[0] - new_unpad[1]
    dw /= 2
    dh /= 2
    if shape[::-1] != new_unpad:
        bgr = cv2.resize(bgr, new_unpad, interpolation=cv2.INTER_LINEAR)
    top, bottom = round(dh - 0.1), round(dh + 0.1)
    left, right = round(dw - 0.1), round(dw + 0.1)
    return cv2.copyMakeBorder(bgr, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114))


def reference_letterbox(bgr):
    try:  # the real thing, if the Ultralytics package is available
        from ultralytics.data.augment import LetterBox
        return LetterBox((SIZE, SIZE), auto=False, stride=32)(image=bgr), 'ultralytics.LetterBox'
    except Exception:
        return _embedded_letterbox(bgr), 'embedded copy of ultralytics 8.4.231 LetterBox'


def make_image(w, h, rng, noise=22):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = np.stack([(xx / max(w - 1, 1)) * 200 + 20, (yy / max(h - 1, 1)) * 200 + 20, ((xx + yy) % 97) / 97 * 160 + 40], -1)
    img = base + rng.normal(0, noise, base.shape)  # strong noise: resampling differences show up immediately
    return np.clip(img, 0, 255).astype(np.uint8)  # RGB


def write_photos(out, rng):
    from PIL import Image
    out.mkdir(parents=True, exist_ok=True)
    rgb = make_image(4032, 3024, rng, noise=8)
    yy, xx = np.mgrid[0:3024, 0:4032]
    rgb = np.clip(rgb.astype(np.int16) + (9 * np.sin(xx * 1.9) * np.sin(yy * 2.3))[..., None], 0, 255).astype(np.uint8)  # fine texture
    exif6 = Image.Exif()
    exif6[0x0112] = 6   # stored landscape, displayed portrait: how phones store portrait shots
    written = []

    def save(name, image, ext, **kwargs):
        path = out / f'{name}.{ext}'
        image.save(path, **kwargs)
        ref_bgr, source = reference_letterbox(cv2.imread(str(path)))   # cv2.imread: EXIF applied, ICC profile ignored
        assert ref_bgr.shape == (SIZE, SIZE, 3), ref_bgr.shape
        (out / f'{name}.ref.rgb').write_bytes(np.ascontiguousarray(ref_bgr[..., ::-1]).tobytes())
        written.append({'name': name, 'file': path.name, 'source_size': list(image.size), 'reference': source})

    save('photo-landscape', Image.fromarray(rgb), 'jpg', quality=92, subsampling=2)
    save('photo-portrait-exif6', Image.fromarray(rgb), 'jpg', quality=92, subsampling=2, exif=exif6)
    # Display-P3 tagged photos (what iPhones produce): cv2.imread ignores the profile, browsers convert it unless removed.
    icc = (Path(__file__).parent / 'fixtures' / 'display-p3.icc').read_bytes()
    saturated = np.clip(rgb.astype(np.int16) * 1.15 - 20, 0, 255).astype(np.uint8)  # colours where P3 and sRGB differ most
    save('photo-p3-exif6', Image.fromarray(saturated), 'jpg', quality=92, subsampling=2, exif=exif6, icc_profile=icc)
    save('photo-p3-png', Image.fromarray(np.ascontiguousarray(saturated[::2, ::2])), 'png', icc_profile=icc)
    # The largest photos in the training set: 24 MP (5712x4284), stored landscape + EXIF 6.
    big = make_image(5712, 4284, rng, noise=8)
    save('photo-24mp-exif6', Image.fromarray(big), 'jpg', quality=92, subsampling=2, exif=exif6)
    return written


def main(out_dir):
    out = Path(out_dir)
    rng = np.random.default_rng(1234)
    photos = write_photos(out, rng)
    (out / 'manifest.json').write_text(json.dumps({'size': SIZE, 'opencv': cv2.__version__, 'photos': photos}, indent=1))
    print(f'wrote {len(photos)} photos to {out} (reference: {photos[0]["reference"]}, OpenCV {cv2.__version__})')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'build/fixtures')
