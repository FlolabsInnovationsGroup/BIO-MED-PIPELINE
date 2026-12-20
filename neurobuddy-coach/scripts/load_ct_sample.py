"""Fill the SAMPLE athlete body slot (backend/atlas/ct_sample.py) from a public, already-traced CT scan.

Use it only after the owner has approved the scan. Nothing is downloaded: give the files you already have.

    python scripts/load_ct_sample.py --masks segmentations.zip [--scan ct.nii.gz] \
        --dataset "..." --case-id "..." --url https://... --licence CC-BY-4.0 \
        --attribution "..." --approved-by "..." [--contrast none|iv|unknown] [--storage DIR] [--synthetic]

--masks is TotalSegmentator's output (a .zip or a folder of <structure>.nii.gz). --storage defaults to
$NEUROBUDDY_DATA_DIR/atlas (the Atlas data folder). The licence must be one of ct_sample.ALLOWED_LICENCES.
"""
import argparse
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.atlas import anat, ct_sample, ct_scan  # noqa: E402


def read_masks(path: Path) -> dict[str, bytes]:
    known = set(anat.label_map()['rows'])
    if path.is_dir():
        return {ct_scan._label_of(p.name): p.read_bytes() for p in path.glob('*.nii*') if ct_scan._label_of(p.name) in known}
    with zipfile.ZipFile(path) as z:
        return {ct_scan._label_of(i.filename): z.read(i) for i in z.infolist() if ct_scan._label_of(i.filename) in known}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--masks', required=True, type=Path)
    ap.add_argument('--scan', type=Path)
    for k in ('dataset', 'case-id', 'url', 'licence', 'attribution', 'approved-by'):
        ap.add_argument(f'--{k}', required=True)
    ap.add_argument('--contrast', default='unknown', choices=('none', 'iv', 'unknown'))
    ap.add_argument('--storage', type=Path,
                    default=Path(os.environ.get('NEUROBUDDY_DATA_DIR', ROOT / 'data')) / 'atlas')
    ap.add_argument('--synthetic', action='store_true', help='the scan is a made-up test image (marked SYNTHETIC)')
    a = ap.parse_args(argv)
    masks = read_masks(a.masks)
    if not masks:
        sys.exit('No TotalSegmentator structure found in --masks.')
    scan = ct_scan.read_nifti(a.scan.read_bytes(), 'Scan') if a.scan else None
    prov = {'dataset': a.dataset, 'case_id': a.case_id, 'url': a.url, 'licence': a.licence,
            'attribution': a.attribution, 'approved_by': a.approved_by, 'contrast': a.contrast}
    try:
        st = ct_sample.put(a.storage, masks, scan, prov, synthetic=a.synthetic)
    except ValueError as e:
        sys.exit(f'Refused: {e}')
    print(f'Sample body ready: {len(st["structures"])} structures in {ct_sample.sample_dir(a.storage)}')


if __name__ == '__main__':
    main()
