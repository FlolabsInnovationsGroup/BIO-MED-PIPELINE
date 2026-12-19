"""Encrypted off-volume backups of the whole Atlas data folder (security plan 2026-12-13, item 3).

Why: Railway's own volume backups and schedules need the Pro plan, and a copy on the same volume is not a backup. So the
Atlas writes a nightly snapshot to an S3-compatible bucket (a Railway Storage Bucket works on the Hobby plan; Cloudflare
R2 or AWS S3 work too). The snapshot is encrypted BEFORE it leaves the server with a backup key that is kept only in a
Railway variable, never on the volume, so neither the bucket provider nor someone holding the volume can read it alone.

What a snapshot holds: the database (a consistent copy made with SQLite's backup API, still SQLCipher-encrypted when
ATLAS_DB_ENCRYPTION=1) and every file under the data folder (recordings, reports, the Atlas folder with its key file
or wrapped key) except the Python runtime and code tarballs the preview boot keeps there.

Format (".atlasbk"): 8-byte magic b"ATLASBK1", 16-byte salt, 8-byte nonce prefix, then chunks. Each chunk is
AES-256-GCM over at most 4 MiB of a gzip tar stream, with nonce = prefix || 4-byte counter and associated data
= magic || salt || counter || last-flag. A reordered, dropped or cut-off chunk fails to decrypt. The chunk key is
HKDF-SHA256(backup key, salt, "atlas-backup/1"), new for every snapshot. Each chunk on disk: 4-byte big-endian length
|| ciphertext (with its 16-byte tag), the last one flagged.

Environment
  ATLAS_BACKUP_KEY              32 random bytes, URL-safe base64. Required. Keep a copy somewhere safe outside Railway:
                                without it no backup can be restored.
  ATLAS_BACKUP_S3_ENDPOINT      e.g. https://storage.railway.app or https://<account>.r2.cloudflarestorage.com
  ATLAS_BACKUP_S3_BUCKET
  ATLAS_BACKUP_S3_ACCESS_KEY_ID
  ATLAS_BACKUP_S3_SECRET_ACCESS_KEY
  ATLAS_BACKUP_S3_REGION        default "auto"
  ATLAS_BACKUP_S3_URL_STYLE     virtual (default) | path
  ATLAS_BACKUP_PREFIX           object name prefix, default "atlas-backups/<RAILWAY_ENVIRONMENT_NAME or local>/"
  ATLAS_BACKUP_HOURS            hours between snapshots, default 24; 0 = only when asked
  ATLAS_BACKUP_KEEP             how many snapshots to keep, default 14 (older ones are deleted after a good upload)
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import io
import os
import shutil
import struct
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b'ATLASBK1'
CHUNK = 4 * 1024 * 1024
PART = 16 * 1024 * 1024          # S3 multipart part size (min 5 MiB except the last)
SUFFIX = '.atlasbk'
SKIP_DIRS = {'_runtime', 'hpi-code', '_backup_tmp', '__pycache__'}
SKIP_SUFFIXES = ('-wal', '-shm', '.tmp', '.encrypting')


class BackupError(RuntimeError):
    pass


# ---------------------------------------------------------------- settings
def _key() -> bytes:
    raw = os.environ.get('ATLAS_BACKUP_KEY', '').strip()
    if not raw:
        raise BackupError('ATLAS_BACKUP_KEY is not set.')
    try:
        key = base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4))
    except ValueError as exc:
        raise BackupError('ATLAS_BACKUP_KEY is not valid base64.') from exc
    if len(key) != 32:
        raise BackupError('ATLAS_BACKUP_KEY must decode to 32 bytes.')
    return key


def s3_config() -> dict | None:
    e = os.environ.get
    cfg = {'endpoint': (e('ATLAS_BACKUP_S3_ENDPOINT') or '').strip().rstrip('/'),
           'bucket': (e('ATLAS_BACKUP_S3_BUCKET') or '').strip(),
           'access_key': (e('ATLAS_BACKUP_S3_ACCESS_KEY_ID') or '').strip(),
           'secret_key': (e('ATLAS_BACKUP_S3_SECRET_ACCESS_KEY') or '').strip(),
           'region': (e('ATLAS_BACKUP_S3_REGION') or 'auto').strip() or 'auto',
           'path_style': (e('ATLAS_BACKUP_S3_URL_STYLE') or 'virtual').strip().lower() == 'path'}
    if not all(cfg[k] for k in ('endpoint', 'bucket', 'access_key', 'secret_key')):
        return None
    if not cfg['endpoint'].startswith('https://'):
        raise BackupError('ATLAS_BACKUP_S3_ENDPOINT must start with https://')
    return cfg


def prefix() -> str:
    p = os.environ.get('ATLAS_BACKUP_PREFIX', '').strip()
    if not p:
        env = os.environ.get('RAILWAY_ENVIRONMENT_NAME', '').strip() or 'local'
        p = f'atlas-backups/{env}/'
    return p if p.endswith('/') else p + '/'


def _int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, '') or default))
    except ValueError:
        return default


def configured() -> tuple[bool, str]:
    try:
        _key()
        if not s3_config():
            return False, 'The ATLAS_BACKUP_S3_* variables are not all set.'
    except BackupError as exc:
        return False, str(exc)
    return True, ''


# ---------------------------------------------------------------- encryption (streaming)
def _chunk_key(key: bytes, salt: bytes) -> AESGCM:
    return AESGCM(HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b'atlas-backup/1').derive(key))


class EncryptingWriter(io.RawIOBase):
    """File-like sink: buffers plaintext, emits encrypted chunks to `out(bytes)`."""

    def __init__(self, key: bytes, out):
        super().__init__()
        self.salt, self.prefix = os.urandom(16), os.urandom(8)
        self.aead = _chunk_key(key, self.salt)
        self.out, self.buf, self.n, self.done = out, bytearray(), 0, False
        out(MAGIC + self.salt + self.prefix)

    def writable(self):
        return True

    def _emit(self, data: bytes, last: bool):
        aad = MAGIC + self.salt + struct.pack('>IB', self.n, 1 if last else 0)
        ct = self.aead.encrypt(self.prefix + struct.pack('>I', self.n), bytes(data), aad)
        self.out(struct.pack('>I', len(ct) | (0x80000000 if last else 0)) + ct)
        self.n += 1

    def write(self, b):
        if self.done:
            raise ValueError('closed')
        self.buf += b
        while len(self.buf) > CHUNK:            # keep at least one byte back so the last chunk is never empty
            self._emit(self.buf[:CHUNK], False)
            del self.buf[:CHUNK]
        return len(b)

    def finish(self):
        if not self.done:
            self._emit(self.buf, True)
            self.buf, self.done = bytearray(), True


def decrypt_stream(key: bytes, src, dst) -> int:
    """Read an .atlasbk stream from `src` (has .read), write plaintext to `dst`. Returns plaintext bytes."""
    head = _read_exact(src, 32)
    if head[:8] != MAGIC:
        raise BackupError('Not an Atlas backup (wrong header).')
    salt, pre = head[8:24], head[24:32]
    aead, n, total = _chunk_key(key, salt), 0, 0
    while True:
        h = src.read(4)
        if len(h) < 4:
            raise BackupError('The backup is cut off (no final chunk).')
        (word,) = struct.unpack('>I', h)
        last, size = bool(word & 0x80000000), word & 0x7FFFFFFF
        if size > CHUNK + 64:
            raise BackupError('The backup is damaged (chunk too large).')
        ct = _read_exact(src, size)
        aad = MAGIC + salt + struct.pack('>IB', n, 1 if last else 0)
        try:
            pt = aead.decrypt(pre + struct.pack('>I', n), ct, aad)
        except Exception as exc:  # noqa: BLE001  (InvalidTag)
            raise BackupError('The backup does not decrypt: wrong ATLAS_BACKUP_KEY or a damaged file.') from exc
        dst.write(pt)
        total += len(pt)
        n += 1
        if last:
            if src.read(1):
                raise BackupError('The backup has extra data after its final chunk.')
            return total


def _read_exact(src, n: int) -> bytes:
    out = bytearray()
    while len(out) < n:
        b = src.read(n - len(out))
        if not b:
            raise BackupError('The backup is cut off.')
        out += b
    return bytes(out)


# ---------------------------------------------------------------- S3 (SigV4, stdlib only)
def _sign(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


class S3:
    def __init__(self, cfg: dict, opener=None):
        self.c = cfg
        self.open = opener or urllib.request.urlopen
        self.now = lambda: dt.datetime.now(dt.timezone.utc)

    def _url(self, key: str = '', query: dict | None = None) -> tuple[str, str, str]:
        u = urllib.parse.urlsplit(self.c['endpoint'])
        k = urllib.parse.quote(key, safe='/-_.~')
        if self.c['path_style']:
            host, path = u.netloc, f"/{self.c['bucket']}/{k}" if key else f"/{self.c['bucket']}"
        else:
            host, path = f"{self.c['bucket']}.{u.netloc}", '/' + k
        qs = '&'.join(f'{urllib.parse.quote(a, safe="-_.~")}={urllib.parse.quote(str(b), safe="-_.~")}'
                      for a, b in sorted((query or {}).items()))
        return host, path, qs

    def request(self, method: str, key: str = '', query: dict | None = None, body: bytes = b'',
                headers: dict | None = None, stream: bool = False):
        host, path, qs = self._url(key, query)
        now = self.now()
        amz, day = now.strftime('%Y%m%dT%H%M%SZ'), now.strftime('%Y%m%d')
        ph = hashlib.sha256(body).hexdigest()
        h = {'host': host, 'x-amz-content-sha256': ph, 'x-amz-date': amz}
        for k2, v in (headers or {}).items():
            h[k2.lower()] = v
        names = sorted(h)
        canon = '\n'.join([method, path, qs, ''.join(f'{n}:{str(h[n]).strip()}\n' for n in names), ';'.join(names), ph])
        scope = f"{day}/{self.c['region']}/s3/aws4_request"
        sts = '\n'.join(['AWS4-HMAC-SHA256', amz, scope, hashlib.sha256(canon.encode()).hexdigest()])
        k = _sign(_sign(_sign(_sign(('AWS4' + self.c['secret_key']).encode(), day), self.c['region']), 's3'), 'aws4_request')
        sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
        h['authorization'] = (f"AWS4-HMAC-SHA256 Credential={self.c['access_key']}/{scope}, "
                              f"SignedHeaders={';'.join(names)}, Signature={sig}")
        scheme = urllib.parse.urlsplit(self.c['endpoint']).scheme
        url = f'{scheme}://{host}{path}' + (f'?{qs}' if qs else '')
        req = urllib.request.Request(url, data=body if method in ('PUT', 'POST') else None, method=method,
                                     headers={k3: v for k3, v in h.items() if k3 != 'host'})
        try:
            resp = self.open(req, timeout=300)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode('utf-8', 'replace')
            raise BackupError(f'Bucket answered {exc.code} to {method}: {detail}') from exc
        except urllib.error.URLError as exc:
            raise BackupError(f'Could not reach the bucket: {exc.reason}') from exc
        if stream:
            return resp
        with resp:
            return resp.headers, resp.read()

    # multipart upload of a stream of bytes
    def upload(self, key: str, produce) -> int:
        """`produce(write)` calls write(bytes) repeatedly. Parts of PART bytes go up as they fill."""
        _, body = self.request('POST', key, {'uploads': ''}, headers={'content-type': 'application/octet-stream'})
        upload_id = _xml_text(body, 'UploadId')
        if not upload_id:
            raise BackupError('The bucket did not start the upload.')
        parts, buf, total = [], bytearray(), [0]

        def put_part(data: bytes):
            n = len(parts) + 1
            hdrs, _ = self.request('PUT', key, {'partNumber': n, 'uploadId': upload_id}, body=bytes(data))
            parts.append((n, hdrs.get('ETag', '')))

        def write(b: bytes):
            buf.extend(b)
            total[0] += len(b)
            while len(buf) >= PART:
                put_part(buf[:PART])
                del buf[:PART]
        try:
            produce(write)
            if buf or not parts:
                put_part(buf)
            xml = '<CompleteMultipartUpload>' + ''.join(
                f'<Part><PartNumber>{n}</PartNumber><ETag>{e}</ETag></Part>' for n, e in parts) + '</CompleteMultipartUpload>'
            _, body = self.request('POST', key, {'uploadId': upload_id}, body=xml.encode(),
                                   headers={'content-type': 'application/xml'})
            if b'<Error>' in body:
                raise BackupError('The bucket refused to finish the upload: ' + body[:300].decode('utf-8', 'replace'))
        except Exception:
            try:
                self.request('DELETE', key, {'uploadId': upload_id})
            except Exception:  # noqa: BLE001
                pass
            raise
        return total[0]

    def list(self, pre: str) -> list[dict]:
        out, token = [], None
        while True:
            q = {'list-type': '2', 'prefix': pre}
            if token:
                q['continuation-token'] = token
            _, body = self.request('GET', '', q)
            root = ET.fromstring(body)
            for el in root.iter():
                if el.tag.endswith('Contents'):
                    d = {c.tag.split('}')[-1]: c.text for c in el}
                    out.append({'key': d.get('Key'), 'size': int(d.get('Size') or 0), 'modified': d.get('LastModified')})
            if _xml_text(body, 'IsTruncated') == 'true':
                token = _xml_text(body, 'NextContinuationToken')
                if not token:
                    break
            else:
                break
        return sorted(out, key=lambda x: x['key'])

    def delete(self, key: str):
        self.request('DELETE', key)

    def get(self, key: str):
        return self.request('GET', key, stream=True)


def _xml_text(body: bytes, tag: str) -> str:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return ''
    for el in root.iter():
        if el.tag.split('}')[-1] == tag:
            return el.text or ''
    return ''


# ---------------------------------------------------------------- snapshot
def _db_copy(base, dest: Path) -> None:
    """Consistent copy of the live database with SQLite's online backup API (same driver and key as the app)."""
    src = base.connect()
    try:
        dst = base._DB_DRIVER.connect(dest)
        try:
            if base._DB_PRAGMA:
                dst.execute(base._DB_PRAGMA)
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def _files(storage: Path, db_path: Path):
    for root, dirs, files in os.walk(storage):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            p = Path(root) / f
            if p == db_path or f.startswith(db_path.name) or f.endswith(SKIP_SUFFIXES) or p.is_symlink():
                continue
            yield p


