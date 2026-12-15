"""The 3D Body tab's anatomy model (owner 2026-12-14: "you should have used the exact same 3D model as aysenur's").

Biomedical Buddy (aysenurerdemtr/biomedical-buddy) shows the Human Atlas model. Its model files are byte for byte the
files of the original release, so they are taken from there, not from Biomedical Buddy (which has no licence):

- Human Atlas, github.com/ashemag/human-atlas @ 1c38bf3 (2026-09-06), MIT License, (c) 2026 ashemag (Ashe Magalhaes).
  The viewer in v2/body3d.js is a port of its app/scene.tsx (see v2/vendor/HUMAN_ATLAS_LICENSE).
- Its geometry: BodyParts3D 4.0, (c) The Database Center for Life Science, CC BY 4.0 (Mitsuhashi et al. 2009,
  doi:10.1093/nar/gkn613), 2,234 meshes simplified by Human Atlas (0.2% error per structure), 15 systems.

The 16 files (34 MB) are downloaded once on first use, each checked against a pinned SHA-256, kept on the volume and
served to the browser from /api/v3/body3d/model/<file>.

REGIONS says which structures of that model each pipeline result lights (body_map.py says which result goes to which
region). A region is a list of named anatomical concepts of the model (FMA names); structures are claimed in the order
of REGIONS, so a gyrus listed before its lobe is drawn as its own region and left out of the lobe.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import urllib.request
from pathlib import Path

COMMIT = '1c38bf35c254a891200d3cedecfd57abebe83d8d'
SOURCE = f'https://raw.githubusercontent.com/ashemag/human-atlas/{COMMIT}/'
FILES = {   # served name: (path in the repository, sha256, bytes), checked 2026-12-14
    'atlas.json': ('public/models/atlas.json', 'c359f4bcd2cba90b7411d66d5e9fc04dc81294d46cd5c1e8b212c824f2e5bbee', 1335285),
    'body-0.bin.gz': ('public/models/body-0.bin.gz', '9dcd239ed44bf5b28cad64d2dc5c02a475570ee5706051f383c7c68d6fbc8b1c', 2257262),
    'body-1.bin.gz': ('public/models/body-1.bin.gz', '0382260e39b6b294f52a77f1d28b5d2493b93bfd665f6d1fd01926ef27473a40', 2299850),
    'body-2.bin.gz': ('public/models/body-2.bin.gz', '603773ea025f556e520ac79cd84f07bede9035d786e196a0e6ed2ca73bb15301', 2312911),
    'body-3.bin.gz': ('public/models/body-3.bin.gz', '3d7bccd225de90ba4aef4e33f08b6430dc58c929f8dc250217f6fbe2f11e7d53', 2079806),
    'body-4.bin.gz': ('public/models/body-4.bin.gz', '01be154bea1460e7b6c02729640e40824aa926e4ec5cd76cca2a922694fa9a30', 2075177),
    'body-5.bin.gz': ('public/models/body-5.bin.gz', 'a1810356e610ad38170c440e5c4fd4e99434152ab76c743616098e1f4ac71624', 2176648),
    'body-6.bin.gz': ('public/models/body-6.bin.gz', 'd4ef94ced66b8b61cf640b5b3c206b63bf7cd6c8af9823f8674117d025d0f1bf', 2378951),
    'body-7.bin.gz': ('public/models/body-7.bin.gz', '5efdc3ed4d57335f2631a8563ca810d94e9aa70a9081ca55ce41c912be97c3d4', 2385857),
    'body-8.bin.gz': ('public/models/body-8.bin.gz', '4a8c163c3d4029125c551d9299d96aec511c8269ed33c3109f4461ae658c0622', 2382534),
    'body-9.bin.gz': ('public/models/body-9.bin.gz', '1babeeb1464594a4e6d4689d2d73338d3e3b38fecb8a2f406820308950935e37', 2259266),
    'body-10.bin.gz': ('public/models/body-10.bin.gz', '24d533fa1da7b52583fd6912722b47130ebff1f505449dee276df0b7107aa5aa', 2249282),
    'body-11.bin.gz': ('public/models/body-11.bin.gz', 'be228aec4eaae7f9ad1b8eb461ed06d6c8e813e9fe64ff894ba48409f25ff878', 2319620),
    'body-12.bin.gz': ('public/models/body-12.bin.gz', '80eefe006f2372bc79d8ca2388b4f2785a14bff2621d99f4a7b422d63f9eb556', 2268977),
    'body-13.bin.gz': ('public/models/body-13.bin.gz', '37fd7a4cd62fb6031eb300a4b947c80c7b00d2751d78ff464147fb444e1a0307', 2165080),
    'body-14.bin.gz': ('public/models/body-14.bin.gz', '3968d6e0a1d14f8c39e5ffb1f618c72023f429c41592f6793f0030e60ab3d8b6', 1344908),
}
ATTRIBUTION = ('3D model: Human Atlas (github.com/ashemag/human-atlas), MIT License, © 2026 ashemag (Ashe Magalhaes), '
               'the same model as Biomedical Buddy. Anatomy: BodyParts3D 4.0, © The Database Center for Life Science, '
               'CC BY 4.0 (Mitsuhashi et al. 2009, doi:10.1093/nar/gkn613), simplified by Human Atlas. One adult male '
               'reference body, not the athlete.')

# (key, label, group, [concept names; {s} = left/right], systems kept or None). Keys are the ones body_map.py uses.
_SIDED = [
    # brain: gyri before lobes
    ('hippocampus_{s}', '{S} hippocampus', 'brain', ['{s} hippocampus'], None),
    ('precentral_{s}', '{S} precentral gyrus (movement)', 'brain', ['{s} precentral gyrus'], None),
    ('postcentral_{s}', '{S} postcentral gyrus (touch and body sense)', 'brain', ['{s} postcentral gyrus'], None),
    ('limbic_{s}', '{S} cingulate gyrus', 'brain', ['{s} cingulate gyrus'], None),
    ('insula_{s}', '{S} insula', 'brain', ['{s} insula'], None),
    ('frontal_{s}', '{S} frontal lobe', 'brain', ['{s} frontal lobe'], {'nervous'}),
    ('parietal_{s}', '{S} parietal lobe', 'brain', ['{s} parietal lobe'], {'nervous'}),
    ('temporal_{s}', '{S} temporal lobe', 'brain', ['{s} temporal lobe'], {'nervous'}),
    ('occipital_{s}', '{S} occipital lobe', 'brain', ['{s} occipital lobe'], {'nervous'}),
    # thigh muscles
    ('quads_{s}', '{S} quadriceps (rectus femoris and vasti)', 'muscle',
     ['{s} rectus femoris', '{s} vastus lateralis', '{s} vastus medialis', '{s} vastus intermedius'], None),
    ('hams_{s}', '{S} hamstrings', 'muscle',
     ['long head of {s} biceps femoris', 'short head of {s} biceps femoris', '{s} semitendinosus', '{s} semimembranosus'], None),
    ('adductors_{s}', '{S} adductors', 'muscle',
     ['{s} adductor longus', '{s} adductor brevis', '{s} adductor magnus', '{s} gracilis'], None),
    # limbs
    ('leg_{s}', '{S} lower leg (calf and shin muscles, tibia, fibula)', 'limb',
     ['medial head of {s} gastrocnemius', 'lateral head of {s} gastrocnemius', '{s} soleus', '{s} tibialis anterior',
      '{s} tibia', '{s} fibula'], None),
    ('knee_{s}', '{S} knee (patella)', 'joint', ['{s} patella'], None),
    ('femur_{s}', '{S} femur', 'bone', ['{s} femur'], None),
    ('hip_{s}', '{S} hip (hip bone and gluteal muscles)', 'joint',
     ['{s} hip bone', '{s} gluteus maximus', '{s} gluteus medius'], None),
    ('foot_{s}', '{S} ankle and foot', 'joint', ['{s} foot'], None),
    ('hand_{s}', '{S} hand and wrist', 'limb', ['{s} hand'], None),
    ('forearm_{s}', '{S} forearm', 'limb', ['{s} radius', '{s} ulna', '{s} brachioradialis'], None),
    ('arm_{s}', '{S} upper arm and shoulder (biceps, triceps, deltoid, humerus)', 'limb',
     ['long head of {s} biceps brachii', 'short head of {s} biceps brachii', 'long head of {s} triceps brachii',
      'medial head of {s} triceps brachii', 'lateral head of {s} triceps brachii', 'clavicular part of {s} deltoid',
      'acromial part of {s} deltoid', 'spinal part of {s} deltoid', '{s} humerus'], None),
    ('chest_{s}', '{S} pectoralis major', 'muscle', ['{s} pectoralis major'], None),
    # organs
    ('lung_{s}', '{S} lung', 'organ', ['{s} lung'], {'respiratory'}),
    ('kidney_{s}', '{S} kidney', 'organ', ['{s} kidney'], None),
    ('adrenal_{s}', '{S} adrenal gland', 'organ', ['{s} adrenal gland'], None),
]
_MID = [
    ('cerebellum', 'Cerebellum', 'brain', ['cerebellum'], {'nervous'}),
    ('brainstem', 'Brain stem', 'brain', ['brainstem'], {'nervous'}),
    ('heart', 'Heart', 'organ', ['heart'], {'cardiac', 'muscular'}),
    ('diaphragm', 'Diaphragm (breathing muscle)', 'organ', ['diaphragm'], None),
    ('liver', 'Liver', 'organ', ['liver'], {'digestive'}),
    ('stomach', 'Stomach', 'organ', ['stomach'], None),
    ('blood', 'Blood (aorta and great veins)', 'organ', ['aorta', 'superior vena cava', 'inferior vena cava'], None),
    ('spine', 'Spine (trunk posture)', 'bone', ['vertebral column'], {'skeletal'}),
    ('skin', 'Whole body (skin)', 'skin', ['skin'], None),
    # organs a blood marker may be related to (owner 2026-12-14 03:59Z); no pipeline result is placed on them directly
    ('hpa', 'Hypothalamus and pituitary gland', 'organ', ['hypothalamus', 'pituitary gland'], None),
    ('spleen', 'Spleen', 'organ', ['spleen'], None),
    ('testes', 'Testes', 'organ', ['left testis', 'right testis'], None),
    ('sternum', 'Sternum (breastbone: red bone marrow)', 'bone', ['sternum'], {'skeletal'}),
]


def _expand(entries):
    out = []
    for key, label, group, names, systems in entries:
        if '{s}' not in key:
            out.append((key, label, group, names, systems))
            continue
        for s, S in (('left', 'Left'), ('right', 'Right')):
            out.append((key.format(s=s[0]), label.format(S=S), group, [n.format(s=s) for n in names], systems))
    return out


REGIONS = _expand(_SIDED[:9]) + _MID[:2] + _expand(_SIDED[9:]) + _MID[2:]


def regions() -> dict[str, tuple[str, str]]:
    """key -> (label, group), in drawing order."""
    return {k: (label, group) for k, label, group, _n, _s in REGIONS}


def resolve(atlas: dict) -> tuple[dict[str, list[int]], list[str]]:
    """Region key -> indices of the model's parts (atlas['parts'] order), and the concept names not found."""
    concepts = {c['name'].lower(): c['elements'] for c in atlas['concepts']}
    index = {p['id']: i for i, p in enumerate(atlas['parts'])}
    claimed: set[int] = set()
    out, missing = {}, []
    for key, _label, _group, names, systems in REGIONS:
        got = []
        for n in names:
            els = concepts.get(n.lower())
            if els is None:
                missing.append(n)
                continue
            for e in els:
                i = index.get(e)
                if i is None or i in claimed or (systems and atlas['parts'][i]['system'] not in systems):
                    continue
                claimed.add(i); got.append(i)
        if got:
            out[key] = sorted(got)
    return out, missing


