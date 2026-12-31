"""The Connect Polar button stands on the athlete page before the Polar keys are on the server (owner 2026-12-30). SYNTHETIC."""
import re

import pytest

from test_atlas_api import cli  # noqa: F401
from test_any_file import ath  # noqa: F401


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for k in ('ATLAS_CONNECTORS_DEMO', 'ATLAS_POLAR_CLIENT_ID', 'ATLAS_POLAR_CLIENT_SECRET'):
        monkeypatch.delenv(k, raising=False)


def row(html, pid):
    return html[html.index(f'id="app-{pid}"'):].split('<div class="app"', 1)[0]


def test_button_without_keys_says_plainly_that_it_is_not_ready(ath):  # noqa: F811
    c, aid, drop = ath
    polar = row(c.get(drop).text, 'polar')
    assert 'class="appgo"' in polar and '>Connect Polar</a>' in polar and 'not switched on yet' in polar
    assert 'class="appgo"' not in row(c.get(drop).text, 'concept2')
    to = re.search(r'class="appgo" href="([^"]+)"', polar).group(1)
    r = c.get(to, follow_redirects=False)
    assert r.status_code == 409 and 'not switched on yet' in r.text and 'Nothing was sent' in r.text
    assert c.get(f'{drop}/apps/polar/go', follow_redirects=False).headers['location'] == f'{drop}#apps'
    assert not c.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts']


def test_with_keys_the_same_button_goes_to_polar(ath, monkeypatch):  # noqa: F811
    c, _, drop = ath
    monkeypatch.setenv('ATLAS_POLAR_CLIENT_ID', 'synthetic-id')
    monkeypatch.setenv('ATLAS_POLAR_CLIENT_SECRET', 'synthetic-secret')
    polar = row(c.get(drop).text, 'polar')
    assert f'href="{drop}/apps/polar/go"' in polar and 'not switched on' not in polar
    r = c.get(f'{drop}/apps/polar/go', follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'].startswith('https://flow.polar.com/oauth2/authorization')


def test_withings_is_not_on_the_page_until_it_has_keys(ath, monkeypatch):  # noqa: F811
    c, _, drop = ath
    monkeypatch.delenv('ATLAS_WITHINGS_CLIENT_ID', raising=False)
    assert 'id="app-withings"' not in c.get(drop).text
    monkeypatch.setenv('ATLAS_WITHINGS_CLIENT_ID', 'synthetic-id')
    monkeypatch.setenv('ATLAS_WITHINGS_CLIENT_SECRET', 'synthetic-secret')
    assert '>Connect Withings</a>' in row(c.get(drop).text, 'withings')