def write_snapshot(base, write) -> dict:
    """Stream an encrypted snapshot of base.STORAGE to write(bytes). Returns counts."""
    key = _key()
    storage, db_path = Path(base.STORAGE), Path(base.DB_PATH)
    tmp = storage / '_backup_tmp'
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    counts = {'files': 0, 'plain_bytes': 0}
    try:
        db_copy = tmp / db_path.name
        _db_copy(base, db_copy)
        enc = EncryptingWriter(key, write)
        with tarfile.open(fileobj=enc, mode='w|gz', compresslevel=6) as tar:
            tar.add(db_copy, arcname=f'data/{db_path.name}')
            counts['files'] += 1
            counts['plain_bytes'] += db_copy.stat().st_size
            for p in _files(storage, db_path):
                try:
                    tar.add(p, arcname='data/' + p.relative_to(storage).as_posix(), recursive=False)
                except (FileNotFoundError, PermissionError):
                    continue            # deleted while we walked
                counts['files'] += 1
                counts['plain_bytes'] += p.stat().st_size if p.exists() else 0
        enc.finish()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return counts


def restore_snapshot(key: bytes, src, target: Path) -> int:
    """Decrypt + unpack a snapshot into `target` (must be empty). Returns the number of files."""
    target = Path(target)
    if target.exists() and any(target.iterdir()):
        raise BackupError(f'{target} is not empty; restore into an empty folder.')
    target.mkdir(parents=True, exist_ok=True)
    plain = target.parent / (target.name + '.restore.tar.gz')
    try:
        with open(plain, 'wb') as f:
            decrypt_stream(key, src, f)       # every chunk checked BEFORE anything is unpacked
        n = 0
        with tarfile.open(plain, 'r:gz') as tar:
            for m in tar.getmembers():
                if not m.name.startswith('data/') or not (m.isfile() or m.isdir()):
                    raise BackupError(f'Unexpected entry in the backup: {m.name}')
            tar.extractall(target, filter='data')
            n = sum(1 for m in tar.getmembers() if m.isfile())
        return n
    finally:
        plain.unlink(missing_ok=True)


