# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build a tiny VALID end-to-end YOLO-style .tflite (NCHW in, [1,1,6] out) + Ultralytics metadata zip.

Test fixture only: it lets the real LiteRT.js runtime and the real app run in CI/headless
browsers without shipping the user's trained weights. Output = one fixed box (conf .9, cls 0),
but the graph really consumes the input tensor so the runtime must execute it.
The box is [160,200,480,440] in 640x640 input pixels, so tests can check that it comes back in ORIGINAL photo coordinates.
"""
import io, json, sys, zipfile
import numpy as np
import flatbuffers
from ai_edge_litert import schema_py_generated as S

def build(names, imgsz=640):
    m = S.ModelT(); m.version = 3; m.description = 'synthetic-yolo-fixture'; m.buffers = []; m.operatorCodes = []
    def buf(arr=None):
        b = S.BufferT()
        if arr is not None: b.data = np.frombuffer(np.ascontiguousarray(arr).tobytes(), dtype=np.uint8)
        m.buffers.append(b); return len(m.buffers) - 1
    buf()  # sentinel buffer 0
    g = S.SubGraphT(); g.name = b'main'; g.tensors = []
    def tensor(name, shape, dtype=S.TensorType.FLOAT32, data=None):
        t = S.TensorT(); t.name = name.encode(); t.shape = list(shape); t.shapeSignature = list(shape)
        t.type = dtype; t.hasRank = True; t.buffer = buf(data) if data is not None else 0
        g.tensors.append(t); return len(g.tensors) - 1
    i_img   = tensor('images', [1, 3, imgsz, imgsz])
    i_begin = tensor('begin', [4], S.TensorType.INT32, np.array([0,0,0,0], np.int32))
    i_size  = tensor('size',  [4], S.TensorType.INT32, np.array([1,1,1,1], np.int32))
    i_px    = tensor('px', [1,1,1,1])
    i_zero  = tensor('zero', [1,1,1,1], data=np.zeros((1,1,1,1), np.float32))
    i_px0   = tensor('px0', [1,1,1,1])
    i_shape = tensor('shape', [3], S.TensorType.INT32, np.array([1,1,1], np.int32))
    i_px3   = tensor('px3', [1,1,1])
    det = np.array([[[160.0, 200.0, 480.0, 440.0, 0.90, 0.0]]], np.float32)   # xyxy in 640x640 input pixels, inside the picture area of 4:3 and 16:9 frames
    i_det   = tensor('det', [1,1,6], data=det)
    i_out   = tensor('output0', [1,1,6])
    codes = []
    def opcode(b):
        c = S.OperatorCodeT(); c.builtinCode = b; c.deprecatedBuiltinCode = min(b, 127); c.version = 1
        m.operatorCodes.append(c); return len(m.operatorCodes) - 1
    m.operatorCodes = []
    o_slice, o_mul, o_reshape, o_add = (opcode(S.BuiltinOperator.SLICE), opcode(S.BuiltinOperator.MUL),
                                         opcode(S.BuiltinOperator.RESHAPE), opcode(S.BuiltinOperator.ADD))
    def op(code, ins, outs, opts_type=None, opts=None):
        o = S.OperatorT(); o.opcodeIndex = code; o.inputs = ins; o.outputs = outs
        if opts_type is not None: o.builtinOptionsType = opts_type; o.builtinOptions = opts
        return o
    mo = S.MulOptionsT(); mo.fusedActivationFunction = S.ActivationFunctionType.NONE
    ro = S.ReshapeOptionsT(); ro.newShape = [1,1,1]
    ao = S.AddOptionsT(); ao.fusedActivationFunction = S.ActivationFunctionType.NONE
    g.operators = [
        op(o_slice,  [i_img, i_begin, i_size], [i_px], S.BuiltinOptions.SliceOptions, S.SliceOptionsT()),
        op(o_mul,    [i_px, i_zero], [i_px0], S.BuiltinOptions.MulOptions, mo),
        op(o_reshape,[i_px0, i_shape], [i_px3], S.BuiltinOptions.ReshapeOptions, ro),
        op(o_add,    [i_px3, i_det], [i_out], S.BuiltinOptions.AddOptions, ao),
    ]
    g.inputs = [i_img]; g.outputs = [i_out]
    m.subgraphs = [g]
    b = flatbuffers.Builder(1024); b.Finish(m.Pack(b), file_identifier=b'TFL3')
    meta = {'description': 'synthetic', 'author': 'test', 'date': '2026-12-10', 'version': '8.4.231',
            'task': 'detect', 'batch': 1, 'imgsz': [imgsz, imgsz], 'stride': 32, 'end2end': True,
            'names': {str(i): n for i, n in enumerate(names)}, 'args': {'batch': 1, 'half': False}}
    out = io.BytesIO(bytes(b.Output()))
    with zipfile.ZipFile(out, 'a', zipfile.ZIP_DEFLATED) as z: z.writestr('metadata.json', json.dumps(meta))
    return out.getvalue()

if __name__ == '__main__':
    dest = sys.argv[1]; classes = ['object']
    if len(sys.argv) > 2:
        raw = json.load(open(sys.argv[2]))
        # a plain list of names, or the app's web/config.json ({"classes": [{"prompt": ...}, ...]})
        classes = [c['prompt'] if isinstance(c, dict) else c for c in (raw['classes'] if isinstance(raw, dict) else raw)]
    open(dest, 'wb').write(build(classes)); print('wrote', dest, 'with', len(classes), 'classes')
