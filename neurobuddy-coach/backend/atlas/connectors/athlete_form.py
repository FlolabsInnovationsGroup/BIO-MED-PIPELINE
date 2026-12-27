"""The athlete's form (owner 2026-12-11): one page, linked in the instruction email, for everything no app can send.

One section per part of the athlete's plan. A typed section is saved as the SAME entry JSON the coach's entry form
writes (v2/atlas.js buildEntry), so the adapters read it unchanged; a file section keeps the file as the drop page does.
Either way it lands in the athlete's folder (athlete_inbox) on the right shelf, as a baseline until the planned number
is reached, then as the test. The coach's Import files it like any other trial.

Plain HTML, no script (the drop page's strict CSP): food names and cities are matched on the server when the athlete
presses Send, and the athlete picks from the matches on a check page before anything is saved.
"""
from __future__ import annotations

import datetime as dt
import re
from html import escape

from .. import adapters, foods, places
from . import athlete_folder

FORM_TAG = 'atlas_form'      # key in the entry JSON with the shelf's protocol and label; removed before filing
FOOD_ROWS = 8


class FormError(ValueError):
    pass


def _opts(pid, mid, key):
    a = adapters.get(pid, mid)
    return (getattr(a, 'entry_options', None) or {}).get(key) or []


# (field id, label, kind, extra). kinds: num (lo, hi, step) · text (maxlen) · time · select (options [(value, label)])
# · rate (lo, hi, anchors) · file (accept, required) · food · place. A trailing '?' on the label means optional.
def fields(key: str) -> list[tuple]:
    pid, mid = key.split('/')
    if key == 'P04/strength':
        ex = [(x['id'], x['label']) for x in _opts(pid, mid, 'exercises')] + [('other', 'Other (name it below)')]
        return [('exercise', 'Exercise', 'select', ex), ('other', 'Other exercise name?', 'text', 30),
                ('weight', 'Weight (kg). Pull-ups, chin-ups, dips: the added weight', 'num', (0, 600, 0.5)),
                ('reps', 'Reps?', 'num', (1, 100, 1))]
    if key == 'P04/sprint':
        return [('distance', 'Distance (m)', 'num', (5, 400, 0.5)), ('time', 'Time (s)', 'num', (0.5, 60, 0.01)),
                ('video', 'Video from the side, camera still, 60 frames/s or more', 'file', (athlete_folder.VIDEO, True)),
                ('start', 'Start?', 'select', [(x, x) for x in _opts(pid, mid, 'starts')]),
                ('timing', 'Timing?', 'select', [(x, x) for x in _opts(pid, mid, 'timings')]),
                ('bm', 'Body mass (kg)?', 'num', (30, 200, 0.1)), ('height', 'Height (m)?', 'num', (1.2, 2.3, 0.01))]
    if key == 'P04/endurance':
        return [('km', 'Distance (km)', 'num', (0.1, 300, 0.01)), ('dur', 'Time (h:mm:ss or mm:ss)', 'time', None),
                ('video', 'Video from the side, camera still at hip height', 'file', (athlete_folder.VIDEO, True)),
                ('effort', 'Effort?', 'select', [(x, x.replace('_', ' ')) for x in _opts(pid, mid, 'efforts')]),
                ('surface', 'Surface?', 'select', [(x, x) for x in _opts(pid, mid, 'surfaces')]),
                ('hr', 'Mean heart rate (bpm)?', 'num', (60, 225, 1))]
    if key == 'P05/wellness':
        return [(x['id'], x['label'], 'rate', (1, 5, x['anchors'])) for x in _opts(pid, mid, 'items')]
    if key == 'P05/soreness':
        return [(x['id'], x['label'] + ('' if x['required'] else '?'), 'rate', (0, 10, '0 not sore at all - 10 severely sore'))
                for x in _opts(pid, mid, 'items')]
    if key == 'P05/perceived_recovery':
        return [('prs', 'How recovered do you feel?', 'rate', (0, 10, '0 very poorly recovered - 5 adequately - 10 very well recovered'))]
    if key == 'P05/sleep':
        return [('bed', 'Bedtime', 'clock', None), ('wake', 'Wake time', 'clock', None),
                ('sleep', 'Hours asleep (h:mm)?', 'time', None), ('quality', 'Sleep quality?', 'rate', (1, 5, '1 poor - 5 excellent'))]
    if key == 'P07/intake':
        return [('bm', 'Body weight (kg), in the morning after the toilet, before eating', 'num', (25, 250, 0.1)),
                ('bf', 'Body fat %?', 'num', (2, 60, 0.1)),
                ('bfm', 'Body fat measured by?', 'select', [(x['id'], x['label']) for x in _opts(pid, mid, 'bf_methods')]),
                ('daytype', 'Kind of day', 'select', [(x, x.capitalize() + ' day') for x in _opts(pid, mid, 'day_types')]),
                ('food', 'Foods eaten this day: name and grams', 'food', None)]
    if key == 'P08/conditions':
        return [('place', 'City where you trained or competed?', 'place', None), ('sesstime', 'Session time (local)?', 'clock', None),
                ('setting', 'Setting', 'select', [(x, x.capitalize()) for x in _opts(pid, mid, 'settings')]),
                ('temp', 'Air temperature (°C); leave empty and the Atlas looks it up?', 'num', (-50, 60, 0.1)),
                ('rh', 'Relative humidity (%)?', 'num', (0, 100, 1)),
                ('from', 'Flight today or yesterday: from city?', 'place', None), ('dep', 'Departure (local)?', 'datetime', None),
                ('to', 'Flight: to city?', 'place', None), ('arr', 'Arrival (local)?', 'datetime', None),
                ('jl', 'Jet lag (0 none - 10 severe)?', 'num', (0, 10, 1))]
    if key == 'P09/injury_screen':
        return [(x['id'], f"{x['label']} ({x['unit']})?", 'num', (x['min'], x['max'], 'any')) for x in _opts(pid, mid, 'fields')] + [
            ('device', 'Device / set-up?', 'text', 80), ('prev', 'Previous injury?', 'text', 300)]
    if key == 'P11/event':
        return [('sport', 'Sport', 'select', [(x['id'], x['label']) for x in _opts(pid, mid, 'sports')]),
                ('event', 'Event (e.g. 5000 m, 100 m freestyle, back squat)', 'text', 60),
                ('dist', 'Distance (m)?', 'num', (1, 1e6, 'any')), ('time', 'Time (h:mm:ss, mm:ss or seconds)?', 'time', None),
                ('kg', 'Weight lifted (kg)?', 'num', (0, 600, 0.5)), ('reps', 'Reps?', 'num', (1, 50, 1)),
                ('video', 'Video of the movement, side view?', 'file', (athlete_folder.VIDEO, False))]
    part = athlete_folder.part(pid, mid)
    if part and part['mode'] == 'file':          # file-only parts: the file is all there is
        many = key == 'P05/sleep_study'
        return [('file', 'The signal EDF and the scored hypnogram' if many else part['what'], 'file', (part['accept'], True))]
    return []


