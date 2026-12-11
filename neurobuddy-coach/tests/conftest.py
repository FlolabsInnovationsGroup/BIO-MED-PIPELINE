"""Shared test settings. The athlete Atlas face-scan lock (owner 2026-12-10) is on by default in the app; the older drop
page tests exercise the page behind it, so it is off here. tests/atlas/test_face_lock.py turns it on and tests it."""
import os

os.environ.setdefault('ATLAS_FACE_LOCK', '0')
os.environ.setdefault('ATLAS_AUTO_FILE', '0')   # old tests import by hand; test_auto_file turns it on
# Connected apps (owner 2026-12-10): no hourly background check in tests, and webhook / first checks run inline.
os.environ.setdefault('ATLAS_CONNECTOR_POLL_MIN', '0')
os.environ.setdefault('ATLAS_CONNECTOR_SYNC_INLINE', '1')
