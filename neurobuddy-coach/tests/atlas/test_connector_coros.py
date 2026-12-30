"""COROS (owner 2026-12-30): the athlete signs in, workouts (FIT files) and nights come in by themselves. SYNTHETIC answers in the
form of COROS's own documentation; no real COROS account has been tested."""
import datetime as dt
import json
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import pytest

from backend.atlas.connectors import coros, demo
from backend.atlas.connectors.base import ConnectorError, RateLimited, TokenSet
from backend.atlas.connectors.coros import Coros
from test_atlas_api import cli  # noqa: F401
from test_connector_autosync import _demo_env, ath, connect, db, live  # noqa: F401

HERE = 'https://atlas.example/api/v3/connectors/coros/callback'
TODAY = dt.date(2026, 12, 30)


def make(calls=None, handler=None):
    """A provider with a store of its own, on the SYNTHETIC answers or on `handler`."""
    p, box = Coros(httpx.MockTransport(handler) if handler else demo.transport('coros', TODAY, calls)), {}
    p.get, p.put = box.get, box.__setitem__
    return p, box


def key(p):
    return p.exchange_code(demo.DEMO_CODE, HERE, 'v')


def answer(res, rid=2):
    return httpx.Response(200, json={'jsonrpc': '2.0', 'id': rid, 'result': res})


def text(t):
    return {'content': [{'type': 'text', 'text': t}]}


def wire(tools):
    """Only the data calls: tools = {tool name: function(arguments) -> result}."""
    def handle(request):
        b = json.loads(request.content)
        return answer({}, 1) if b['method'] == 'initialize' else answer(tools[b['params']['name']](b['params']['arguments']))
    return handle


T = TokenSet('k', 'r', None, 'u', '', {'issuer': 'https://mcpus.coros.com', 'token': 'https://mcpus.coros.com/oauth2/token', 'client_id': 'c'})


# ---------------------------------------------------------------- sign-in
def test_registers_itself_once_and_signs_in_with_pkce():
    calls = []
    p, box = make(calls)
    assert p.configured() and p.describe()['env'] == []
    u = urlparse(p.authorize_url(HERE, 'st', 'ch'))
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert u.hostname == 'mcpus.coros.com' and q == {
        'response_type': 'code', 'client_id': 'syn-coros-client', 'redirect_uri': HERE, 'scope': 'openid offline_access mcp.tools', 'code_challenge': 'ch',
        'code_challenge_method': 'S256', 'resource': 'https://mcpus.coros.com/mcp', 'state': 'st'}
    p.authorize_url(HERE, 'st2', 'ch')
    t = key(p)
    assert sum('/connect/register' in c[1] for c in calls) == 1
    assert t.user_id == 'SYNTHETIC-COROS-USER' and t.refresh_token and 29 * 86400 < t.expires_at - dt.datetime.now().timestamp() <= 30 * 86400
    assert t.extra['issuer'] == 'https://mcpus.coros.com'


@pytest.mark.parametrize('bad', ['http://mcpus.coros.com', 'https://coros.com.evil.example', 'https://evilcoros.com', 'https://x@mcpus.coros.com', None])
def test_a_sign_in_address_outside_coros_is_refused(bad):
    p, _ = make(handler=lambda r: httpx.Response(200, json={'issuer': bad}))
    with pytest.raises(ConnectorError, match='not on coros.com'):
        p.authorize_url(HERE, 's', 'c')


def test_renewal_replaces_both_keys_and_an_outage_does_not_disconnect():
    p, _ = make(handler=lambda r: httpx.Response(200, json={'access_token': 'a2', 'refresh_token': 'r2', 'expires_in': 100}))
    n = p.refresh(T)
    assert (n.access_token, n.refresh_token, n.user_id, n.extra['client_id']) == ('a2', 'r2', 'u', 'c')
    p, _ = make(handler=lambda r: httpx.Response(503))
    assert p.refresh(T) is T
    p, _ = make(handler=lambda r: httpx.Response(400, json={'error': 'invalid_grant'}))
    with pytest.raises(ConnectorError):
        p.refresh(T)


