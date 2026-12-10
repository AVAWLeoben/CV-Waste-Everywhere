// SPDX-License-Identifier: AGPL-3.0-or-later
// Unit test for the colour-profile removal in web/app.js (the code between "// Colour profile start" and
// "// Colour profile end" is evaluated exactly as shipped; there is no second copy of it to drift).
//
//   python scripts/make_reference_fixtures.py build/fixtures
//   node scripts/colour_profile_test.mjs build/fixtures
//
// Why it exists: OpenCV (training, Ultralytics' own inference) ignores embedded colour profiles, browsers convert them.
// An iPhone photo is tagged Display-P3, so without this the model would see different numbers than it was trained on.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {fileURLToPath} from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const dir = path.resolve(process.argv[2] || 'build/fixtures');
const app = fs.readFileSync(path.join(here, '../web/app.js'), 'utf8');
const start = '// Colour profile start', end = '// Colour profile end';
assert.equal(app.split(start).length, 2, 'web/app.js must contain the "Colour profile start" marker exactly once');
assert.equal(app.split(end).length, 2, 'web/app.js must contain the "Colour profile end" marker exactly once');
const block = app.slice(app.indexOf(start), app.indexOf(end) + end.length);
const {stripColorProfile} = vm.runInThisContext(`${block}\n;({stripColorProfile})`);
assert.equal(typeof stripColorProfile, 'function');

const find = (hay, needle) => Buffer.from(hay).indexOf(needle);
const icc = fs.readFileSync(path.join(here, 'fixtures/display-p3.icc'));
const read = name => new Uint8Array(fs.readFileSync(path.join(dir, name)));

const p3 = read('photo-p3-exif6.jpg'), stripped = stripColorProfile(p3);
assert(stripped, 'JPEG with an ICC profile must be stripped');
assert(find(p3, 'ICC_PROFILE') > 0, 'the fixture must contain a profile');
assert.equal(find(stripped, 'ICC_PROFILE'), -1, 'ICC_PROFILE marker still present');
assert(find(stripped, 'Exif\0\0') > 0, 'EXIF (orientation) must be kept');
assert.equal(p3.length - stripped.length, icc.length + 18, 'only the ICC segment (profile + 18 bytes of header) is removed');
const sos = bytes => Buffer.from(bytes).indexOf(Buffer.from([0xFF, 0xDA]));
assert.deepEqual(Buffer.from(p3.subarray(sos(p3))), Buffer.from(stripped.subarray(sos(stripped))), 'scan data must be untouched');

assert.equal(stripColorProfile(read('photo-landscape.jpg')), null, 'JPEG without a profile: nothing to do');
assert.equal(stripColorProfile(read('photo-24mp-exif6.jpg')), null, '24 MP JPEG without a profile: nothing to do');

const png = read('photo-p3-png.png'), plain = stripColorProfile(png);
assert(plain && find(png, 'iCCP') > 0 && find(plain, 'iCCP') === -1 && find(plain, 'IDAT') > 0, 'PNG iCCP must be removed, pixel data kept');

assert.equal(stripColorProfile(png.subarray(0, 100)), null, 'truncated PNG is left alone');
assert.equal(stripColorProfile(p3.subarray(0, 600)), null, 'JPEG cut inside its header is left alone');
assert(stripColorProfile(p3.subarray(0, 5000)), 'a JPEG that merely lacks its tail still gets its profile removed (lenient on purpose)');
assert.equal(stripColorProfile(new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13])), null, 'unknown format is left alone');
assert.equal(stripColorProfile(new Uint8Array(0)), null, 'empty input is left alone');

console.log('ok  colour-profile removal: JPEG + PNG stripped, EXIF and scan data intact, no-ops and malformed input left alone');
