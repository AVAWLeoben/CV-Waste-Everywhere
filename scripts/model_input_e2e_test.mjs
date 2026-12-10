// SPDX-License-Identifier: AGPL-3.0-or-later
// End-to-end proof, in a real browser, with the REAL pinned runtime and the REAL app code (only the model is a stand-in):
//   1. PHOTOS: the 640x640 tensor the model receives equals what Ultralytics itself feeds a 640 model for the same file
//      (cv2.imread -> LetterBox, INTER_LINEAR, pad 114), to the grey level (0 difference). That covers EXIF rotation,
//      phone-sized (12 MP / 24 MP) files, PNGs and Display-P3 tagged photos (colour profile removed for the model input).
//      The library must also receive the full-resolution frame: nothing is cropped or downscaled before it.
//   2. CAMERA: the app asks for a 4:3 stream (like the 4:3 training photos) and no part of the delivered frame is cropped
//      before the letterbox (a 4:3 frame gets 80 px bars, a 16:9 frame 140 px bars; the full width is always used).
//   3. Nothing leaves the site: every request goes to the fake origin, no console errors.
//
//   python scripts/make_reference_fixtures.py build/fixtures
//   python scripts/make_synthetic_model.py build/fixtures/synthetic.tflite web/config.json
//   python scripts/build_e2e_site.py build/e2e-site build/fixtures/synthetic.tflite
//   node scripts/model_input_e2e_test.mjs build/e2e-site build/fixtures
//
// Served from a fake https origin (not localhost): some libraries switch behaviour on localhost.
import {chromium} from 'playwright';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const site = path.resolve(process.argv[2] || 'build/e2e-site');
const fixtures = path.resolve(process.argv[3] || 'build/fixtures');
const ORIGIN = 'https://waste.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
  '.wasm': 'application/wasm', '.svg': 'image/svg+xml', '.tflite': 'application/octet-stream'};
const SIZE = 640, PAD = 114;
const manifest = JSON.parse(fs.readFileSync(path.join(fixtures, 'manifest.json'), 'utf8'));

const browser = await chromium.launch();
const context = await browser.newContext({viewport: {width: 390, height: 844}});
const requests = [], consoleErrors = [];
await context.route(`${ORIGIN}/**`, route => {
  const url = new URL(route.request().url());
  let file = path.join(site, decodeURIComponent(url.pathname));
  if (url.pathname.endsWith('/')) file = path.join(file, 'index.html');
  if (!file.startsWith(site) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) return route.fulfill({status: 404, body: 'not found'});
  return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream', body: fs.readFileSync(file)});
});
// Anything NOT on the fake origin is blocked and recorded, so a stray CDN call cannot succeed silently.
await context.route(url => new URL(url).origin !== ORIGIN, route => { requests.push(route.request().url()); return route.abort(); });
context.on('request', r => requests.push(r.url()));
// WebGPU hidden on purpose: the CPU/wasm path is deterministic in headless CI.
await context.addInitScript(() => Object.defineProperty(navigator, 'gpu', {value: undefined}));

function watch(page) {
  page.on('pageerror', e => consoleErrors.push('pageerror: ' + e.message));
  // LiteRT's wasm writes its own INFO:/WARNING: log lines to stderr, which browsers report as console.error: not failures.
  page.on('console', m => { if (m.type() === 'error' && !/^(INFO|WARNING): /.test(m.text())) consoleErrors.push(m.text()); });
}

// Record the exact tensor the library's own preprocess_rgba() hands to LiteRT (same module instance the app uses).
async function recordTensor(page) {
  await page.evaluate(async () => {
    const imports = JSON.parse(document.querySelector('script[type=importmap]').textContent).imports;
    const glue = await import(new URL(imports['@ultralytics/yolo'].replace('/dist/index.js', '/pkg/ultralytics_inference_web.js'), document.baseURI).href);
    const original = glue.YoloPipeline.prototype.preprocess_rgba;
    glue.YoloPipeline.prototype.preprocess_rgba = function (rgba, w, h) {
      const t = original.call(this, rgba, w, h);
      window.__input = {w, h, tensor: Float32Array.from(t)};
      return t;
    };
  });
}

