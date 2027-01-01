"""P07 days from nutrition apps (owner 2026-12-14): Google Health, Intervals.icu, Cronometer CSV, Apple Health export.
SYNTHETIC data only: the demo transports and fixtures/nutrition_apps/ (made by scripts/make_nutrition_app_fixtures.py)."""
import datetime as dt
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from backend.atlas import nutrition, nutrition_apps as na
from backend.atlas.connectors import demo, googlehealth
from backend.atlas.connectors.base import TokenSet
from test_atlas_api import cli, wait  # noqa: F401
from test_connector_autosync import _demo_env, connect, db  # noqa: F401

FX = Path(__file__).resolve().parents[2] / 'backend' / 'atlas' / 'fixtures' / 'nutrition_apps'
AD = nutrition.ADAPTER
TODAY = dt.date.today()


# ------------------------------------------------------------------ units and day totals
def test_units_known_answers():
    assert na.convert(400, 'IU', 'vit_d_ug') == pytest.approx(10.0)          # 40 IU = 1 µg
    assert na.convert(9000, 'IU', 'vit_a_ug') is None                        # IU of vitamin A depends on the form: not guessed
    assert na.convert(4184, 'kJ', 'energy_kcal') == pytest.approx(1000)
    assert na.convert(250, 'mcg', 'vit_b12_ug') == 250 and na.convert(0.016, 'g', 'iron_mg') == pytest.approx(16)
    assert na.convert(1.5, 'L', 'fluid_ml') == 1500 and na.convert(12, '%', 'iron_mg') is None
    assert na.convert(-1, 'mg', 'iron_mg') is None


def test_ten_percent_rule_and_one_app_per_day():
    logs = [{'app': 'A', 'values': {'energy_kcal': 950, 'iron_mg': 10}}, {'app': 'A', 'values': {'energy_kcal': 50}}]
    tot, unk, _, _ = na.day_totals(logs)
    assert tot['iron_mg'] == 10 and 'iron_mg' not in unk                    # 5 % of the energy without iron: kept
    logs.append({'app': 'A', 'values': {'energy_kcal': 200}})               # now 250/1200 = 21 % without iron
    tot, unk, _, _ = na.day_totals(logs)
    assert 'iron_mg' not in tot and 'iron_mg' in unk
    two = [{'app': 'MFP', 'values': {'energy_kcal': 2400}}, {'app': 'Fitbit', 'values': {'energy_kcal': 2300}},
           {'app': 'Water app', 'values': {'fluid_ml': 2000}}]
    tot, _, notes, used = na.day_totals(two)
    assert used == 'MFP' and tot['energy_kcal'] == 2400 and tot['fluid_ml'] == 2000 and 'Fitbit left out' in notes[0]


def test_csv_without_units_is_not_guessed():
    cols = na.csv_columns(['Date', 'Calories', 'Fiber', 'Sodium (mg)', 'Vitamin C (%)'])
    assert {k for k, _ in cols.values()} == {'energy_kcal', 'sodium_mg'}


# ------------------------------------------------------------------ file readers
def test_cronometer_daily_summary_known_answers():
    route, days, notes = na.read_csv('cronometer_dailysummary_SYNTHETIC.csv',
                                     (FX / 'cronometer_dailysummary_SYNTHETIC.csv').read_bytes(), dt.date(2026, 11, 8))
    assert route == 'cronometer' and sorted(days)[0] == '2026-11-01' and '2026-11-08' not in days   # today: not finished
    e = days['2026-11-04']
    t = e['app_totals']
    assert t['vit_d_ug'] == pytest.approx(10.0) and 'vit_a_ug' not in t          # 400 IU D -> 10 µg; A in IU left out
    assert t['iron_mg'] == pytest.approx(16.4) and t['total_water_ml'] == 3180 and 'fluid_ml' not in t
    assert 'selenium_ug' in e['app_unknown'] and e['synthetic']                   # empty cell = unknown, never zero
    assert any('not completed' in n for n in days['2026-11-03']['app']['notes'])
    assert na.looks_like_nutrition_csv((FX / 'cronometer_dailysummary_SYNTHETIC.csv').read_bytes()[:4000])


def test_apple_health_dietary_records():
    days, _ = na.read_apple_health((FX / 'apple_health_export_SYNTHETIC.xml').read_bytes(), dt.date(2026, 11, 10), synthetic=True)
    assert sorted(days) == [f'2026-11-0{i}' for i in range(1, 6)]
    e = days['2026-11-03']
    assert e['app_totals']['energy_kcal'] == pytest.approx(2700)                    # the MyFitnessPal snack is not added
    assert e['app_totals']['fluid_ml'] == 2250 and e['app']['apps'] == ['Cronometer']
    assert e['body_mass_kg'] == pytest.approx(70.7) and 'MyFitnessPal left out' in e['app']['notes'][0]


