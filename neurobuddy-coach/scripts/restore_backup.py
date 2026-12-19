"""List or restore the Atlas's encrypted backups (backend/atlas/backup.py).

Uses the same ATLAS_BACKUP_* variables as the server (set them in your shell; the key is the one you kept safe).

  python scripts/restore_backup.py list
  python scripts/restore_backup.py restore <object key | latest> <empty folder>
  python scripts/restore_backup.py restore-file <file.atlasbk> <empty folder>

A restore never writes into a folder that has files in it. Every encrypted chunk is checked before anything is unpacked.
To put the data back on a server: stop the service, copy the restored data/ folder's contents onto the volume (the
folder NEUROBUDDY_DATA_DIR points at), keep ATLAS_MASTER_KEY / ATLAS_CONNECTOR_KEY the same as when the backup was
made, and start the service again.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.atlas import backup  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list')
    r = sub.add_parser('restore')
    r.add_argument('key')
    r.add_argument('target')
    f = sub.add_parser('restore-file')
    f.add_argument('file')
    f.add_argument('target')
    a = ap.parse_args(argv)
    try:
        key = backup._key()
        if a.cmd == 'restore-file':
            with open(a.file, 'rb') as src:
                n = backup.restore_snapshot(key, src, Path(a.target))
            print(f'Restored {n} files into {a.target}')
            return 0
        cfg = backup.s3_config()
        if not cfg:
            print('Set the ATLAS_BACKUP_S3_* variables first.', file=sys.stderr)
            return 2
        s3 = backup.S3(cfg)
        items = [x for x in s3.list(backup.prefix()) if x['key'].endswith(backup.SUFFIX)]
        if a.cmd == 'list':
            for x in items:
                print(f"{x['key']}\t{x['size']} bytes")
            print(f'{len(items)} backups under {backup.prefix()}')
            return 0
        name = items[-1]['key'] if a.key == 'latest' and items else a.key
        if not name or name == 'latest':
            print('No backups found.', file=sys.stderr)
            return 1
        with s3.get(name) as src:
            n = backup.restore_snapshot(key, src, Path(a.target))
        print(f'Restored {n} files from {name} into {a.target}')
        return 0
    except backup.BackupError as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