// The synthetic model always reports one box, [160,200,480,440] in 640x640 input pixels. The app must hand it back in the
// coordinates of the ORIGINAL frame (what lets the overlay line up with the photo), whatever the frame's shape.
function expectedBox(w, h) {
  const scale = Math.min(SIZE / w, SIZE / h), newW = Math.round(w * scale), newH = Math.round(h * scale);
  const padX = Math.round((SIZE - newW) / 2 - 0.1), padY = Math.round((SIZE - newH) / 2 - 0.1);
  return [(160 - padX) / scale, (200 - padY) / scale, (480 - padX) / scale, (440 - padY) / scale];
}
async function checkDetection(page, d, w, h, what) {
  assert.equal(d.detections.length, 1, `${what}: expected the synthetic model's single detection, got ${JSON.stringify(d.detections)}`);
  const [det] = d.detections, want = expectedBox(w, h);
  assert.equal(det.cls, 0);
  assert(Math.abs(det.conf - 0.9) < 1e-3, `${what}: confidence ${det.conf}`);
  [det.x1, det.y1, det.x2, det.y2].forEach((v, i) => assert(Math.abs(v - want[i]) <= 1.5, `${what}: box ${[det.x1, det.y1, det.x2, det.y2].map(Math.round)} is not ${want.map(Math.round)} in original-image coordinates`));
  assert.equal((await page.locator('#name').textContent()).trim(), 'Papier', `${what}: result text`);
}

async function classify(page, what) {
  await page.waitForFunction(() => !document.querySelector('#classify').disabled, null, {timeout: 120000});
  await page.locator('#classify').click();
  await page.waitForFunction(() => ['result', 'error'].includes(document.body.dataset.phase), null, {timeout: 120000});
  const d = JSON.parse(await page.locator('#diagnostics').textContent());
  assert.equal(await page.evaluate(() => document.body.dataset.phase), 'result', `${what}: ${d.error || 'inference failed'}`);
  const got = await page.evaluate(() => ({w: window.__input.w, h: window.__input.h, t: Array.from(window.__input.tensor, v => Math.round(v * 255))}));
  return {d, got};
}

// ---- 1. photos ------------------------------------------------------------------------------------------------------
const page = await context.newPage();
watch(page);
await page.goto(`${ORIGIN}/`);
await recordTensor(page);
for (const photo of manifest.photos) {
  const name = photo.name;
  await page.locator('#image').setInputFiles(path.join(fixtures, photo.file));
  const {d, got} = await classify(page, name);
  const [sw, sh] = photo.source_size, rotated = name.includes('exif6');
  const expected = rotated ? [sh, sw] : [sw, sh];   // after EXIF Orientation 6 the displayed size is swapped
  assert.deepEqual([got.w, got.h], expected, `${name}: the library must receive the full ${expected.join('x')} frame, got ${got.w}x${got.h}`);
  assert.deepEqual([d.captureWidth, d.captureHeight], expected, `${name}: capture size`);
  await checkDetection(page, d, expected[0], expected[1], name);
  assert.equal(d.colourProfile.startsWith('removed'), name.includes('p3'), `${name}: colour profile handling: ${d.colourProfile}`);
  const ref = fs.readFileSync(path.join(fixtures, `${name}.ref.rgb`));   // HWC RGB from Ultralytics' LetterBox
  let max = 0;
  for (let c = 0; c < 3; c++) for (let p = 0; p < SIZE * SIZE; p++) max = Math.max(max, Math.abs(got.t[c * SIZE * SIZE + p] - ref[p * 3 + c]));
  assert.equal(max, 0, `${name}: model tensor differs from Ultralytics by up to ${max} grey levels`);
  console.log(`ok  ${name.padEnd(22)} ${expected.join('x').padEnd(10)} model tensor == Ultralytics (0 grey levels), box in original coordinates; colour profile: ${d.colourProfile}`);
  await page.locator('#continue').click();
}