# ------------------------------------------------------------------ download, cache and serve
MODEL_DIR: Path | None = None
_LOCK = threading.Lock()
_STATE = {'building': False, 'error': None}
_RESOLVED: dict = {}


def model_dir() -> Path:
    base = MODEL_DIR or Path(os.environ.get('NEUROBUDDY_DATA_DIR', '.')) / 'atlas' / 'models'
    d = base / 'human_atlas' / COMMIT[:7]
    d.mkdir(parents=True, exist_ok=True)
    return d


def path(name: str) -> Path:
    if name not in FILES:
        raise KeyError(name)
    return model_dir() / name


def _ok(p: Path, sha: str, size: int) -> bool:
    if not p.is_file() or p.stat().st_size != size:
        return False
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest() == sha


def _download(name: str) -> None:
    repo_path, sha, size = FILES[name]
    p = path(name)
    if p.is_file() and p.stat().st_size == size:
        return
    tmp = p.with_suffix(p.suffix + '.tmp')
    req = urllib.request.Request(SOURCE + repo_path, headers={'User-Agent': 'AtlasBody3D/1.0'})
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, 'wb') as out:
        while chunk := r.read(1 << 20):
            out.write(chunk)
    if not _ok(tmp, sha, size):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f'{name} did not match its pinned SHA-256; it was not used.')
    tmp.replace(p)