def test_only_the_reading_tools_can_be_called():
    p, _ = make(handler=lambda r: pytest.fail('nothing may be sent'))
    with pytest.raises(ConnectorError, match='does not use'):
        p.call(T, 'deleteWorkout', {})


# ---------------------------------------------------------------- reading
def test_known_night_and_records_from_the_published_example():
    n = coros.nights('Sleep Overview\n\n2026-10-15\nSleep Score: 91\nDaily Sleep: 7h 57min (incl. naps)\nMain Sleep (asleep): 7h 57min\nAwake Time: 5 min\n'
                     'Main Sleep Window: 2026-10-15 00:28 - 2026-10-15 08:30\nNaps Total: 0 min\n\n2026-10-16\nSleep Score: --\n')
    assert n == [{'bed': dt.datetime(2026, 10, 15, 0, 28), 'wake': dt.datetime(2026, 10, 15, 8, 30), 'asleep_h': pytest.approx(7.95)}]
    rows, said = coros.records(text('Sport Records — 2026-09-19 to 2026-10-18 (1 records)\n\n1. Sport(9807) — 2026-10-03\n   Duration: 2:12:38 | Distance: 12.03 km\n'))
    assert (rows, said) == ([{'label': None, 'sport': 9807, 'date': '2026-10-03'}], 1)
    rows, _ = coros.records({'structuredContent': {'records': [{'labelId': 476001, 'sportType': 100, 'date': 20261003}]}})
    assert rows == [{'label': '476001', 'sport': 100, 'date': '2026-10-03'}]
    assert [coros._hours(x) for x in ('7h', '45 min', '', 'about 7h')] == [7, 0.75, None, None]


def test_first_check_then_only_what_is_new():
    calls = []
    p, box = make(calls)
    t = key(p)
    assert p.begin('acc', set(), 'Europe/Berlin') is None
    got = p.fetch(t, TODAY - dt.timedelta(days=30), TODAY)
    runs, sleep = [[i for i in got.items if i.kind == k] for k in ('activity', 'sleep')]
    assert got.errors == [] and len(runs) == len(demo.coros_runs(TODAY)) == 7 and len(sleep) == 28 and all(i.synthetic for i in got.items)
    d, x = demo.coros_runs(TODAY)[runs[0].id.removeprefix('coros-')]
    s = runs[0].summary
    assert (runs[0].date, s['sport'], s['time_s'], s['distance_m'], s['avg_hr'], s['start_local']) == (d.isoformat(), 'running', x['timer_s'], 5000.0, x['avg_hr'], '07:30')
    assert sleep[-1].summary['bed_local'] == '00:29' and sleep[-1].summary['wake_local'] == '08:30' and sleep[-1].date == '2026-12-29'
    assert p.begin('acc', set(), None) == 'COROS allows one check an hour'
    n = len(calls)
    p.known = {i.id for i in runs}
    assert [i for i in p.list_items(t, 'activity', TODAY - dt.timedelta(days=30), TODAY) if i.kind == 'activity'] == []
    assert len(calls) - n == 2 * 5                                   # the lists of 5 weeks (sign-on and call), not one file again


