"""Shared test settings. The athlete Atlas face-scan lock (owner 2026-12-10) is on by default in the app; the older drop
page tests exercise the page behind it, so it is off here. tests/atlas/test_face_lock.py turns it on and tests it."""
import os

os.environ.setdefault('ATLAS_FACE_LOCK', '0')
# Age question (2026-12-24): it stands in front of every athlete page; tests/atlas/test_age_gate.py turns it on.
os.environ.setdefault('ATLAS_AGE_CHECK', '0')
# Agreement at sign-up (2026-12-25): also in front of every athlete page; tests/atlas/test_signup.py turns it on.
os.environ.setdefault('ATLAS_SIGNUP', '0')
# Connected apps (owner 2026-12-10): no hourly background check in tests, and webhook / first checks run inline.
os.environ.setdefault('ATLAS_CONNECTOR_POLL_MIN', '0')
os.environ.setdefault('ATLAS_CONNECTOR_SYNC_INLINE', '1')
# Everything goes into the pipelines by itself (owner 2026-12-27): off here, because older tests look at files that still
# wait for the coach's Import. tests/atlas/test_autofile.py turns it on.
os.environ.setdefault('ATLAS_AUTO_FILE', '0')
# Security plan item 7: the general per-address API limit would trip on the tests' fast polling loops; the AI and
# upload limits stay on (tests/atlas/test_security_hardening.py checks all of them with its own numbers).
os.environ.setdefault('ATLAS_RATE_API_PER_MIN', '0')
