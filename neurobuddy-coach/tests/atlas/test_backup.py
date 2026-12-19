"""Encrypted off-volume backups (security plan item 3, 2026-12-19). SYNTHETIC data only; the bucket is faked in memory."""
import base64
import datetime as dt
import importlib
import io
import re
import sys
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from backend.atlas import backup

KEY = base64.urlsafe_b64encode(b'k' * 32).decode()


# ---------------------------------------------------------------- SigV4 known answer (AWS documentation example)
class _Capture:
    def __init__(self):
        self.req = None

    def __call__(self, req, timeout=None):
        self.req = req

        class R:
            headers = {}

            def read(self):
                return b''

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return R()


def test_sigv4_matches_the_aws_documented_example():
    """AWS S3 'Signature Calculations for the Authorization Header' GET Object example: the published signature is
    f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41."""
    cap = _Capture()
    s3 = backup.S3({'endpoint': 'https://s3.amazonaws.com', 'bucket': 'examplebucket', 'region': 'us-east-1',
                    'access_key': 'AKIAIOSFODNN7EXAMPLE', 'secret_key': 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY',
                    'path_style': False}, opener=cap)
    s3.now = lambda: dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc)
    s3.request('GET', 'test.txt', headers={'Range': 'bytes=0-9'})
    auth = cap.req.get_header('Authorization')
    assert auth == ('AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, '
                    'SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, '
                    'Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41')
    assert cap.req.full_url == 'https://examplebucket.s3.amazonaws.com/test.txt'


# ---------------------------------------------------------------- stream encryption
def _enc(data: bytes, key=b'k' * 32) -> bytes:
    out = bytearray()
    w = backup.EncryptingWriter(key, out.extend)
    for i in range(0, len(data), 1_000_003):
        w.write(data[i:i + 1_000_003])
    w.finish()
    return bytes(out)


@pytest.mark.parametrize('size', [0, 1, backup.CHUNK, backup.CHUNK + 1, 3 * backup.CHUNK + 17])
def test_encrypt_decrypt_round_trip(size):
    data = bytes((i * 7) % 251 for i in range(size))
    blob = _enc(data)
    assert data[:64] not in blob[32:] or size < 64
    dst = io.BytesIO()
    assert backup.decrypt_stream(b'k' * 32, io.BytesIO(blob), dst) == size
    assert dst.getvalue() == data