def test_a_busy_month_stops_before_the_quota_and_goes_on_the_next_day(monkeypatch):
    fit = coros.fit_files(json.loads(demo.coros_answer({'id': 1, 'method': 'tools/call', 'params': {
        'name': 'downloadActivityFitFiles', 'arguments': {'labelId': next(iter(demo.coros_runs(TODAY)))}}}, TODAY).text.split('data: ')[1])['result'])[0]
    import base64
    asked = []

    def lists(a):
        d = dt.datetime.strptime(a['startDate'], '%Y%m%d').date()
        end = dt.datetime.strptime(a['endDate'], '%Y%m%d').date()
        days = [d + dt.timedelta(days=i) for i in range((end - d).days + 1)]
        return text(f'({len(days) * 2} records)\n' + '\n'.join(f'{i}. Run — {x}\n labelId: {x:%m%d}{"ab"[k]} | sportType: 100' for i, (x, k) in enumerate(((x, k) for x in days for k in (0, 1)), 1)))

    def files(a):
        asked.append(a['labelId'])
        return {'content': [{'type': 'resource', 'resource': {'blob': base64.b64encode(fit).decode()}}]}
    p, box = make(handler=wire({'querySportRecords': lists, 'downloadActivityFitFiles': files}))
    p.owner = 'acc'
    now = [1_800_000_000.0]
    monkeypatch.setattr(coros, 'utc_now', lambda: now[0])
    start = TODAY - dt.timedelta(days=29)
    total = ((max(TODAY, dt.datetime.now(dt.timezone.utc).date()) - start).days + 1) * 2
    first = p.list_items(T, 'activity', start, TODAY)
    assert len(first) == len(asked) == 45 and 'follow by themselves' in p.problems[0]
    p.known = {i.id for i in first}
    now[0] += 3600
    assert p.list_items(T, 'activity', TODAY - dt.timedelta(days=3), TODAY) == []          # still within the 24 hours
    now[0] += 86400
    later = p.list_items(T, 'activity', TODAY - dt.timedelta(days=3), TODAY)                # the older ones are not forgotten
    assert len({i.id for i in first + later}) == min(total, 90)


def test_without_labels_the_files_of_a_day_are_taken_once():
    asked = []

    def files(a):
        asked.append(a)
        d, x = next(iter(demo.coros_runs(TODAY).values()))
        k = f'syn{d:%Y%m%d}'
        return json.loads(demo.coros_answer({'id': 1, 'method': 'tools/call', 'params': {'name': 'downloadActivityFitFiles', 'arguments': {'labelId': k}}}, TODAY)
                          .text.split('data: ')[1])['result']
    p, _ = make(handler=wire({'querySportRecords': lambda a: text('(1 records)\n1. Sport(100) — 2026-12-02\n Distance: 5 km') if a['startDate'] <= '20261202' <= a['endDate']
                              else text('(0 records)'), 'downloadActivityFitFiles': files}))
    p.owner = 'acc'
    got = p.list_items(T, 'activity', dt.date(2026, 12, 1), TODAY)
    assert len(got) == 1 and asked == [{'startDate': '20261202', 'endDate': '20261202', 'limit': 10}] and got[0].id.startswith('coros-2026-12-')
    p.known = {got[0].id}
    assert p.list_items(T, 'activity', dt.date(2026, 12, 1), TODAY) == [] and len(asked) == 1


def test_answers_that_are_not_understood_are_reported_not_guessed():
    p, _ = make(handler=wire({'querySportRecords': lambda a: text('Records (3 records): changed'), 'querySleepOverview': lambda a: text('2026-12-29\nMain Sleep: good')}))
    p.owner = 'acc'
    got = p.fetch(T, TODAY - dt.timedelta(days=3), TODAY)
    assert got.items == [] and len(got.errors) == 2 and all('does not understand yet' in e for e in got.errors)


def clock(monkeypatch, at=1_800_000_000.0):
    now = [at]
    monkeypatch.setattr(coros, 'utc_now', lambda: now[0])
    return now


ONE = lambda a: text('1. Run — 2026-12-30\n labelId: a1 sportType: 100')  # noqa: E731
SLEPT = lambda a: text('2026-12-29\nMain Sleep (asleep): 7h\nMain Sleep Window: 2026-12-29 00:10 - 2026-12-29 08:00')  # noqa: E731


def a_file():
    k = next(iter(demo.coros_runs(TODAY)))
    r = demo.coros_answer({'id': 1, 'method': 'tools/call', 'params': {'name': 'downloadActivityFitFiles', 'arguments': {'labelId': k}}}, TODAY)
    return json.loads(r.text.split('data: ')[1])['result']


def test_a_pause_from_coros_costs_no_workout():
    p, box = make(handler=wire({'querySportRecords': ONE, 'downloadActivityFitFiles': lambda a: {'isError': True, **text('Daily quota of 50 files reached')}}))
    p.owner = 'acc'
    assert p.list_items(T, 'activity', TODAY, TODAY) == [] and 'pause' in p.problems[0]
    assert p._state()['waiting'] == {} and p._state()['open']['activity'] == '2026-12-30'
    with pytest.raises(RateLimited):
        p.call(T, 'downloadActivityFitFiles', {})