// ---- 2. camera -----------------------------------------------------------------------------------------------------
async function cameraCase(width, height) {
  const cam = await context.newPage();
  watch(cam);
  await cam.addInitScript(([w, h]) => {
    window.__constraints = [];
    Object.defineProperty(navigator, 'mediaDevices', {value: {getUserMedia: async constraints => {
      window.__constraints.push(JSON.parse(JSON.stringify(constraints)));
      const c = document.createElement('canvas'); c.width = w; c.height = h; const g = c.getContext('2d');
      const draw = () => {
        for (let i = 0; i < 400; i++) { g.fillStyle = `rgb(${i * 7 % 256},${i * 13 % 256},${i * 29 % 256})`; g.fillRect((i * 97) % w, (i * 53) % h, 40, 30); }
        requestAnimationFrame(draw);
      };
      draw();
      return c.captureStream(15);
    }}});
  }, [width, height]);
  await cam.goto(`${ORIGIN}/`);
  await recordTensor(cam);
  await cam.locator('#start').click();
  const {d, got} = await classify(cam, `camera ${width}x${height}`);
  const constraints = await cam.evaluate(() => window.__constraints);
  assert.equal(constraints.length, 1, 'the camera must be requested exactly once');
  assert.deepEqual(constraints[0], {audio: false, video: {facingMode: {exact: 'environment'}, width: {ideal: 1920}, height: {ideal: 1440}}},
    'the camera must be requested 4:3 (the training photos are 4:3), rear camera only');
  assert.equal(d.camera.delivered, `${width}x${height}`, `diagnostics.camera: ${JSON.stringify(d.camera)}`);
  assert.deepEqual([got.w, got.h], [width, height], 'the library must receive the complete camera frame');
  await checkDetection(cam, d, width, height, `camera ${width}x${height}`);

  // Geometry of the tensor: full width used, bars only above and below, content in between.
  const scale = SIZE / Math.max(width, height), newH = Math.round(height * scale), top = Math.round((SIZE - newH) / 2 - 0.1);
  const px = (c, x, y) => got.t[c * SIZE * SIZE + y * SIZE + x];
  const barRow = y => [...Array(SIZE).keys()].every(x => [0, 1, 2].every(c => px(c, x, y) === PAD));
  const column = x => [...Array(SIZE).keys()].filter(y => !(px(0, x, y) === PAD && px(1, x, y) === PAD && px(2, x, y) === PAD));
  for (let y = 0; y < SIZE; y++) assert.equal(barRow(y), y < top || y >= top + newH, `row ${y} of a ${width}x${height} frame: bar/content mismatch (expected content on rows ${top}..${top + newH - 1})`);
  assert(column(0).length > 0 && column(SIZE - 1).length > 0, 'no horizontal padding: the left and right edges of the frame are inside the tensor');
  console.log(`ok  camera ${width}x${height}: constraints 4:3/rear, full frame reaches the library, tensor bars ${top}+${SIZE - top - newH} px (full width used)`);
  await cam.close();
}
await cameraCase(1440, 1080);   // what a phone returns for the 4:3 request
await cameraCase(1280, 720);    // what a 16:9-only camera would still return: nothing may be cropped from it either

// ---- 3. nothing left the site ------------------------------------------------------------------------------------------
const foreign = [...new Set(requests.filter(u => new URL(u).origin !== ORIGIN))];
assert.deepEqual(foreign, [], `third-party requests from the test site: ${foreign.join(', ')}`);
assert.deepEqual(consoleErrors, [], 'console errors');
console.log(`ok  ${new Set(requests).size} requests, all to ${ORIGIN}; 0 console errors`);
await browser.close();
console.log('PASS: model input is bit-identical to Ultralytics for photos; camera request is 4:3 and uncropped');
