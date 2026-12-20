"""SYNTHETIC CT phantom for the P07 CT body scan import (ANAT-004). Not anatomy: box-shaped "organs" in a made-up image,
so reading, volumes, the scan-edge rule, attenuation and the display shapes have known answers.

    python scripts/make_ct_fixture.py   ->  backend/atlas/fixtures/ct_scan/synthetic_ct.nii.gz + synthetic_segmentations.zip
"""
import io
import sys
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.atlas.ct_scan import write_nifti  # noqa: E402

SHAPE, ZOOMS = (64, 64, 48), (3.0, 3.0, 3.0)
# name: (x0, x1, y0, y1, z0, z1, HU); voxel counts are the known answers (27 mm3 per voxel)
BOXES = {'liver': (10, 30, 20, 40, 10, 30, 55),          # 20*20*20 = 8000 voxels = 216 mL
         'spleen': (40, 50, 20, 30, 15, 25, 45),         # 10*10*10 = 1000 voxels = 27 mL
         'kidney_left': (40, 46, 34, 40, 5, 15, 30),     # 6*6*10 = 360 voxels = 9.72 mL
         'kidney_right': (12, 18, 44, 50, 5, 15, 30),    # 360 voxels = 9.72 mL
         'vertebrae_L1': (28, 36, 50, 58, 0, 6, 300)}    # touches the scan edge (z = 0): no volume


def build():
    ct = np.full(SHAPE, -1000, np.int16)
    ct[4:60, 4:60, :] = 20                                # "soft tissue"
    masks = {}
    for name, (x0, x1, y0, y1, z0, z1, hu) in BOXES.items():
        m = np.zeros(SHAPE, np.uint8)
        m[x0:x1, y0:y1, z0:z1] = 1
        ct[m > 0] = hu
        masks[name] = m
    return ct, masks


def main():
    out = ROOT / 'backend' / 'atlas' / 'fixtures' / 'ct_scan'
    out.mkdir(parents=True, exist_ok=True)
    ct, masks = build()
    (out / 'synthetic_ct.nii.gz').write_bytes(write_nifti(ct, ZOOMS))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('segmentations/SYNTHETIC_README.txt', 'SYNTHETIC phantom masks, not anatomy. Made by scripts/make_ct_fixture.py.\n')
        for name, m in masks.items():
            z.writestr(f'segmentations/{name}.nii.gz', write_nifti(m, ZOOMS))
    (out / 'synthetic_segmentations.zip').write_bytes(buf.getvalue())


if __name__ == '__main__':
    main()