# ------------------------------------------------------------------ the P07 adapter reads app days
def test_app_day_values_known_answers():
    e = na.entry('2026-12-01', 'googlehealth', {'energy_kcal': 2800, 'carb_g': 350, 'protein_g': 140, 'fat_g': 90,
                                                'fluid_ml': 2500, 'caffeine_mg': 210}, ['iron_mg'], apps=['MyFitnessPal'],
                 logs=9, notes=[], body_mass_kg=70)
    v, notes, _ = AD.values_for(AD.clean(e))
    assert v['diet.energy_kcal_per_kg'] == pytest.approx(40) and v['diet.carb_g_per_kg'] == pytest.approx(5)
    assert v['diet.protein_g_per_kg'] == pytest.approx(2) and v['diet.fat_pct_energy'] == pytest.approx(90 * 9 / 2800 * 100)
    assert v['diet.fluid_ml'] == 2500 and v['diet.caffeine_mg_per_kg'] == pytest.approx(3)
    assert v['diet.iron_mg'] is None and any('Iron' in n for n in notes)
    no_w = dict(e, body_mass_kg=None)
    v2, notes2, _ = AD.values_for(AD.clean(no_w))
    assert v2['diet.carb_g_per_kg'] is None and v2['diet.carb_g'] == 350 and any('weigh-in' in n for n in notes2)


def test_typed_days_still_need_weight_and_foods():
    from backend.atlas.adapter_base import AdapterInputError
    with pytest.raises(AdapterInputError, match='Body weight'):
        AD.clean({'foods': [{'fdc_id': '173944', 'grams': 10}]})
    with pytest.raises(AdapterInputError, match='Kind of day'):
        AD.clean({'body_mass_kg': 70, 'day_type': 'not_given', 'foods': [{'fdc_id': '173944', 'grams': 10}]})


# ------------------------------------------------------------------ Google Health: provider and the athlete's sign-in
def test_google_health_reads_logs_drinks_and_weight(monkeypatch):
    monkeypatch.setenv('ATLAS_GOOGLEHEALTH_CLIENT_ID', 'id')
    monkeypatch.setenv('ATLAS_GOOGLEHEALTH_CLIENT_SECRET', 'secret')
    calls = []
    p = googlehealth.GoogleHealth(demo.transport('googlehealth', calls=calls))
    url = urlparse(p.authorize_url('https://atlas.test/cb', 'st', 'chal'))
    q = parse_qs(url.query)
    assert url.netloc == 'accounts.google.com' and q['access_type'] == ['offline'] and q['code_challenge_method'] == ['S256']
    assert set(q['scope'][0].split()) == set(googlehealth.SCOPES)          # read-only scopes, nothing else
    t = p.exchange_code(demo.DEMO_CODE, 'https://atlas.test/cb', 'verifier')
    assert t.user_id == 'SYNTHETIC-GH-USER' and t.refresh_token
    days, _ = p.nutrition_days(t, TODAY - dt.timedelta(days=5), TODAY - dt.timedelta(days=1))
    assert len(days) == 5 and TODAY.isoformat() not in days
    e = days[(TODAY - dt.timedelta(days=1)).isoformat()]
    assert e['app']['apps'] == ['MyFitnessPal'] and e['app']['logs'] == 4 and e['synthetic']
    assert e['app_totals']['fluid_ml'] >= 1500 and e['app_totals']['iron_mg'] > 5 and e['body_mass_kg']
    flt = [parse_qs(urlparse(u).query).get('filter', [''])[0] for _, u in calls if 'nutrition-log' in u]
    assert flt and 'nutrition_log.interval.civil_start_time >=' in flt[0]


def test_google_health_log_needs_the_nutrition_scope(monkeypatch):
    import httpx
    monkeypatch.setenv('ATLAS_GOOGLEHEALTH_CLIENT_ID', 'id')
    monkeypatch.setenv('ATLAS_GOOGLEHEALTH_CLIENT_SECRET', 'secret')
    tr = httpx.MockTransport(lambda r: httpx.Response(200, json={'access_token': 'a', 'expires_in': 3600, 'scope': googlehealth.SCOPES[1]}))
    with pytest.raises(Exception, match='nutrition'):
        googlehealth.GoogleHealth(tr).exchange_code('c', 'https://x/cb', 'v')


@pytest.fixture()
def ath(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Nutrition apps (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Eater'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P07', 'module_id': 'intake', 'baselines': 2}], 'note': ''}).json()['link']
    return cli, aid, link[link.index('/drop/'):]


def p07_trials(c, aid):
    return sorted(c.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P07&module_id=intake').json()['trials'],
                  key=lambda t: t['date'])


def entry_of(c, aid, t):
    f = next(x for x in t['files'] if x['filename'].endswith('.json'))
    return json.loads(c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{f["id"]}/file').content)


def run_p07(c, aid, trials, edit_last=None):
    """What the coach's Import does with each trial: a shelf with the entry's protocol, the entry file, then the run."""
    for i, t in enumerate(trials):
        doc = entry_of(c, aid, t)
        form = doc.pop('atlas_form')
        if edit_last and i == len(trials) - 1:
            edit_last(doc)
        sh = c.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P07', 'module_id': 'intake', 'role': t['role'],
                                             'protocol': form['protocol'], 'label': form['label'], 'measurement_date': t['date']}).json()
        r = c.post(f'/api/v3/shelves/{sh["id"]}/files', files=[('uploads', (f'intake_entry_{i}.json', json.dumps(doc).encode()))])
        assert r.status_code == 201, r.text
    job = c.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P07', 'module_id': 'intake', 'params': {}}).json()
    j = wait(c, f'/api/v3/jobs/{job["id"]}', timeout=120)
    assert j['status'] == 'completed', j
    rid = j['report_ids'][0]
    return ({e['metric_id']: e for e in c.get(f'/api/v3/reports/{rid}/evidence').json()['evidence']},
            c.get(f'/api/v3/reports/{rid}/html').text)


