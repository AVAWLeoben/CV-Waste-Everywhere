# Preprocessing: what the model sees

Question: does the app's preprocessing or cropping hurt the model, which was trained at 640×640 on 4:3 phone photos?

**Short answer.** The resize/letterbox step was already exact and nothing was cropped before it. Two things did differ from training and are fixed in v0.7.4: the **colour profile** of photos and the **16:9 camera request**.

## What the model was trained on

- `imgsz` 640, Ultralytics 8.4.40 (read from the `.pt` metadata without loading it).
- `Data.cache`: 103 images, 89 × 4032×3024, 12 × 5712×4284 (24 MP), 2 × 3840×2160. So 101 of 103 are 4:3.
- Ultralytics reads images with OpenCV. OpenCV uses the stored pixel numbers and **ignores embedded colour profiles**.
  `Convert_Heic_To_Jpg.txt` clears `image.info`, so those JPGs carry no profile either.

## What the app does

`CLASSIFY` draws the full-resolution photo or video frame 1:1 onto a canvas and hands it to `@ultralytics/yolo`,
which letterboxes it to 640×640 (bilinear resize, grey 114 padding, centred), exactly like Ultralytics' `LetterBox`.
Boxes come back in the coordinates of the original frame.

Measured in a real browser against Ultralytics' own pipeline (the 640×640 tensor handed to the model, in grey levels 0–255):

| input | v0.7.3 | v0.7.4 |
|---|---|---|
| 4032×3024 JPEG, EXIF-rotated portrait, 24 MP (5712×4284) | 0 difference | 0 |
| JPEG/PNG tagged Display-P3 (iPhone default), saturated test image | up to 109 off | 0 |
| real boot photo tagged Display-P3 | up to 56 off, mean 1.1, 10 % of values off by more than 2 | 0 |

## What changed

1. **Colour profile.** Browsers convert tagged photos (iPhone: Display-P3) to sRGB; OpenCV does not, so the model got different
   numbers than in training. The model input now comes from a copy of the chosen file without its colour-profile metadata
   (JPEG ICC segments; PNG `iCCP`/`gAMA`/`cHRM`/`sRGB`/`cICP`). EXIF orientation is kept, the photo shown on screen is untouched,
   and if anything looks unusual the original decode is used. *Info → Test details* shows `colourProfile`.
2. **Camera.** The request was 1280×720 (16:9), which is normally a crop of a 4:3 sensor, so the live camera saw less than the training
   photos did. It now asks for 4:3 up to 1920×1440 (`camera` in *Info → Test details* shows what the device delivered). If a device only offers 16:9,
   the whole frame is still used, never cropped.

## Left as it is, on purpose

- The preview on screen is a centred crop ("cover") of the frame; the model always receives the **whole** frame, so it can see slightly more than the preview shows.
- Confidence 0.25. `iou` 0.65 (Ultralytics default 0.7) cannot change what is shown, because only the highest-confidence box is displayed.
- The CI export pins `ultralytics==8.4.16` while training used 8.4.40; `export_model.py` checks the export numerically against PyTorch.
- Runtime: `@ultralytics/yolo@0.0.55`, `@litertjs/core@2.5.3` from esm.sh / jsdelivr (pinned versions).

## Tests (CI step "Prove the model input equals Ultralytics' pipeline")

`make_reference_fixtures.py` writes phone-sized photos with the reference tensor computed by OpenCV/`LetterBox`.
`model_input_e2e_test.mjs` runs the real app and runtime in Chromium against a synthetic stand-in model and requires 0 grey levels difference,
the full-resolution frame at the library, boxes in original coordinates, the 4:3 camera request, no horizontal padding, and no request leaving the site.
`colour_profile_test.mjs` unit-tests the profile removal on the code exactly as shipped in `web/app.js`.
Locally: `pip install -r scripts/requirements-test.txt`, then the same commands as in `.github/workflows/bootstrap.yml`.

## Not verified

Real waste weights and real waste photos (the model is exported in CI only), Safari/iOS, Firefox, real phones, and very large photos on iOS
(WebKit limits canvas size; the largest training photos are 24 MP). If a 24 MP photo fails on an iPhone, the fix is to resize in JavaScript with the same
letterbox arithmetic before handing the frame over. Also unmeasured: memory on low-end phones for a 24 MP photo that carries a colour profile
(a second decoded copy exists while that photo is open).