def test_a_failed_list_does_not_hide_behind_a_night_that_worked():
    down = [True]
    p, _ = make(handler=wire({'querySportRecords': lambda a: {'isError': True, **text('internal')} if down[0] else ONE(a) if a['endDate'] >= '20261230' else text('(0 records)'),
                              'querySleepOverview': SLEPT, 'downloadActivityFitFiles': lambda a: a_file()}))
    p.owner = 'acc'
    got = p.fetch(T, TODAY - dt.timedelta(days=30), TODAY)
    assert [i.kind for i in got.items] == ['sleep'] and got.errors and p._state()['open'] == {'activity': '2026-11-30', 'sleep': None}
    down[0] = False
    asked = []
    call = p.call
    p.call = lambda t, tool, a: asked.append((tool, a.get('startDate'))) or call(t, tool, a)
    got = p.fetch(T, TODAY - dt.timedelta(days=3), TODAY)                 # the usual 3 days, but the missed month is asked again
    assert ('querySportRecords', '20261130') in asked and [i.kind for i in got.items] == ['activity', 'sleep'] and p._state()['open']['activity'] is None


def test_an_outage_of_days_loses_no_workout(monkeypatch):
    now, down = clock(monkeypatch), [True]
    tools = wire({'querySportRecords': ONE, 'downloadActivityFitFiles': lambda a: a_file()})

    def handle(r):
        return httpx.Response(503) if down[0] and b'downloadActivity' in r.content else tools(r)
    p, _ = make(handler=handle)
    p.owner = 'acc'
    for _ in range(12 * 10):
        assert p.list_items(T, 'activity', TODAY, TODAY) == []
        now[0] += 7200
    down[0] = False
    assert len(p.list_items(T, 'activity', TODAY, TODAY)) == 1 and p._state()['open']['activity'] is None


def test_a_workout_without_a_file_is_asked_for_less_often_and_given_up_with_a_message(monkeypatch):
    now, asked, said = clock(monkeypatch), [], []
    p, _ = make(handler=wire({'querySportRecords': ONE, **{k: (lambda a: asked.append(1) or {'isError': True, **text('not ready')})
                                                           for k in ('downloadActivityFitFiles', 'queryActivityFitFileDownloadUrls')}}))
    p.owner = 'acc'
    for _ in range(24 * 7):
        p.problems = []
        p.list_items(T, 'activity', TODAY, TODAY)
        said += [x for x in p.problems if 'in 5 days' in x]
        now[0] += 3600
    assert 2 * 20 <= len(asked) <= 2 * 25 and len(said) == 1 and p._state()['open']['activity'] is None


def test_links_are_used_when_the_file_is_not_in_the_answer_and_remembered(monkeypatch):
    import base64
    fit, seen = base64.b64decode(a_file()['content'][0]['resource']['blob']), []
    tools = wire({'querySportRecords': ONE, 'downloadActivityFitFiles': lambda a: {'isError': True, **text('client cannot receive files')},
                  'queryActivityFitFileDownloadUrls': lambda a: text(json.dumps({'files': [{'url': 'https://files.coros.com/a.fit?x=1&sig=2'}]}).replace('&', '\\u0026'))})

    def handle(r):
        seen.append(str(r.url) if r.method == 'GET' else json.loads(r.content).get('params', {}).get('name'))
        return httpx.Response(200, content=fit) if r.method == 'GET' else tools(r)
    p, _ = make(handler=handle)
    p.owner = 'acc'
    assert len(p.list_items(T, 'activity', TODAY, TODAY)) == 1 and 'https://files.coros.com/a.fit?x=1&sig=2' in seen
    assert len(p._state()['files']) == 2 and p._state()['by_link']                 # both calls count against the 50
    seen.clear()
    p.list_items(T, 'activity', TODAY, TODAY)
    assert 'downloadActivityFitFiles' not in seen


@pytest.mark.parametrize('url', ['https://vault.railway.internal/x.fit', 'http://files.coros.com/x', 'https://127.0.0.1/x', 'https://localhost/x', 'https://a@files.coros.com/x'])
def test_a_file_link_never_leads_into_the_server_network(url):
    assert not coros._public(url)


