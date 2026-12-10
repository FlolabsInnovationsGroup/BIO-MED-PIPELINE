"""Shared test settings. The athlete Atlas face-scan lock (owner 2026-12-10) is on by default in the app; the older drop
page tests exercise the page behind it, so it is off here. tests/atlas/test_face_lock.py turns it on and tests it."""
import os

os.environ.setdefault('ATLAS_FACE_LOCK', '0')
