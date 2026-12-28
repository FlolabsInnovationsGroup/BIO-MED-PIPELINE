"""Owner 2026-12-28: Dropbox and Intervals.icu must be easy to find. The apps that can be connected stand first on the athlete's page. SYNTHETIC."""
from test_face_lock import cli  # noqa: F401


def test_apps_that_can_be_connected_come_first(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_FACE_LOCK', '0')
    monkeypatch.setenv('ATLAS_ATHLETE_FORM', '0')
    for app in ('INTERVALS', 'DROPBOX'):
        monkeypatch.setenv(f'ATLAS_{app}_CLIENT_ID', 'synthetic')
        monkeypatch.setenv(f'ATLAS_{app}_CLIENT_SECRET', 'synthetic')
    team = cli.post('/api/v3/teams', json={'name': 'SYNTHETIC team'}).json()
    cli.post('/api/v3/athletes', json={'name': 'SYNTHETIC Ann', 'team_id': team['id']})
    link = cli.post(f"/api/v3/teams/{team['id']}/plan", json={'baselines': 3, 'tz': 'UTC'}).json()['sent'][0]['link']
    page = cli.get('/drop/' + link.rsplit('/', 1)[1]).text
    assert page.count('id="apps"') == 1
    at = [page.index(x) for x in ('id="apps"', 'id="app-intervals"', 'id="app-dropbox"', 'id="app-polar"', 'id="messages"')]
    assert at == sorted(at)
    assert 'Connect Intervals.icu' in page and 'Connect Dropbox' in page