def test_wrong_key_cut_off_and_reordered_chunks_fail():
    data = bytes(range(256)) * (backup.CHUNK // 128)          # 2 chunks + a last one
    blob = _enc(data)
    with pytest.raises(backup.BackupError, match='wrong ATLAS_BACKUP_KEY'):
        backup.decrypt_stream(b'x' * 32, io.BytesIO(blob), io.BytesIO())
    with pytest.raises(backup.BackupError, match='cut off'):
        backup.decrypt_stream(b'k' * 32, io.BytesIO(blob[:-100]), io.BytesIO())
    # drop the final chunk exactly: the stream then ends without a last-flagged chunk
    first = 32 + 4 + backup.CHUNK + 16
    with pytest.raises(backup.BackupError, match='cut off'):
        backup.decrypt_stream(b'k' * 32, io.BytesIO(blob[:first]), io.BytesIO())
    # swap chunk 0 and chunk 1
    c0, c1 = blob[32:first], blob[first:first + 4 + backup.CHUNK + 16]
    swapped = blob[:32] + c1 + c0 + blob[first + len(c1):]
    with pytest.raises(backup.BackupError):
        backup.decrypt_stream(b'k' * 32, io.BytesIO(swapped), io.BytesIO())
    flipped = bytearray(blob)
    flipped[40] ^= 1
    with pytest.raises(backup.BackupError):
        backup.decrypt_stream(b'k' * 32, io.BytesIO(bytes(flipped)), io.BytesIO())


# ---------------------------------------------------------------- fake S3 bucket
class FakeBucket:
    """Enough of S3 (multipart upload, ListObjectsV2, GET, DELETE) to run the real client code against."""

    def __init__(self):
        self.objects, self.uploads, self.n = {}, {}, 0

    def __call__(self, req, timeout=None):
        u = urllib.parse.urlsplit(req.full_url)
        assert u.netloc == 'atlas-bk.storage.example' and req.get_header('Authorization').startswith('AWS4-HMAC-SHA256')
        key = urllib.parse.unquote(u.path.lstrip('/'))
        q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
        m, body = req.get_method(), req.data or b''
        if m == 'POST' and 'uploads' in q:
            self.n += 1
            self.uploads[str(self.n)] = {}
            return _Resp(f'<InitiateMultipartUploadResult><UploadId>{self.n}</UploadId></InitiateMultipartUploadResult>'.encode())
        if m == 'PUT' and 'partNumber' in q:
            self.uploads[q['uploadId']][int(q['partNumber'])] = body
            return _Resp(b'', {'ETag': f'"p{q["partNumber"]}"'})
        if m == 'POST' and 'uploadId' in q:
            parts = self.uploads.pop(q['uploadId'])
            nums = [int(x) for x in re.findall(rb'<PartNumber>(\d+)</PartNumber>', body)]
            assert nums == sorted(parts)
            for n in nums[:-1]:
                assert len(parts[n]) >= 5 * 1024 * 1024          # S3 rule: every part but the last >= 5 MiB
            self.objects[key] = b''.join(parts[n] for n in nums)
            return _Resp(b'<CompleteMultipartUploadResult/>')
        if m == 'GET' and q.get('list-type') == '2':
            items = ''.join(f'<Contents><Key>{k}</Key><Size>{len(v)}</Size><LastModified>x</LastModified></Contents>'
                            for k, v in sorted(self.objects.items()) if k.startswith(q.get('prefix', '')))
            return _Resp(f'<ListBucketResult><IsTruncated>false</IsTruncated>{items}</ListBucketResult>'.encode())
        if m == 'GET':
            return _Resp(self.objects[key])
        if m == 'DELETE':
            if 'uploadId' in q:
                self.uploads.pop(q['uploadId'], None)
            else:
                self.objects.pop(key, None)
            return _Resp(b'')
        raise AssertionError(f'unexpected {m} {req.full_url}')


class _Resp(io.BytesIO):
    def __init__(self, data, headers=None):
        super().__init__(data)
        self.headers = headers or {}


def _app(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    for k, v in {'ATLAS_BACKUP_KEY': KEY, 'ATLAS_BACKUP_S3_ENDPOINT': 'https://storage.example',
                 'ATLAS_BACKUP_S3_BUCKET': 'atlas-bk', 'ATLAS_BACKUP_S3_ACCESS_KEY_ID': 'SYNTHETICID',
                 'ATLAS_BACKUP_S3_SECRET_ACCESS_KEY': 'SYNTHETICSECRET', 'ATLAS_BACKUP_PREFIX': 'test/'}.items():
        monkeypatch.setenv(k, v)
    sys.modules.pop('backend.app', None)
    mod = importlib.import_module('backend.app')
    return mod, TestClient(mod.app)


def test_backup_to_bucket_then_restore_gives_back_the_data(tmp_path, monkeypatch):
    mod, c = _app(tmp_path, monkeypatch)
    team = c.post('/api/v3/teams', json={'name': 'SYNTHETIC Backup team'}).json()['id']
    aid = c.post('/api/v3/athletes', json={'team_id': team, 'name': 'Synthia Backup'}).json()['id']
    rec = mod.STORAGE / 'recordings' / 'synthetic.csv'
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_bytes(b'SYNTHETIC,1,2,3\n' * 1000)
    (mod.STORAGE / '_runtime').mkdir(exist_ok=True)
    (mod.STORAGE / '_runtime' / 'huge.bin').write_bytes(b'x' * 100)        # the preview's Python runtime: skipped

    bucket = FakeBucket()
    s3 = backup.S3(backup.s3_config(), opener=bucket)
    out = backup.run_backup(mod, s3)
    assert out['key'].startswith('test/atlas-') and out['key'].endswith('.atlasbk')
    blob = bucket.objects[out['key']]
    assert b'Synthia Backup' not in blob and b'SYNTHETIC,1,2,3' not in blob     # encrypted before it left

    target = tmp_path / 'restored'
    n = backup.restore_snapshot(b'k' * 32, s3.get(out['key']), target)
    assert n == out['files']
    assert (target / 'data' / 'recordings' / 'synthetic.csv').read_bytes() == rec.read_bytes()
    assert not (target / 'data' / '_runtime').exists()
    import sqlite3
    db = sqlite3.connect(target / 'data' / 'coach.sqlite3')
    assert db.execute('SELECT name FROM athletes WHERE id=?', (aid,)).fetchone()[0] == 'Synthia Backup'
    db.close()
    with pytest.raises(backup.BackupError, match='not empty'):
        backup.restore_snapshot(b'k' * 32, s3.get(out['key']), target)

    st = c.get('/api/v3/backups/status').json()
    assert st['configured'] and st['last_key'] == out['key'] and st['last_error'] is None


def test_old_snapshots_are_pruned(tmp_path, monkeypatch):
    mod, _ = _app(tmp_path, monkeypatch)
    monkeypatch.setenv('ATLAS_BACKUP_KEEP', '2')
    bucket = FakeBucket()
    for i in range(4):
        bucket.objects[f'test/atlas-2026010{i}T000000Z.atlasbk'] = b'old'
    bucket.objects['other/atlas-20260101T000000Z.atlasbk'] = b'not ours'
    s3 = backup.S3(backup.s3_config(), opener=bucket)
    out = backup.run_backup(mod, s3)
    left = sorted(k for k in bucket.objects if k.startswith('test/'))
    assert left == ['test/atlas-20260103T000000Z.atlasbk', out['key']]
    assert 'other/atlas-20260101T000000Z.atlasbk' in bucket.objects


def test_not_configured_says_why_and_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    for k in ('ATLAS_BACKUP_KEY', 'ATLAS_BACKUP_S3_ENDPOINT', 'ATLAS_BACKUP_S3_BUCKET'):
        monkeypatch.delenv(k, raising=False)
    sys.modules.pop('backend.app', None)
    c = TestClient(importlib.import_module('backend.app').app)
    st = c.get('/api/v3/backups/status').json()
    assert st['configured'] is False and 'ATLAS_BACKUP_KEY' in st['problem']
    assert c.post('/api/v3/backups/run').status_code == 409
    monkeypatch.setenv('ATLAS_BACKUP_KEY', 'too-short')
    assert 'base64' in c.get('/api/v3/backups/status').json()['problem'] or \
        '32 bytes' in c.get('/api/v3/backups/status').json()['problem']


def test_backup_routes_are_behind_the_coach_lock(tmp_path, monkeypatch):
    monkeypatch.setenv('ATLAS_COACH_GATE', 'device')
    _, c = _app(tmp_path, monkeypatch)
    assert c.get('/api/v3/backups/status').status_code == 401
    assert c.post('/api/v3/backups/run').status_code == 401


def test_encrypted_database_is_backed_up_and_restores_with_the_same_keys(tmp_path, monkeypatch):
    """With SQLCipher on, the copy in the snapshot is still SQLCipher-encrypted and opens with the Atlas key again."""
    sqlcipher = pytest.importorskip('sqlcipher3.dbapi2')
    monkeypatch.delenv('ATLAS_CONNECTOR_KEY', raising=False)
    monkeypatch.setenv('ATLAS_MASTER_KEY', base64.urlsafe_b64encode(b'm' * 32).decode())
    monkeypatch.setenv('ATLAS_DB_ENCRYPTION', '1')
    mod, c = _app(tmp_path, monkeypatch)
    team = c.post('/api/v3/teams', json={'name': 'SYNTHETIC Cipher team'}).json()['id']
    c.post('/api/v3/athletes', json={'team_id': team, 'name': 'Cipher Synthia'})
    bucket = FakeBucket()
    s3 = backup.S3(backup.s3_config(), opener=bucket)
    out = backup.run_backup(mod, s3)
    target = tmp_path / 'restored'
    backup.restore_snapshot(b'k' * 32, s3.get(out['key']), target)
    restored = target / 'data' / 'coach.sqlite3'
    assert restored.read_bytes()[:16] != b'SQLite format 3\x00' and b'Cipher Synthia' not in restored.read_bytes()
    db = sqlcipher.connect(restored)
    db.execute(mod._DB_PRAGMA)
    assert db.execute("SELECT COUNT(*) FROM athletes WHERE name='Cipher Synthia'").fetchone()[0] == 1
    db.close()


def test_restore_script_restores_a_downloaded_file(tmp_path, monkeypatch):
    mod, _ = _app(tmp_path, monkeypatch)
    bucket = FakeBucket()
    out = backup.run_backup(mod, backup.S3(backup.s3_config(), opener=bucket))
    f = tmp_path / 'snap.atlasbk'
    f.write_bytes(bucket.objects[out['key']])
    sys.path.insert(0, str(mod.ROOT / 'scripts'))
    import restore_backup
    assert restore_backup.main(['restore-file', str(f), str(tmp_path / 'r')]) == 0
    assert (tmp_path / 'r' / 'data' / 'coach.sqlite3').is_file()
    monkeypatch.setenv('ATLAS_BACKUP_KEY', base64.urlsafe_b64encode(b'w' * 32).decode())
    assert restore_backup.main(['restore-file', str(f), str(tmp_path / 'r2')]) == 1