def test_athlete_connects_google_health_and_days_reach_p07(ath):
    c, aid, drop = ath
    page = c.get(f'{drop}/apps/googlehealth')
    assert page.status_code == 200 and 'vitamins, minerals' in page.text and 'last 14 days' in page.text
    connect(c, drop, 'googlehealth')
    ts = p07_trials(c, aid)
    assert len(ts) == 14 and TODAY.isoformat() not in [t['date'] for t in ts]
    assert [t['role'] for t in ts] == ['baseline'] * 13 + ['testing']          # oldest are baselines, newest the test
    doc = entry_of(c, aid, ts[-1])
    assert doc['atlas_form']['protocol'] == 'app_googlehealth' and doc['app']['apps'] == ['MyFitnessPal']
    with db() as con:
        a = con.execute("SELECT * FROM connector_accounts WHERE provider='googlehealth'").fetchone()
        assert json.loads(a['last_sync_note'])['new'] == {'nutrition': 14}
        assert 'syn-gh-token' not in a['tokens']
    # the next check sends nothing new: each day goes once per version
    with db() as con:
        con.execute("UPDATE connector_accounts SET last_sync_at=NULL WHERE provider='googlehealth'")
        con.commit()
    c.post(f'/api/v3/connectors/athletes/{aid}/googlehealth/sync')
    assert len(p07_trials(c, aid)) == 14
    # the coach cannot start it from the coach window: the athlete connects it
    assert c.post(f'/api/v3/connectors/athletes/{aid}/googlehealth/start', json={'consent': True}).status_code == 422

    # run P07 on the last 5 days; the test day had far less carbohydrate -> flagged against the athlete's own app days
    def low_carb(doc):
        doc['app_totals']['carb_g'] = 120
    ev, html = run_p07(c, aid, ts[-5:], edit_last=low_carb)
    assert ev['diet.carb_g_per_kg']['baseline_n'] == 4 and ev['diet.carb_g_per_kg']['flag'] == 'below_personal_range'
    assert ev['diet.fluid_ml']['baseline_n'] == 4
    assert 'Google Health' in html and 'MyFitnessPal' in html and 'not USDA' in html and 'SYNTHETIC' in html
    assert 'apps count this vitamin in different ways' in html and 'Drinks and water logged' in html


def test_intervals_sends_macros_as_p07_days(ath):
    c, aid, drop = ath
    connect(c, drop, 'intervals')
    ts = [t for t in p07_trials(c, aid) if not t['source'].endswith(' weigh-in')]              # the weights of those days are days of their own
    assert len(ts) == 14 and entry_of(c, aid, ts[-1])['atlas_form']['protocol'] == 'app_intervals'
    assert sorted(t['role'] for t in ts) == ['baseline'] * 13 + ['testing']
    e = entry_of(c, aid, ts[-1])
    assert set(e['app_totals']) == {'energy_kcal', 'carb_g', 'protein_g', 'fat_g'} and e['body_mass_kg']


def test_cronometer_csv_and_apple_export_in_the_any_file_box(ath):
    c, aid, drop = ath
    r = c.post(drop + '/auto', files=[('upload', ('cronometer_dailysummary_SYNTHETIC.csv',
                                                    (FX / 'cronometer_dailysummary_SYNTHETIC.csv').read_bytes()))])
    assert r.status_code in (200, 201, 303), r.text
    ts = p07_trials(c, aid)
    assert len(ts) == 8 and entry_of(c, aid, ts[0])['atlas_form']['protocol'] == 'app_cronometer'   # all 8 days are in the past
    again = c.post(drop + '/auto', files=[('upload', ('cronometer_dailysummary_SYNTHETIC.csv',
                                                      (FX / 'cronometer_dailysummary_SYNTHETIC.csv').read_bytes()))])
    assert again.status_code in (200, 201, 303) and len(p07_trials(c, aid)) == 8               # same file again: nothing new
    r = c.post(drop + '/auto', files=[('upload', ('apple_health_export_SYNTHETIC.xml', (FX / 'apple_health_export_SYNTHETIC.xml').read_bytes()))])
    # run-all check 2026-12-14: an export.xml saved under another name was filed but the athlete was told "Not received"
    assert r.status_code == 201 and 'Not received' not in r.text and 'weigh-in' in r.text, r.text[:400]
    ts = p07_trials(c, aid)
    apple = [t for t in ts if entry_of(c, aid, t)['atlas_form']['protocol'] == 'app_applehealth']
    assert len(apple) == 5