TYPED = ('P04/strength', 'P04/sprint', 'P04/endurance', 'P05/wellness', 'P05/soreness', 'P05/perceived_recovery', 'P05/sleep',
         'P07/intake', 'P08/conditions', 'P09/injury_screen', 'P11/event')


def sections(plan: dict | None) -> list[dict]:
    """The parts on this athlete's form: the plan's parts (all of them when there is no plan yet). A part a connected app
    already fills stays on the form (owner 2026-12-13), marked with what the app sent; P06 is its own check-in page."""
    asked = {f"{i['pipeline_id']}/{i['module_id']}": i for i in (plan or {}).get('items', [])}
    out = []
    for sh in athlete_folder.shelves():
        for x in sh['parts']:
            key = f"{x['pipeline_id']}/{x['module_id']}"
            if asked and key not in asked:
                continue
            if x['mode'] != 'checkin' and not fields(key):
                continue
            out.append({**x, 'key': key, 'pipeline_name': sh['name'], 'typed': key in TYPED,
                        'baselines': (asked.get(key) or {}).get('baselines') or 2})
    return out


def fed_note(fed: list[dict]) -> str:
    """Owner 2026-12-13: the marker on a part a connected app already fills: which app, how much, the newest date."""
    if not fed:
        return ''
    got = '; '.join(f"{x['name']}: {x['n']} {x['unit']}" + (f", newest {x['newest'][:10]}" if x.get('newest') else '') for x in fed)
    return (f'<p class="fed"><b>&#10003; Already sent by your app.</b> {escape(got)}. Your coach gets these by themselves. '
            'Fill in or upload below only what the app missed.</p>')


def export_upload(token: str, s: dict) -> str:
    """Parts an app can fill (sleep, weigh-ins, workouts) also take the app's export file here, as on the folder page."""
    if s['mode'] not in ('export', 'mixed') or not s.get('accept'):
        return ''
    from .drop_page import _plus
    accept = ','.join(e for e in s['accept'].split(',') if not athlete_folder.is_video('x' + e))
    names = ', '.join(athlete_folder.EXPORT_SOURCES.get(s.get('kind') or '', ())[:4])
    return (f'<div class="orfile"><p class="small"><b>Or upload your app\'s export file</b>{(" (" + escape(names) + ", ...)") if names else ""}. '
            'It holds many days at once; your coach\'s Import sorts them.</p>'
            + _plus(f'/drop/{token}/{s["pipeline_id"]}/{s["module_id"]}', accept, 'Choose the export file', small=True,
                    extra='<input type="hidden" name="back" value="form">') + '</div>')


