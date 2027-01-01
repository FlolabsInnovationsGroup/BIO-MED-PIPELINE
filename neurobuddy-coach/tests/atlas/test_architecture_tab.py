"""Architecture tab (owner 2026-12-13; rebuilt from 2026-12-14 07:50Z): Archify overview served with a strict CSP, framed sandboxed."""
import importlib
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


def client(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    sys.modules.pop('backend.app', None)
    return TestClient(importlib.import_module('backend.app').app)


def test_overview_is_served_with_a_strict_csp(tmp_path, monkeypatch):
    cli = client(tmp_path, monkeypatch)
    r = cli.get('/architecture/overview')
    assert r.status_code == 200 and r.headers['content-type'].startswith('text/html')
    csp = r.headers['content-security-policy']
    assert "default-src 'none'" in csp and "connect-src 'none'" in csp and "frame-ancestors 'self'" in csp
    for node in ('UI', 'Statistics', 'Automation', 'AI', 'Modifications', 'Security'):
        assert f'>{node}<' in r.text
    for old in ('presentation', 'system-overview', 'pipelines', 'file-to-report', 'nope', '..%2Fapp.py'):
        assert cli.get(f'/architecture/{old}').status_code == 404


def test_wheel_is_served_with_every_pipeline_and_the_baseline_engine(tmp_path, monkeypatch):
    cli = client(tmp_path, monkeypatch)
    r = cli.get('/architecture/wheel')
    assert r.status_code == 200 and "connect-src 'none'" in r.headers['content-security-policy']
    for pid in ('P01', 'P02', 'P03', 'P04', 'P05', 'P07', 'P08', 'P09', 'P11'):
        assert f'"id": "{pid}"' in r.text
    for view in ('wheel', 'overview', 'security'):                          # removed 2027-01-01
        page = cli.get(f'/architecture/{view}').text
        assert 'P06' not in page and 'st-p06' not in page and 'BRUMS' not in page, view
    assert 'Shared baseline engine' in r.text and 'http://' not in r.text.replace('http://www.w3.org/2000/svg', '')


def test_security_tree_explains_every_method(tmp_path, monkeypatch):
    cli = client(tmp_path, monkeypatch)
    r = cli.get('/architecture/security')
    assert r.status_code == 200 and "connect-src 'none'" in r.headers['content-security-policy']
    assert 'Atlas: security explanations' in r.text
    for term in ('AES-256-GCM', 'Envelope encryption', 'SQLCipher', 'Content Security Policy', 'OAuth 2.0 with PKCE',
                 'Pseudonymisation', 'Prompt-injection guard', 'Rate limiting', 'Signed webhooks'):
        assert term in r.text


def test_tab_frames_the_overview_sandboxed():
    page = (ROOT / 'Index.html').read_text(encoding='utf-8')
    assert 'data-view="architecture"' in page and 'id="view-architecture"' in page
    frame = page[page.index('id="arch-frame"'):].split('>', 1)[0]
    assert 'sandbox="allow-scripts' in frame and 'allow-same-origin' not in frame
    assert 'data-arch="overview"' in page and 'data-arch="wheel"' in page and 'data-arch="security"' in page