# ---------------------------------------------------------------- run, keep, schedule
STATE = {'last_ok': None, 'last_error': None, 'last_key': None, 'last_bytes': None, 'last_files': None,
         'running': False, 'next_at': None}
_RUN_LOCK = threading.Lock()


def run_backup(base, s3: S3 | None = None) -> dict:
    if not _RUN_LOCK.acquire(blocking=False):
        raise BackupError('A backup is already running.')
    STATE['running'] = True
    try:
        cfg = s3_config()
        if s3 is None:
            if not cfg:
                raise BackupError('The ATLAS_BACKUP_S3_* variables are not all set.')
            s3 = S3(cfg)
        _key()
        stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        key = f'{prefix()}atlas-{stamp}{SUFFIX}'
        info = {}
        size = s3.upload(key, lambda w: info.update(write_snapshot(base, w)))
        deleted = prune(s3, _int('ATLAS_BACKUP_KEEP', 14))
        STATE.update(last_ok=dt.datetime.now(dt.timezone.utc).isoformat(), last_error=None, last_key=key,
                     last_bytes=size, last_files=info.get('files'))
        _log(base, 'ok', f'{key} ({size} bytes, {info.get("files")} files, {len(deleted)} old removed)')
        return {'key': key, 'bytes': size, 'files': info.get('files'), 'deleted_old': deleted}
    except Exception as exc:
        STATE['last_error'] = f'{dt.datetime.now(dt.timezone.utc).isoformat()} {type(exc).__name__}: {exc}'[:500]
        _log(base, 'error', STATE['last_error'])
        raise
    finally:
        STATE['running'] = False
        _RUN_LOCK.release()


