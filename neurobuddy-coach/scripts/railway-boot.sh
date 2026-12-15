#!/bin/sh
# Railway start script for the Atlas (security plan item 11). Paste this whole file into the ATLAS_BOOT variable; the
# service's start command stays  sh -c 'eval "$ATLAS_BOOT"'.
#
# What it does differently from the first boot script:
#  - the code tarball is checked against ATLAS_CODE_SHA256 before it is unpacked (required when ATLAS_REQUIRE_CODE_HASH=1)
#  - Python packages come from requirements.lock with --require-hashes (exact versions, every file checked)
#  - the app runs as the unprivileged user "atlas", not root, with no-new-privileges
#
# Variables: ATLAS_GIT_SHA (commit), ATLAS_CODE_URL (optional; default the GitHub tarball of that commit),
#            ATLAS_CODE_SHA256 (sha256 of the tarball), ATLAS_REQUIRE_CODE_HASH=1, NEUROBUDDY_DATA_DIR, PORT.
set -eu
SHA="${ATLAS_GIT_SHA:?ATLAS_GIT_SHA is not set}"
URL="${ATLAS_CODE_URL:-https://codeload.github.com/FlolabsInnovationsGroup/BIO-MED-PIPELINE/tar.gz/$SHA}"
RT=/data/_runtime
DIR="$RT/$SHA"
DATA="${NEUROBUDDY_DATA_DIR:-/data/atlas}"
mkdir -p "$RT" "$DATA"
for d in "$RT"/*; do [ "$d" = "$DIR" ] || rm -rf "$d"; done      # keep only this commit's runtime (disk)

# System libraries for MediaPipe / OpenCV (python:3.13-slim lacks them); the image is fresh on every deploy.
apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends libgl1 libegl1 libgles2 libglib2.0-0 >/dev/null

if [ ! -f "$DIR/.ready" ]; then
  rm -rf "$DIR" && mkdir -p "$DIR/src"
  python3 - "$URL" "$DIR/code.tar.gz" <<'PY'
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=300) as r, open(sys.argv[2], 'wb') as f:
    while chunk := r.read(1 << 20):
        f.write(chunk)
PY
  GOT="$(sha256sum "$DIR/code.tar.gz" | cut -d' ' -f1)"
  if [ -n "${ATLAS_CODE_SHA256:-}" ]; then
    [ "$GOT" = "$ATLAS_CODE_SHA256" ] || { echo "BOOT: code tarball sha256 $GOT does not match ATLAS_CODE_SHA256; refusing to start"; exit 1; }
  elif [ "${ATLAS_REQUIRE_CODE_HASH:-0}" = "1" ]; then
    echo "BOOT: ATLAS_REQUIRE_CODE_HASH=1 but ATLAS_CODE_SHA256 is empty (tarball sha256 is $GOT); refusing to start"; exit 1
  else
    echo "BOOT: code tarball sha256 $GOT (set ATLAS_CODE_SHA256 to this to pin it)"
  fi
  tar -xzf "$DIR/code.tar.gz" -C "$DIR/src" --strip-components=1 --no-same-owner
  python3 -m venv "$DIR/venv"
  APP="$DIR/src/neurobuddy-coach"
  if [ -f "$APP/requirements.lock" ]; then
    "$DIR/venv/bin/pip" install -q --no-cache-dir --require-hashes -r "$APP/requirements.lock"
  else
    "$DIR/venv/bin/pip" install -q --no-cache-dir -r "$APP/requirements.txt"
  fi
  touch "$DIR/.ready"
fi

# Unprivileged user; it owns the data folder, the code stays read-only to it.
id atlas >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin atlas
[ "$(stat -c %U "$DATA")" = "atlas" ] || chown -R atlas:atlas "$DATA"
chown -R root:root "$DIR" && chmod -R go-w "$DIR"
cd "$DIR/src/neurobuddy-coach"
exec setpriv --reuid=atlas --regid=atlas --init-groups --no-new-privs \
  env HOME=/tmp "$DIR/venv/bin/python" -m uvicorn backend.app:app --host 0.0.0.0 --port "${PORT:-8765}"