def test_a_name_that_resolves_inside_is_refused(monkeypatch):
    monkeypatch.setattr(coros.socket, 'getaddrinfo', lambda h, p: [(0, 0, 0, '', ('10.0.0.5', p))])
    assert not coros._public('https://files.example.com/x')
    monkeypatch.setattr(coros.socket, 'getaddrinfo', lambda h, p: [(0, 0, 0, '', ('8.8.8.8', p))])
    assert coros._public('https://files.example.com/x')


def test_the_same_file_twice_in_one_answer_is_one_workout():
    r = a_file()
    assert len(coros.fit_files({**r, 'structuredContent': {'files': r['content']}})) == 1


def test_a_day_with_a_missing_file_stays_open(monkeypatch):
    now, n = clock(monkeypatch), [0]

    def files(a):
        n[0] += 1
        r = a_file()
        if n[0] > 1:
            ks = list(demo.coros_runs(TODAY))[1]
            q = demo.coros_answer({'id': 1, 'method': 'tools/call', 'params': {'name': 'downloadActivityFitFiles', 'arguments': {'labelId': ks}}}, TODAY)
            r['content'] += json.loads(q.text.split('data: ')[1])['result']['content']
        return r
    p, _ = make(handler=wire({'querySportRecords': lambda a: text('(2 records)\n1. Sport(100) — 2026-12-30\n x\n2. Sport(100) — 2026-12-30\n y'), 'downloadActivityFitFiles': files}))
    p.owner = 'acc'
    assert len(p.list_items(T, 'activity', TODAY, TODAY)) == 1 and 'gave 1 of 2' in p.problems[0]
    now[0] += 3700
    assert len(p.list_items(T, 'activity', TODAY, TODAY)) == 2 and p._state()['open']['activity'] is None


def test_agreeing_later_fetches_everything_once_more():
    p, _ = make()
    t = key(p)
    p.begin('acc', set(), None)
    n = [i.id for i in p.fetch(t, TODAY - dt.timedelta(days=30), TODAY).items if i.kind == 'activity']
    assert p.begin('acc', set(n), None, True)                        # within the hour: it waits, but is not forgotten
    p._save(checked=0)
    assert p.begin('acc', set(n), None) is None
    assert [i.id for i in p.fetch(t, TODAY - dt.timedelta(days=30), TODAY).items if i.kind == 'activity'] == n
    assert p._state()['again'] is None


def test_consent_says_what_coros_really_does():
    from backend.atlas.connectors import pages
    said = ' '.join(pages.athlete_text(Coros(), 30))
    assert 'about once an hour' in said and 'within minutes' not in said and 'awakenings' not in said and 'never adds, changes or deletes' in said


# ---------------------------------------------------------------- the athlete's page
def test_athlete_connects_coros_and_the_data_arrives(ath):  # noqa: F811
    c, aid, drop = ath
    connect(c, drop, 'coros')
    e = live(c, aid, 'coros')
    assert e and e['export_id'] == f'live-{aid}-coros'
    items = c.get(f'/api/v3/connectors/athletes/{aid}/exports/{e["export_id"]}/items?kind=activity&days=60').json()['items']
    assert len(items) == 7
    html = c.get(drop).text
    row = html.split('id="app-coros"')[1].split('id="app-')[0]
    assert 'Connected: sends by itself' in row and 'Last problem' not in row
    runs = lambda: db().execute("SELECT COUNT(*) FROM connector_synced WHERE account_id LIKE '%:coros'").fetchone()[0]  # noqa: E731
    n = runs()
    c.post(f'{drop}/apps/coros/sync')
    assert runs() == n
    c.post(f'{drop}/apps/coros/disconnect')
    assert 'Connect COROS</a>' in c.get(drop).text and db().execute("SELECT COUNT(*) FROM connector_accounts").fetchone()[0] == 0


