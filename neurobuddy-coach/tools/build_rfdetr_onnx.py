"""Makes the file of the main body tracker (backend/atlas/pose_rfdetr.py) from Roboflow's published RF-DETR Keypoint weights (Apache-2.0).

Runs once on a work machine, never on the server: it needs PyTorch, the server needs only ONNX Runtime.

    python -m venv v && v/bin/pip install rfdetr==1.14.1 onnx==1.24.0 onnxscript==0.7.2 onnxruntime==1.32.0
    v/bin/python tools/build_rfdetr_onnx.py OUTPUT_FOLDER

Put the file it writes into the model folder of the server: ATLAS_POSE_MODEL_DIR, or models/ beside backend/ when the code is packed for the preview.
Other versions of PyTorch can write another file with the same content. The Atlas opens only the file with the SHA-256 in pose_rfdetr.py, so after a
rebuild that gives another number, check the new file on pictures before changing it there.
"""
import hashlib
import sys
import tempfile
import urllib.request
from pathlib import Path

WEIGHTS = 'https://storage.googleapis.com/rfdetr/rf-detr-keypoint-preview-xlarge.pth'
WEIGHTS_MD5 = '6de511943ee85a547d4c5cb527daf0eb'            # as published in rfdetr/assets/model_weights.py
SIDE = 384


def main(folder: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from rfdetr import RFDETRKeypointPreview
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        weights = Path(tmp) / 'rf-detr-keypoint-preview-xlarge.pth'
        urllib.request.urlretrieve(WEIGHTS, weights)
        if hashlib.md5(weights.read_bytes()).hexdigest() != WEIGHTS_MD5:
            sys.exit('The weights are not the published ones; nothing was made.')
        model = RFDETRKeypointPreview(pretrain_weights=str(weights), device='cpu', resolution=SIDE)     # rfdetr reads tensors only, no pickled code
        whole = model.export(output_dir=tmp, shape=(SIDE, SIDE), verbose=False)
        out = folder / f'rfdetr_keypoint_preview_{SIDE}_int8.onnx'
        quantize_dynamic(str(whole), str(out), op_types_to_quantize=['MatMul'], weight_type=QuantType.QInt8, per_channel=True)
    print(out, hashlib.sha256(out.read_bytes()).hexdigest())


if __name__ == '__main__':
    main(Path(sys.argv[1]))