def prune(s3: S3, keep: int) -> list[str]:
    if keep <= 0:
        return []
    items = [x for x in s3.list(prefix()) if x['key'].endswith(SUFFIX)]
    old = items[:-keep] if len(items) > keep else []
    for x in old:
        s3.delete(x['key'])
    return [x['key'] for x in old]


def _log(base, status: str, detail: str) -> None:
    print(f'[atlas backup] {status}: {detail}', flush=True)
    try:
        with base.LOCK, base.database() as db:
            db.execute('CREATE TABLE IF NOT EXISTS backup_log(at TEXT NOT NULL, status TEXT NOT NULL, detail TEXT)')
            db.execute('INSERT INTO backup_log VALUES(?,?,?)', (base.now(), status, detail[:500]))
            db.execute('DELETE FROM backup_log WHERE rowid NOT IN (SELECT rowid FROM backup_log ORDER BY at DESC LIMIT 200)')
    except Exception:  # noqa: BLE001
        pass


def status() -> dict:
    ok, why = configured()
    hours = _int('ATLAS_BACKUP_HOURS', 24)
    return {'configured': ok, 'problem': why or None, 'every_hours': hours, 'keep': _int('ATLAS_BACKUP_KEEP', 14),
            'prefix': prefix() if ok else None, **{k: v for k, v in STATE.items()}}