# ------------------------------------------------------------------ reading the answers
def _num(form, fid, label, lo, hi, required):
    raw = str(form.get(fid) or '').strip().replace(',', '.')
    if not raw:
        if required:
            raise FormError(f'Type {label.rstrip("?").split(".")[0].lower()}.')
        return None
    try:
        x = float(raw)
    except ValueError:
        raise FormError(f'{label.rstrip("?")}: "{raw[:20]}" is not a number.') from None
    if not lo <= x <= hi:
        raise FormError(f'{label.rstrip("?").split(".")[0]}: between {lo:g} and {hi:g}.')
    return int(x) if x == int(x) and abs(x) < 1e9 else x


def seconds(text: str) -> float | None:
    t = (text or '').strip()
    if not t:
        return None
    if not re.fullmatch(r'\d+(:\d{1,2}){0,2}(\.\d+)?', t):
        raise FormError(f'"{t[:20]}" is not a time: write h:mm:ss, mm:ss or seconds.')
    parts = [float(p) for p in t.split(':')]
    s = 0.0
    for p in parts:
        s = s * 60 + p
    if s <= 0:
        raise FormError('The time must be more than 0.')
    return round(s, 2)


def _day(form, today: dt.date) -> str:
    try:
        d = dt.date.fromisoformat(str(form.get('date') or ''))
    except ValueError:
        raise FormError('Enter the date.') from None
    if not dt.date(2000, 1, 1) <= d <= today:
        raise FormError('The date cannot be in the future.')
    return d.isoformat()


def _clock(form, fid, label, required):
    v = str(form.get(fid) or '').strip()
    if not v:
        if required:
            raise FormError(f'Enter the {label.lower()}.')
        return None
    if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', v):
        raise FormError(f'{label}: use hh:mm.')
    return v


def _slug(s: str, n: int) -> str:
    return re.sub(r'[^a-z0-9]+', '_', (s or '').lower()).strip('_')[:n]


def food_rows(form) -> list[dict]:
    rows = []
    for i in range(FOOD_ROWS):
        name = str(form.get(f'food{i}') or '').strip()[:120]
        g = str(form.get(f'grams{i}') or '').strip()
        if not name and not g:
            continue
        if not name:
            raise FormError(f'Food row {i + 1}: name the food.')
        try:
            grams = float(g.replace(',', '.'))
        except ValueError:
            raise FormError(f'Type the grams of {name}.') from None
        if not 0 < grams <= 5000:
            raise FormError(f'{name}: grams between 1 and 5000.')
        rows.append({'i': i, 'name': name, 'grams': grams, 'fdc_id': str(form.get(f'fdc{i}') or '')})
    return rows


def unresolved(key: str, form) -> dict:
    """Food names and cities still to pick from the matches: {field: [(id, label), ...]}. Empty = ready to save."""
    need = {}
    if key == 'P07/intake':
        for r in food_rows(form):
            if not r['fdc_id'] or foods.get(r['fdc_id']) is None:
                hits = foods.search(r['name'], 6)
                if not hits:
                    raise FormError(f'No food in the list matches "{r["name"]}". Try fewer or other words, e.g. "rice cooked".')
                need[f'fdc{r["i"]}'] = [(h['fdc_id'], h['name']) for h in hits]
    if key == 'P08/conditions':
        for f in ('place', 'from', 'to'):
            q = str(form.get(f) or '').strip()
            if q and not str(form.get(f + '_id') or ''):
                hits = places.search(q, 6)
                if not hits:
                    raise FormError(f'No city matches "{q}" (cities with 15,000+ people). Try the nearest larger city.')
                need[f + '_id'] = [(str(h['geonameid']), h['label']) for h in hits]
    return need