def ready() -> bool:
    return all(path(n).is_file() and path(n).stat().st_size == FILES[n][2] for n in FILES)


def status() -> dict:
    have = sum(FILES[n][2] for n in FILES if path(n).is_file() and path(n).stat().st_size == FILES[n][2])
    total = sum(v[2] for v in FILES.values())
    return {'ready': ready(), 'building': _STATE['building'], 'error': _STATE['error'], 'attribution': ATTRIBUTION,
            'download_mb': round(total / 1e6), 'progress': round(100 * have / total)}


def ensure_started() -> dict:
    if ready():
        return status()
    with _LOCK:
        if not _STATE['building'] and not ready():
            _STATE['building'] = True
            _STATE['error'] = None

            def run():
                try:
                    for name in FILES:
                        _download(name)
                except Exception as exc:   # shown to the coach in place of the body
                    _STATE['error'] = f'The 3D body model could not be downloaded: {exc}'
                finally:
                    _STATE['building'] = False
            threading.Thread(target=run, name='human-atlas-download', daemon=True).start()
    return status()


def region_parts() -> dict:
    """Resolved regions of the downloaded model (cached): {'parts': key -> [part index], 'missing': [...]}."""
    if not ready():
        return {'parts': {}, 'missing': []}
    if not _RESOLVED:
        atlas = json.loads(path('atlas.json').read_text(encoding='utf-8'))
        parts, missing = resolve(atlas)
        _RESOLVED.update(parts=parts, missing=missing)
    return dict(_RESOLVED)