def start_scheduler(base) -> bool:
    ok, why = configured()
    hours = _int('ATLAS_BACKUP_HOURS', 24)
    if not ok or hours <= 0:
        if not ok and (os.environ.get('ATLAS_BACKUP_KEY') or os.environ.get('ATLAS_BACKUP_S3_BUCKET')):
            print(f'[atlas backup] not scheduled: {why}', flush=True)
        return False

    def loop():
        time.sleep(300)                       # let the app finish starting
        while True:
            try:
                run_backup(base)
            except Exception as exc:  # noqa: BLE001
                print(f'[atlas backup] failed: {type(exc).__name__}: {exc}', flush=True)
            STATE['next_at'] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours)).isoformat()
            time.sleep(hours * 3600)

    STATE['next_at'] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=300)).isoformat()
    threading.Thread(target=loop, daemon=True, name='atlas-backup').start()
    return True


def install(app, base) -> None:
    """Routes for the coach (behind the coach-device gate when it is on) and the schedule."""
    from fastapi import HTTPException

    @app.get('/api/v3/backups/status', include_in_schema=False)
    def backup_status():
        return status()

    @app.post('/api/v3/backups/run', include_in_schema=False)
    def backup_now():
        ok, why = configured()
        if not ok:
            raise HTTPException(409, why)
        if STATE['running']:
            raise HTTPException(409, 'A backup is already running.')
        threading.Thread(target=lambda: _safe_run(base), daemon=True, name='atlas-backup-now').start()
        return {'started': True}

    if not os.environ.get('PYTEST_CURRENT_TEST'):
        start_scheduler(base)


def _safe_run(base):
    try:
        run_backup(base)
    except Exception as exc:  # noqa: BLE001
        print(f'[atlas backup] failed: {type(exc).__name__}: {exc}', flush=True)