def build(key: str, form, today: dt.date, weather=None) -> tuple[dict, str, str]:
    """The answers of one typed section -> (entry JSON, protocol, shelf label), as the coach's form builds them."""
    date = _day(form, today)
    f = {x[0]: x for x in fields(key)}

    def num(fid, required=None):
        _, label, _, (lo, hi, _) = f[fid]
        return _num(form, fid, label, lo, hi, (not label.endswith('?')) if required is None else required)

    def sel(fid, default=''):
        v = str(form.get(fid) or default)
        ok = [o[0] for o in f[fid][3]]
        if v not in ok:
            raise FormError(f'{f[fid][1].rstrip("?")}: pick one from the list.')
        return v

    def rate(fid):
        _, label, _, (lo, hi, _) = f[fid]
        return _num(form, fid, label, lo, hi, not label.endswith('?'))

    if key == 'P04/strength':
        ex = sel('exercise')
        if ex == 'other':
            name = _slug(str(form.get('other') or ''), 33)
            if not name:
                raise FormError('Name the exercise.')
            ex, label = 'other_' + name, name.replace('_', ' ')
        else:
            label = dict(f['exercise'][3])[ex]
        w = num('weight')
        return {'date': date, 'exercise': ex, 'weight_kg': w, 'reps': num('reps')}, ex, f'{label} {w:g} kg {date}'
    if key == 'P04/sprint':
        d, start, timing = num('distance'), sel('start', f['start'][3][0][0]), sel('timing', f['timing'][3][0][0])
        return ({'date': date, 'distance_m': d, 'time_s': num('time'), 'start': start, 'timing': timing, 'time_offset_s': 0,
                 'body_mass_kg': num('bm'), 'height_m': num('height'), 'temperature_c': None, 'wind_m_s': 0,
                 'video_phase': 'max_velocity', 'splits': []}, f'{d:g}m_{start}_{timing}', f'{d:g} m sprint {date}')
    if key == 'P04/endurance':
        km, dur = num('km'), seconds(str(form.get('dur') or ''))
        if dur is None:
            raise FormError('Enter the time as h:mm:ss or mm:ss.')
        effort = sel('effort', 'steady' if ('steady', 'steady') in f['effort'][3] else f['effort'][3][0][0])
        surface = sel('surface', f['surface'][3][0][0])
        return ({'date': date, 'distance_m': round(km * 1000), 'duration_s': dur, 'avg_hr_bpm': num('hr'), 'effort': effort,
                 'surface': surface, 'elevation_gain_m': None, 'body_mass_kg': None, 'steady_vo2_ml_kg_min': None, 'rer': None,
                 'video_speed_kmh': None}, f'{effort}_run_{surface}', f'{km:g} km {effort.replace("_", " ")} run {date}')
    if key == 'P05/wellness':
        items = {fid: rate(fid) for fid in f}
        return {'date': date, **items}, 'mclean_5item', f'Wellness {date} · {sum(items.values())}/25'
    if key == 'P05/soreness':
        items = {fid: rate(fid) for fid in f}
        return {'date': date, **items}, 'pss_0_10', f'Soreness {date} · {items["overall"]}/10'
    if key == 'P05/perceived_recovery':
        p = rate('prs')
        return {'date': date, 'prs': p}, 'prs_0_10', f'Perceived recovery {date} · {p}/10'
    if key == 'P05/sleep':
        sl = str(form.get('sleep') or '').strip()
        h = None if not sl else round(seconds(sl) / 60, 2) if ':' in sl else _num(form, 'sleep', 'Hours asleep', 0.5, 16, False)
        if h is not None and not 0 < h <= 16:
            raise FormError('Hours asleep: write h:mm, e.g. 7:30.')
        return ({'date': date, 'bedtime': _clock(form, 'bed', 'Bedtime', True), 'wake_time': _clock(form, 'wake', 'Wake time', True),
                 'sleep_h': h, 'latency_min': None, 'awakenings': None, 'quality': rate('quality'), 'setting': 'home'},
                'night_home', f'Night to {date}' + (f' · {h:.1f} h asleep' if h else ''))
    if key == 'P07/intake':
        rows = food_rows(form)
        if not rows:
            raise FormError('Add at least one food with its grams.')
        bm, bf = num('bm'), num('bf')
        bfm = str(form.get('bfm') or '')
        if bf is not None and bfm not in [o[0] for o in f['bfm'][3]]:
            raise FormError('Say how body fat % was measured.')
        dtp = sel('daytype', 'training')
        items = [{'fdc_id': r['fdc_id'], 'name': foods.get(r['fdc_id'])['name'], 'grams': r['grams']} for r in rows]
        kcal = round(foods.totals(items)['total'].get('energy_kcal') or 0)
        return ({'date': date, 'body_mass_kg': bm, 'body_fat_pct': bf, 'body_fat_method': bfm if bf is not None else '', 'sex': '',
                 'age': None, 'training_kcal': None, 'day_type': dtp, 'foods': items},
                f'day_{dtp}', f'{dtp.capitalize()} day {date} · {bm:g} kg · {kcal} kcal')
    if key == 'P08/conditions':
        setting = sel('setting', 'outdoor')
        pid_ = str(form.get('place_id') or '') or None
        place = places.get(pid_) if pid_ else None
        w = {'temp_c': num('temp'), 'rh_pct': num('rh'), 'wind_ms': None, 'precip_mm': None, 'cloud_pct': None,
             'session_time': _clock(form, 'sesstime', 'Session time', False)}
        if w['temp_c'] is None and place and weather:
            try:
                x = weather(pid_, date, w['session_time'] or '12:00')
                w.update({k: x.get(k) for k in ('temp_c', 'rh_pct', 'wind_ms', 'precip_mm', 'cloud_pct')})
                w.update({k: x.get(k) for k in ('source', 'kind', 'forecast_time', 'fetched_at')}, station=x.get('station'))
            except Exception:  # noqa: BLE001 - no record for that place and hour: the athlete types it
                raise FormError('The Atlas could not find the weather for that place and time. Type the temperature and humidity.') from None
        flight = None
        if form.get('from_id') or form.get('to_id') or form.get('dep') or form.get('arr'):
            if not (form.get('from_id') and form.get('to_id') and form.get('dep') and form.get('arr')):
                raise FormError('For the flight, give the start city, end city, departure and arrival.')
            flight = {'from_id': str(form.get('from_id')), 'to_id': str(form.get('to_id')),
                      'depart_local': str(form.get('dep'))[:16], 'arrive_local': str(form.get('arr'))[:16]}
        jl = num('jl')
        if w['temp_c'] is None and not flight and jl is None:
            raise FormError('Give the city (the Atlas looks up the weather), or type the weather, or add a flight.')
        lab = places.label(place) if place else ''
        return ({'date': date, 'setting': setting, 'place_id': pid_, 'place': lab, 'weather': w, 'flight': flight, 'jet_lag_rating': jl},
                f'conditions_{setting}', f'{lab.split(",")[0] or "Conditions"} {date}'
                + (f' · {w["temp_c"]} °C {w["rh_pct"] if w["rh_pct"] is not None else "?"} %' if w['temp_c'] is not None else '')
                + (' · flight' if flight else ''))
    if key == 'P09/injury_screen':
        vals = {fid: num(fid) for fid, x in f.items() if x[2] == 'num'}
        if all(v is None for v in vals.values()):
            raise FormError('Type at least one test result.')
        return ({'date': date, **vals, 'device': str(form.get('device') or '')[:80], 'previous_injury': str(form.get('prev') or '')[:300]},
                'screen_standard', f'Screening {date} · {sum(v is not None for v in vals.values())} test value(s)')
    if key == 'P11/event':
        sport = sel('sport')
        ev = str(form.get('event') or '').strip()[:60]
        if not ev:
            raise FormError('Name the event.')
        protocol = f'{sport}_{_slug(ev, 40)}'
        kind = next((x['kind'] for x in _opts('P11', 'event', 'sports') if x['id'] == sport), '')
        if kind == 'lift':
            kg, reps = num('kg', True), num('reps')
            return ({'date': date, 'sport': sport, 'event': ev, 'weight_kg': kg, 'reps': reps}, protocol,
                    f'{ev} {kg:g} kg' + (f' x {reps}' if reps else '') + f' {date}')
        t = seconds(str(form.get('time') or ''))
        if t is None:
            raise FormError('Type the time (h:mm:ss, mm:ss or seconds).')
        return ({'date': date, 'sport': sport, 'event': ev, 'distance_m': num('dist'), 'time_s': t}, protocol,
                f'{ev} {str(form.get("time")).strip()} {date}')
    raise FormError('This part has nothing to type.')