def test_connecting_again_does_not_reset_coros_limits(ath, monkeypatch):  # noqa: F811
    c, aid, drop = ath
    asked = []
    real = Coros.call
    monkeypatch.setattr(Coros, 'call', lambda self, t, tool, a: asked.append(tool) or real(self, t, tool, a))
    connect(c, drop, 'coros')
    n = len(asked)
    assert asked.count('downloadActivityFitFiles') == 7
    for _ in range(2):
        c.post(f'{drop}/apps/coros/disconnect')
        connect(c, drop, 'coros')
    assert len(asked) == n
    c.get(f'/api/v3/connectors/athletes/{aid}/coros/health')
    assert len(asked) == n


def test_two_looks_at_once_renew_the_key_once(ath, monkeypatch):  # noqa: F811
    import threading
    import time
    from backend.atlas.connectors import vault
    c, aid, drop = ath
    connect(c, drop, 'coros')
    con = db()
    a = con.execute('SELECT id, tokens FROM connector_accounts').fetchone()
    con.execute('UPDATE connector_accounts SET tokens=?', (vault.seal({**vault.open_(a['tokens'], a['id']), 'expires_at': 1.0}, a['id']),))
    con.commit()
    renewed, real = [], Coros.refresh

    def slow(self, t):
        renewed.append(t.refresh_token)
        time.sleep(0.3)
        return real(self, t)
    monkeypatch.setattr(Coros, 'refresh', slow)
    ts = [threading.Thread(target=c.get, args=(f'/api/v3/connectors/athletes/{aid}/coros/health',)) for _ in range(3)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(renewed) == 1 and db().execute('SELECT status FROM connector_accounts').fetchone()[0] == 'connected'


def test_the_same_run_through_intervals_is_not_filed_twice(ath, monkeypatch):  # noqa: F811
    c, aid, drop = ath
    connect(c, drop, 'coros')
    x = c.get(f'/api/v3/connectors/athletes/{aid}/exports/live-{aid}-coros/items?kind=activity&days=60').json()['items'][0]
    from backend.atlas.connectors.intervals import Intervals
    from backend.atlas.connectors.base import Item
    twin = Item('icu-1', 'activity', x['date'], 'twin', dict(x['summary']), {'id': 1}, True)
    monkeypatch.setattr(Intervals, 'list_items', lambda self, t, kind, a, b, cached=None: [twin] if kind == 'activity' else [])
    connect(c, drop, 'intervals')
    e = live(c, aid, 'intervals')
    assert e is None or 'icu-1' not in {i['id'] for i in c.get(f'/api/v3/connectors/athletes/{aid}/exports/live-{aid}-intervals/items?kind=activity&days=60').json()['items']}


def test_coach_window_does_not_spend_the_athletes_files(ath):  # noqa: F811
    c, aid, drop = ath
    connect(c, drop, 'coros')
    r = c.get(f'/api/v3/connectors/athletes/{aid}/coros/items?kind=activity')
    assert r.status_code == 422 and 'own Atlas' in r.json()['detail']


def test_coros_out_of_reach_gives_a_page_not_an_error(ath, monkeypatch):  # noqa: F811
    c, aid, drop = ath
    monkeypatch.delenv('ATLAS_CONNECTORS_DEMO')
    monkeypatch.setattr(Coros, 'authorize_url', lambda *a: (_ for _ in ()).throw(ConnectorError('COROS could not be reached.')))
    r = c.get(f'{drop}/apps/coros/go', follow_redirects=False)
    assert r.status_code == 502 and 'could not be reached' in r.text and 'Back to my Atlas' in r.text


def test_athlete_page_has_no_strava_and_says_how_trainingpeaks_works(ath):  # noqa: F811
    c, aid, drop = ath
    for path in (drop, f'{drop}/wearables', f'{drop}/apps/intervals', f'{drop}/apps/coros'):
        assert 'strava' not in c.get(path).text.lower(), path
    assert c.get(f'{drop}/apps/strava').status_code == 404
    assert c.get(f'{drop}/apps/strava/go', follow_redirects=False).headers['location'] == f'{drop}#apps'
    row = c.get(drop).text.split('id="app-trainingpeaks"')[1].split('</div></div>')[0]
    assert 'does not let new apps connect' in row and 'Workout Files' in row and 'href="#any-file"' in row and 'appgo' not in row
