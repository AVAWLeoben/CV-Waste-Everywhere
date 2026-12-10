# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build a throw-away copy of the site that can run the REAL app + REAL runtime against a SYNTHETIC model, offline.

Used only by CI (scripts/model_input_e2e_test.mjs). It never touches the deployed site:
  * the pinned packages from web/index.html's import map are installed from npm at exactly those versions
    and served from ./vendor/ (the browser test blocks every request that leaves its fake origin);
  * the app code (web/app.js, web/index.html, web/style.css, web/config.json) is copied byte for byte, except that
    - the import map points at ./vendor/... instead of esm.sh,
    - LITERT_WASM points at the vendored wasm folder instead of jsdelivr;
  * models/ gets the synthetic .tflite and a manifest shaped like the real one.

    python scripts/build_e2e_site.py build/e2e-site build/fixtures/synthetic.tflite
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'web'

# package -> vendor folder prefix, files the app needs, folders the app needs (relative to the package root)
PACKAGES = {
    '@ultralytics/yolo': ('ultralytics-yolo', ['package.json', 'LICENSE', 'dist/index.js', 'pkg/ultralytics_inference_web.js',
                                               'pkg/ultralytics_inference_web_bg.wasm'], ['pkg/snippets']),
    '@litertjs/core': ('litertjs-core', ['package.json', 'dist/index.js'], ['wasm']),
    '@litertjs/wasm-utils': ('litertjs-wasm-utils', ['package.json', 'dist/index.js'], []),
}


def fail(message):
    sys.exit(f'build_e2e_site: {message}')


def pinned_versions():
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    found = re.search(r'<script type="importmap">([\s\S]*?)</script>', html)
    if not found:
        fail('no import map in web/index.html')
    imports = json.loads(found.group(1))['imports']
    versions = {}
    for name in PACKAGES:
        url = imports.get(name, '')
        m = re.fullmatch(r'https://esm\.sh/' + re.escape(name) + r'@(\d+\.\d+\.\d+)', url)
        if not m:
            fail(f'import map entry for {name} is "{url}": expected an exact https://esm.sh/{name}@X.Y.Z pin')
        versions[name] = m.group(1)
    extra = set(imports) - set(PACKAGES)
    if extra:
        fail(f'import map has entries this script does not know: {sorted(extra)}')
    return versions


def install_runtime(versions, runtime_dir):
    shutil.rmtree(runtime_dir, ignore_errors=True)
    runtime_dir.mkdir(parents=True)
    (runtime_dir / 'package.json').write_text('{"private": true}\n')
    specs = [f'{name}@{version}' for name, version in versions.items()]
    subprocess.run(['npm', 'install', '--no-save', '--no-package-lock', '--ignore-scripts', '--no-audit', '--no-fund',
                    '--prefix', str(runtime_dir), *specs], check=True)
    for name, version in versions.items():
        installed = json.loads((runtime_dir / 'node_modules' / name / 'package.json').read_text())['version']
        if installed != version:
            fail(f'{name}: installed {installed}, pinned {version}')


def copy_package(name, version, runtime_dir, vendor_dir):
    prefix, files, trees = PACKAGES[name]
    src = runtime_dir / 'node_modules' / name
    out = vendor_dir / f'{prefix}-{version}'
    wanted = list(files)
    for tree in trees:
        wanted += [str(p.relative_to(src)) for p in (src / tree).rglob('*') if p.is_file()]
    for rel in wanted:
        if not (src / rel).exists():
            if rel == 'LICENSE':
                continue
            fail(f'{name}@{version} no longer ships {rel}')
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, out / rel)
    return out


def main(out, model):
    out = Path(out).resolve()
    model = Path(model).resolve()
    versions = pinned_versions()
    # The wasm folder app.js asks for must be the one of the pinned @litertjs/core.
    app = (WEB / 'app.js').read_text(encoding='utf-8')
    wasm = re.search(r"const LITERT_WASM='https://cdn\.jsdelivr\.net/npm/@litertjs/core@(\d+\.\d+\.\d+)/wasm/';", app)
    if not wasm:
        fail('web/app.js has no pinned LITERT_WASM line')
    if wasm.group(1) != versions['@litertjs/core']:
        fail(f'LITERT_WASM is core@{wasm.group(1)} but the import map pins core@{versions["@litertjs/core"]}')

    runtime_dir = out.parent / (out.name + '-runtime')
    install_runtime(versions, runtime_dir)
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(WEB, out, ignore=shutil.ignore_patterns('vendor', 'models'))
    dirs = {name: copy_package(name, versions[name], runtime_dir, out / 'vendor') for name in PACKAGES}
    shutil.rmtree(runtime_dir, ignore_errors=True)

    html = (out / 'index.html').read_text(encoding='utf-8')
    for name, version in versions.items():
        html, n = re.subn(re.escape(f'https://esm.sh/{name}@{version}'),
                          f'./vendor/{PACKAGES[name][0]}-{version}/dist/index.js', html)
        if n != 1:
            fail(f'could not rewrite the import map entry for {name}')
    (out / 'index.html').write_text(html, encoding='utf-8')

    wasm_dir = f'./vendor/litertjs-core-{versions["@litertjs/core"]}/wasm/'
    patched, n = re.subn(r"const LITERT_WASM='https://cdn\.jsdelivr\.net/npm/@litertjs/core@[\d.]+/wasm/';",
                         f"const LITERT_WASM=new URL('{wasm_dir}',document.baseURI).href;", app)
    if n != 1:
        fail('could not rewrite LITERT_WASM')
    (out / 'app.js').write_text(patched, encoding='utf-8')

    config = json.loads((WEB / 'config.json').read_text(encoding='utf-8'))
    (out / 'models').mkdir()
    shutil.copy(model, out / 'models' / 'waste_640.tflite')
    manifest = {
        'file': 'waste_640.tflite', 'mode': 'trained', 'pipeline': 'classroom', 'inputSize': 640,
        'model': 'waste_yolo11s_HPT.pt', 'architecture': 'yolo11s', 'end2end': True, 'outputLayout': 'xyxy-score-class',
        'prompts': [c['prompt'] for c in config['classes']],
        'sha256': hashlib.sha256(model.read_bytes()).hexdigest(), 'build': 'e2e-test',
    }
    (out / 'models' / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'e2e site: {out}  (runtime {", ".join(f"{n}@{v}" for n, v in versions.items())}; synthetic model)')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