def entry_file(key: str, entry: dict, protocol: str, label: str) -> tuple[str, bytes]:
    import json
    pid, mid = key.split('/')
    doc = {'atlas_entry': f'{pid.lower()}.{mid}/1', **entry, FORM_TAG: {'protocol': protocol[:40], 'label': label[:120], 'via': 'athlete_form'}}
    return f'{mid}_entry_{entry["date"].replace("-", "")}.json', json.dumps(doc, indent=1).encode()


# ------------------------------------------------------------------ the page
def _field(fid, label, kind, extra, form, picks):
    opt = label.endswith('?')
    lab = escape(label.rstrip('?')) + (' <span class="small">(optional)</span>' if opt else '')
    v = escape(str(form.get(fid) or ''))
    req = '' if opt else ' required'
    if kind == 'num':
        lo, hi, step = extra
        return f'<label>{lab}<input type="number" name="{fid}" min="{lo:g}" max="{hi:g}" step="{step}" value="{v}"{req}></label>'
    if kind == 'text':
        return f'<label>{lab}<input type="text" name="{fid}" maxlength="{extra}" value="{v}"{req}></label>'
    if kind == 'time':
        return f'<label>{lab}<input type="text" name="{fid}" inputmode="decimal" pattern="[0-9:.]+" value="{v}"{req}></label>'
    if kind == 'clock':
        return f'<label>{lab}<input type="time" name="{fid}" value="{v}"{req}></label>'
    if kind == 'datetime':
        return f'<label>{lab}<input type="datetime-local" name="{fid}" value="{v}"></label>'
    if kind in ('select', 'rate'):
        choices = extra if kind == 'select' else [(str(n), str(n)) for n in range(extra[0], extra[1] + 1)]
        hint = f' <span class="small">{escape(extra[2])}</span>' if kind == 'rate' else ''
        cur = str(form.get(fid) or '')
        o = ('<option value="">–</option>' if opt or kind == 'rate' else '') + ''.join(
            f'<option value="{escape(k)}"{" selected" if k == cur else ""}>{escape(t)}</option>' for k, t in choices)
        return f'<label>{lab}{hint}<select name="{fid}"{req}>{o}</select></label>'
    if kind == 'file':
        accept, need = extra
        return f'<label>{lab}<input type="file" name="upload" accept="{escape(accept)}"{" multiple" if fid == "file" else ""}{" required" if need else ""}></label>'
    if kind == 'place':
        if fid + '_id' in picks:
            o = ''.join(f'<option value="{escape(k)}">{escape(t)}</option>' for k, t in picks[fid + '_id'])
            return (f'<input type="hidden" name="{fid}" value="{v}"><label>{lab}: which one?<select name="{fid}_id" required>{o}</select></label>')
        keep = f'<input type="hidden" name="{fid}_id" value="{escape(str(form.get(fid + "_id") or ""))}">' if form.get(fid + '_id') else ''
        return f'<label>{lab}<input type="text" name="{fid}" maxlength="80" value="{v}"{req if fid == "place" else ""}></label>{keep}'
    if kind == 'food':
        rows = []
        for i in range(FOOD_ROWS):
            n, g = escape(str(form.get(f'food{i}') or '')), escape(str(form.get(f'grams{i}') or ''))
            pick = ''
            if f'fdc{i}' in picks:
                pick = '<select name="fdc{0}" required>{1}</select>'.format(
                    i, ''.join(f'<option value="{escape(k)}">{escape(t)}</option>' for k, t in picks[f'fdc{i}']))
            elif form.get(f'fdc{i}'):
                pick = f'<input type="hidden" name="fdc{i}" value="{escape(str(form.get(f"fdc{i}")))}">'
            rows.append(f'<div class="food"><input type="text" name="food{i}" maxlength="120" placeholder="Food, e.g. oats" value="{n}" aria-label="Food {i + 1}">'
                        f'<input type="number" name="grams{i}" min="1" max="5000" step="any" placeholder="grams" value="{g}" aria-label="Grams {i + 1}">{pick}</div>')
        return f'<fieldset><legend>{lab}</legend>{"".join(rows)}<p class="small">Type the food in a few words and the grams eaten. ' \
               'The Atlas finds it in the USDA food list and asks you to pick the right one before saving.</p></fieldset>'
    return ''


