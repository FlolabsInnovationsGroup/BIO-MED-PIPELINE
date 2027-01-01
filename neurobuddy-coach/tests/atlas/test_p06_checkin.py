"""How the stored answers of the P06 check-in are scored. The check-in itself was removed from the app (owner 2027-01-01,
test_p06_removed.py); checkin.py is kept because the answers athletes gave before stay stored."""
import pytest

from backend.atlas import checkin
from backend.atlas.adapter_base import AdapterInputError


def _all(v):
    return {i: v for i in checkin.ALL_SCALED}


def test_known_answers():
    a = {i: 0 for i in checkin.ALL_SCALED}
    for w in ('panicky', 'anxious', 'worried', 'nervous'):
        a[checkin._bid(w)] = 3                     # tension 12
    for w in ('lively', 'energetic', 'active', 'alert'):
        a[checkin._bid(w)] = 2                     # vigour 8
    a['brums_tired'] = 4                           # fatigue 4
    a.update({'dass_1': 3, 'dass_12': 2})          # stress raw 5
    a.update({'who5_1': 5, 'who5_2': 4, 'who5_3': 3})   # raw 12 -> 48 %
    a.update({'mot_drive': 9, 'mot_enjoy': 6, 'mot_purpose': 3, 'load_demand': 8, 'life_pressure': 4})
    v = checkin.scores(a)
    assert v['brums.tension'] == 12 and v['brums.vigour'] == 8 and v['brums.fatigue'] == 4 and v['brums.depression'] == 0
    assert v['brums.tmd'] == 12 + 4 - 8
    assert v['dass.stress_raw'] == 5 and v['who5.pct'] == 48
    assert v['atlas.motivation'] == 6 and v['atlas.demand'] == 6 and v['atlas.mindset'] == 0


def test_catalogue_matches_the_published_scales():
    assert len(checkin.BRUMS_ORDER) == 24 and set(checkin.BRUMS_ORDER) == set(checkin.BRUMS_KEY)
    assert all(len(w) == 4 for _, w in checkin.BRUMS_SUBSCALES.values())
    assert [i for i, _ in checkin.DASS_STRESS] == ['dass_1', 'dass_6', 'dass_8', 'dass_11', 'dass_12', 'dass_14', 'dass_18']
    assert len(checkin.WHO5) == 5 and len(checkin.WHO5_SCALE) == 6 and len(checkin.DASS_SCALE) == 4


def test_answers_are_checked():
    with pytest.raises(AdapterInputError, match='not answered'):
        checkin.clean_answers({}, {'open_workload': 'ok'})
    with pytest.raises(AdapterInputError, match='0 to 3'):
        checkin.clean_answers({**_all(1), 'dass_1': 4}, {'open_workload': 'ok'})
    with pytest.raises(AdapterInputError, match='first written question'):
        checkin.clean_answers(_all(1), {})
    a, t = checkin.clean_answers(_all('2'), {'open_workload': '  fine \r\n thanks ', 'open_coach': None})
    assert a['who5_1'] == 2 and t['open_workload'] == 'fine \n thanks' and t['open_coach'] == ''