def section_html(token: str, s: dict, nxt: dict, form=None, picks=None, error='', sent: str = '') -> str:
    form, picks = form or {}, picks or {}
    key = s['key']
    if s['mode'] == 'checkin':
        return (f'<section class="card" id="f-{escape(key.replace("/", "-"))}"><h2>{escape(s["pipeline_id"])} {escape(s["name"])}</h2>'
                f'<p class="small">{escape(s["what"])}</p><a class="btn checkin" href="/drop/{escape(token)}/checkin">Fill in today\'s check-in</a></section>')
    role = str(form.get('role') or nxt['role'])
    hint = (f'Your coach asks for at least {s["baselines"]} baselines, then a test.'
            + (f' You have sent {nxt["number"] - 1} baseline{"s" if nxt["number"] != 2 else ""} so far.' if nxt['number'] > 1 else ''))
    date = escape(str(form.get('date') or ''))
    pick_role = ('<label>Is this a baseline or a test?<select name="role" required>'
                 + ''.join(f'<option value="{v}"{" selected" if v == role else ""}>{t}</option>'
                           for v, t in (('baseline', 'Baseline (my normal state)'), ('testing', 'Test'))) + '</select></label>')
    body = ''.join(_field(*x, form, picks) for x in fields(key))
    check = ('<p class="asked"><b>Check:</b> pick the right match for each food or city below, then press Send again. '
             'Nothing is saved until then.</p>') if picks else ''
    return (f'<section class="card" id="f-{escape(key.replace("/", "-"))}"><h2>{escape(s["pipeline_id"])} {escape(s["name"])}</h2>'
            f'<p class="small">{escape(s["what"])}. {escape(hint)}'
            + (f' {escape(s["condition"])}.' if s.get('condition') else '') + '</p>'
            + (f'<p class="fed">{escape(s["auto"])}</p>' if s.get('auto') else fed_note(s.get('fed') or [])) + sent
            + (f'<p class="no">{escape(error)}</p>' if error else '') + check
            + f'<form method="post" enctype="multipart/form-data" action="/drop/{escape(token)}/form/{escape(key)}" class="aform">'
            f'{pick_role}<label>Date it was done<input type="date" name="date" value="{date}" required></label>{body}'
            f'<button type="submit">Send {escape(s["name"])}</button></form>{export_upload(token, s)}</section>')


STYLE = """.aform label{display:block;margin:8px 0;font-weight:600}.aform input,.aform select,.aform textarea{display:block;width:100%;max-width:420px;
margin-top:4px;padding:8px;border:1px solid #c9d1da;border-radius:8px;font:inherit}.aform fieldset{border:1px solid #dde3ea;border-radius:10px}
.food{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0}.food input[name^=food]{flex:2;min-width:160px}.food input[name^=grams]{flex:1;max-width:110px}
.aform button{margin-top:10px}.fed{background:#e8f6ec;color:#0f5a26;border-radius:8px;padding:8px 10px}
.orfile{margin-top:12px;border-top:1px dashed #c9d1da;padding-top:8px}.toc a{display:inline-block;margin:2px 6px 2px 0}"""


def page(name: str, token: str, secs: list[dict], nexts: dict, trials: dict | None = None, batches: list | None = None,
         health: str = '') -> str:
    from .drop_page import _page, _first, folders
    first = _first(name)
    toc = ('<a href="#f-health">Health Flo</a>' if health else '') + ''.join(f'<a href="#f-{escape(s["key"].replace("/", "-"))}">{escape(s["pipeline_id"])} {escape(s["name"])}</a>' for s in secs)
    body = ''.join(section_html(token, s, nexts[s['key']], sent=folders((trials or {}).get(s['key'], []), batches))
                   for s in secs) or '<p>Your coach has not asked for anything to fill in.</p>'
    return _page('My form', f"""<h1>My form</h1>
<p class="intro">{('Hi ' + escape(first) + '. ') if first else ''}Fill in each part your coach asked for, one at a time, whenever you
have done it, and say whether it is a baseline or a test. Each Send goes straight into that part's folder in your Atlas, as many
baselines and tests as your coach asks for. A part your connected app already sends is marked with a green tick;
there you only add what the app missed.</p><p class="small toc">{toc}</p>{body}{health}
<p><a href="/drop/{escape(token)}">Back to my folder</a></p>""").replace('</style>', STYLE + '</style>', 1)


def one_section(token: str, s: dict, nxt: dict, form, picks, error='') -> str:
    from .drop_page import _page
    return _page('My form', f'<h1>My form</h1>{section_html(token, s, nxt, form, picks, error)}'
                            f'<p><a href="/drop/{escape(token)}/form">Back to my form</a></p>').replace('</style>', STYLE + '</style>', 1)


def saved(token: str, s: dict, nxt: dict, date: str, label: str, role: str = '') -> str:
    from .drop_page import _page
    which = 'a test' if (role or nxt['role']) == 'testing' else 'a baseline'
    return _page('Saved', f"""<h1>Saved</h1><div class="card"><ul class="got"><li class="ok"><b>Put on {escape(s['pipeline_id'])}
{escape(s['name'])}</b>: {escape(label)}, as {escape(which)}, dated {escape(date)}.</li></ul>
<p class="small">It shows as uploaded in your Atlas, in "Uploaded, not imported yet", until it goes into the testing.</p>
<p><a href="/drop/{escape(token)}/form#f-{escape(s['key'].replace('/', '-'))}">Back to my form</a> · <a href="/drop/{escape(token)}">My folder</a></p></div>""")


# ------------------------------------------------------------------ Health Flo part (owner 2026-12-15 20:49Z)
# "include the connector to input this type of data in the athlete form". Always on the form, whatever the plan:
#   labs      the lab report PDF (or CSV), filed on the P01 biomarkers shelf like the P01 part
#   measures  blood pressure, resting SpO2 and waist, typed, written as a P01 biomarkers CSV (the same pipeline reads
#             them: owner 21:06Z "the values and metrics that health flo deals with should be analyzed with the
#             biomarkers pipeline")
#   history   the medical history (Health Flo profile), saved straight away, no import
#   documents ECG, bone density (DXA) and doctor's letters, stored as sent; Health Flo never reads them
HEALTH_WHATS = ('labs', 'measures', 'history', 'documents')
MEASURES = (('bp_sys', 'Blood pressure, top number (mmHg)?', 70, 250, 'Blood pressure, systolic', 'mmHg'),
            ('bp_dia', 'Blood pressure, bottom number (mmHg)?', 40, 150, 'Blood pressure, diastolic', 'mmHg'),
            ('spo2', 'Resting oxygen saturation, SpO2 (%)?', 70, 100, 'Resting oxygen saturation (SpO2)', '%'),
            ('waist', 'Waist at the navel (cm)?', 40, 200, 'Waist circumference', 'cm'))


def health_part() -> dict:
    p = athlete_folder.part('P01', 'biomarkers') or {'pipeline_id': 'P01', 'module_id': 'biomarkers', 'mode': 'file',
                                                     'accept': '.pdf,.csv', 'what': 'Blood test report (PDF from the lab)'}
    return {**p, 'key': 'P01/biomarkers', 'name': 'Health Flo', 'typed': False}


def measures_csv(form, today: dt.date) -> tuple[str, bytes, str, str]:
    """The typed health measures as a P01 biomarkers CSV: (file name, bytes, date, label)."""
    day = _day(form, today)
    vals = {}
    for fid, label, lo, hi, _marker, _unit in MEASURES:
        v = _num(form, fid, label.rstrip('?'), lo, hi, False)
        if v is not None:
            vals[fid] = v
    if not vals:
        raise FormError('Fill in at least one measure.')
    if ('bp_sys' in vals) != ('bp_dia' in vals):
        raise FormError('Blood pressure needs both numbers, the top and the bottom one.')
    if 'bp_sys' in vals and vals['bp_sys'] <= vals['bp_dia']:
        raise FormError('The top blood-pressure number must be higher than the bottom one.')
    lines = ['# Typed by the athlete on their form (Health Flo).', 'date,marker,value,unit,method,reference_low,reference_high,lab,fasting']
    for fid, _label, _lo, _hi, marker, unit in MEASURES:
        if fid in vals:
            lines.append(f'{day},"{marker}",{vals[fid]:g},{unit},,,,Athlete form,')
    label = 'Health measures ' + ', '.join(m[4].split(',')[0].split(' (')[0].lower() for m in MEASURES if m[0] in vals)
    return f'health_measures_{day.replace("-", "")}.csv', ('\n'.join(lines) + '\n').encode(), day, label[:120]


def health_html(token: str, profile_fields: dict, doc_kinds: dict, profile: dict | None = None, fed: list | None = None,
                error: str = '', which: str = '', sent: str = '') -> str:
    """The Health Flo card on the athlete's form: four small forms, each sent on its own."""
    P = (profile or {}).get('data') or {}
    act = lambda what: f'/drop/{escape(token)}/health/{what}/send'
    def err(w):
        return f'<p class="no">{escape(error)}</p>' if error and which == w else ''
    role = ('<label>Is this a baseline or a test?<select name="role" required><option value="baseline">Baseline (my normal state)</option>'
            '<option value="testing">Test</option></select></label>')
    meas = ''.join(_field(fid, label, 'num', (lo, hi, 'any'), {}, {}) for fid, label, lo, hi, _m, _u in MEASURES)
    choice = {'sex': ['male', 'female', 'not given'], 'family_heart': ['yes', 'no', 'not sure'],
              'cycle_regular': ['yes', 'no', 'not sure', 'does not apply'], 'cycle_missed_3m': ['yes', 'no', 'not sure', 'does not apply']}
    hist = []
    for k, (label, n) in profile_fields.items():
        v = escape(str(P.get(k) or ''))
        if k in choice:
            o = '<option value="">–</option>' + ''.join(f'<option{" selected" if P.get(k) == c else ""}>{c}</option>' for c in choice[k])
            hist.append(f'<label>{escape(label)}<select name="{k}">{o}</select></label>')
        elif k == 'last_period':
            hist.append(f'<label>{escape(label)}<input type="date" name="{k}" value="{v}"></label>')
        elif n > 100:
            hist.append(f'<label>{escape(label)}<textarea name="{k}" rows="2" maxlength="{n}">{v}</textarea></label>')
        else:
            hist.append(f'<label>{escape(label)}<input type="text" name="{k}" maxlength="{n}" value="{v}"></label>')
    kinds = ''.join(f'<option value="{escape(k)}">{escape(v)}</option>' for k, v in doc_kinds.items())
    return (f'<section class="card" id="f-health"><h2>Health Flo: my health</h2>'
            '<p class="small">Your health results, kept with your Atlas so your coach and your doctor can see how they change over time. '
            'Health Flo is not a medical diagnosis: talk to a doctor about any result outside the lab\'s range.</p>'
            + fed_note(fed or []) + sent
            + f'<h3>Lab report</h3>{err("labs")}<p class="small">The PDF (or CSV) from the lab. Best: fasted, in the morning, no hard training the day before.</p>'
            f'<form method="post" enctype="multipart/form-data" action="{act("labs")}" class="aform">{role}'
            '<label>Date of the blood test<input type="date" name="date" required></label>'
            '<label>The lab report<input type="file" name="upload" accept=".pdf,.csv" required></label><button type="submit">Send the lab report</button></form>'
            f'<h3>Blood pressure, oxygen and waist</h3>{err("measures")}<p class="small">Sit quietly for 5 minutes before blood pressure. '
            'One reading is never a diagnosis; send a few on different days.</p>'
            f'<form method="post" enctype="multipart/form-data" action="{act("measures")}" class="aform">{role}'
            f'<label>Date measured<input type="date" name="date" required></label>{meas}<button type="submit">Send the measures</button></form>'
            f'<h3>Medical history</h3>{err("history")}<p class="small">Only what is useful for your doctor or coach. Leave anything blank. '
            'Saved straight away; send again to change it.</p>'
            f'<form method="post" enctype="multipart/form-data" action="{act("history")}" class="aform">{"".join(hist)}'
            '<button type="submit">Save my medical history</button></form>'
            f'<h3>ECG, bone density and doctor\'s letters</h3>{err("documents")}<p class="small">Stored as the doctor wrote them. '
            'Health Flo does not read or interpret ECGs or scans.</p>'
            f'<form method="post" enctype="multipart/form-data" action="{act("documents")}" class="aform">'
            f'<label>Kind<select name="kind" required>{kinds}</select></label><label>Date on the document?<input type="date" name="doc_date"></label>'
            '<label>The file (PDF, PNG, JPG or TXT)<input type="file" name="upload" accept=".pdf,.png,.jpg,.jpeg,.txt" required></label>'
            '<button type="submit">Send the document</button></form></section>')
