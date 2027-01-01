"""COROS through the official COROS MCP server (github.com/coroslab/COROS-MCP, read 2026-12-30). Owner 2026-12-30.

COROS lets an application register itself: no approval and no keys to set on the server. The athlete signs in on COROS's own
page (OAuth 2.1, PKCE S256, public client). The access key lasts 30 days, the renewal key 180 days and changes at every renewal.
COROS's rules, kept here: at least one hour between checks, narrow queries, only the read tools in READ_TOOLS (the one
permission "mcp.tools" would also allow writing), at most 50 activity files per person in 24 hours, a clear yes before storing.
COROS does not recommend this server as a general data service and says tools and answers can change. So an answer that is
not understood is reported on the athlete's page, never guessed, and workouts are read from the watch's own FIT file.
NOT tested with a real COROS account (2026-12-30).

Not known until a real test: how querySportRecords writes labelId (its published example shows none, its text says it is
there). Both cases are handled: by labelId, or else by day.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import socket
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from .base import ConnectorError, Item, Provider, RateLimited, TokenSet, utc_now

GATEWAY = 'https://mcp.coros.com'
SCOPE = 'openid offline_access mcp.tools'
APP = 'Athletic Performance Intelligence'
READ_TOOLS = ('querySportRecords', 'downloadActivityFitFiles', 'queryActivityFitFileDownloadUrls', 'querySleepOverview')
FILES_A_DAY = 45                     # COROS allows 50 in 24 hours; the rest stays free for the athlete's other tools
RETRY_S = 6 * 3600                   # a workout without a file is asked for again after an hour, later every 6 hours
GIVE_UP_S = 5 * 86400                # and given up, with a message, after 5 days
MAX_BACK = 60                        # days a missed period stays open
MAX_FILE = 30 * 1024 * 1024
WEEK = 7
PER_CALL = 50
_STAMP = r'(\d{4}-\d{2}-\d{2})[ T](\d{1,2}:\d{2})'


class _Temporary(ConnectorError):
    """COROS or the network failed for now: the same key can work later."""


def _coros_https(url) -> str:
    """Sign-in addresses come from COROS's own answer: only https on coros.com is ever used."""
    u = urlsplit(str(url or ''))
    host = (u.hostname or '').lower()
    if u.scheme != 'https' or u.username or not (host == 'coros.com' or host.endswith('.coros.com')):
        raise ConnectorError('COROS gave a sign-in address that is not on coros.com. Nothing was connected.')
    return str(url).rstrip('/')


def _subject(id_token) -> str | None:
    """The account id in the id token. It came straight from COROS over https, and is only used to tell accounts apart."""
    try:
        part = str(id_token).split('.')[1]
        return str(json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))['sub']) or None
    except (IndexError, KeyError, ValueError, TypeError):
        return None


def _dicts(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _dicts(v)
    elif isinstance(x, list):
        for v in x:
            yield from _dicts(v)


def _json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def _day(text) -> str | None:
    m = re.search(r'\b(20\d{2})-?(\d{2})-?(\d{2})\b', str(text or ''))
    try:
        return dt.date(*map(int, m.groups())).isoformat() if m else None
    except ValueError:
        return None


def records(result: dict) -> tuple[list[dict], int]:
    """querySportRecords -> ([{label, sport, date}], how many workouts COROS says it listed)."""
    text = tool_text(result)
    rows = []
    for d in _dicts([result.get('structuredContent'), _json(text)]):
        if d.get('labelId'):
            rows.append({'label': str(d['labelId']), 'sport': d.get('sportType'), 'date': _day(d.get('date') or d.get('startDate'))})
    if not rows:
        for block in re.split(r'(?m)^\s*\d+\.\s+', text)[1:]:
            label = re.search(r'label\s*_?id["\')\s:=]*([A-Za-z0-9_-]+)', block, re.I)
            sport = re.search(r'sport\s*_?type(?:\s*code)?["\')\s:=]*(\d+)', block, re.I) or re.search(r'\((\d+)\)', block.splitlines()[0] if block else '')
            rows.append({'label': label.group(1) if label else None, 'sport': int(sport.group(1)) if sport else None, 'date': _day(block)})
    said = re.search(r'\((\d+)\s+records?\)', text)
    return list({(r['label'] or i): r for i, r in enumerate(rows)}.values()), max(int(said.group(1)) if said else 0, len(rows))


def _hours(text) -> float | None:
    m = re.fullmatch(r'\s*(?:(\d+)\s*h(?:ours?|r)?)?\s*(?:(\d+)\s*min(?:utes?)?)?\s*', text or '')
    return int(m.group(1) or 0) + int(m.group(2) or 0) / 60 if m and any(m.groups()) else None


def nights(text: str) -> list[dict]:
    """querySleepOverview -> the main sleep of each wake-up day, in the athlete's own clock. A night without a window is left out."""
    out = []
    for block in re.split(r'(?m)^(?=\s*[#*]*\s*\d{4}-\d{2}-\d{2}\b)', text)[1:]:
        win = re.search(rf'Main Sleep Window\W*{_STAMP}\s*(?:-|–|—|to)\s*{_STAMP}', block)
        asleep = re.search(r'Main Sleep \(asleep\)\W*([^\n]+)', block)
        if win:
            try:
                bed, wake = (dt.datetime.strptime(f'{win.group(i)} {win.group(i + 1)}', '%Y-%m-%d %H:%M') for i in (1, 3))
            except ValueError:
                continue
            out.append({'bed': bed, 'wake': wake, 'asleep_h': _hours(asleep.group(1)) if asleep else None})
    return out


def tool_text(result: dict) -> str:
    return '\n'.join(str(c.get('text') or '') for c in result.get('content') or [] if isinstance(c, dict) and c.get('type') == 'text')


def fit_files(result: dict) -> list[bytes]:
    """The FIT files inside a tool answer (MCP embedded resources, base64)."""
    out = {}                                                      # by content: the same file can stand in an answer twice
    for d in _dicts([result.get('content'), result.get('structuredContent'), _json(tool_text(result))]):
        blob = d.get('blob')
        if isinstance(blob, str) and len(blob) < MAX_FILE * 4 // 3 + 4:
            try:
                data = base64.b64decode(blob)
            except (binascii.Error, ValueError):
                continue
            if data[8:12] == b'.FIT':
                out[hashlib.sha256(data).digest()] = data
    return list(out.values())


def file_links(result: dict) -> list[str]:
    texts = []
    for d in _dicts([result.get('content'), result.get('structuredContent'), _json(tool_text(result))]):
        for v in d.values():
            texts += [v] if isinstance(v, str) and _json(v) is None else [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    return list(dict.fromkeys(u for t in texts for u in re.findall(r'https://[^\s"\'<>)\]\\]+', t)))


def _public(url: str) -> bool:
    """A file address must lead out to the internet, never into the server's own network."""
    u = urlsplit(url)
    host = (u.hostname or '').lower()
    if u.scheme != 'https' or u.username or not re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}', host) or host.endswith(('.internal', '.local', '.localhost')):
        return False
    try:
        return all(ipaddress.ip_address(x[4][0]).is_global for x in socket.getaddrinfo(host, 443))
    except (OSError, ValueError):
        return False


class Coros(Provider):
    id, name = 'coros', 'COROS'
    kinds = ('activity', 'sleep')
    pipelines = {}                   # no coach window for it: each look there would use up the athlete's 50 files a day
    uses_pkce = True
    min_gap_s = 3600
    docs_url = 'https://github.com/coroslab/COROS-MCP/blob/main/docs/en/developers.md'
    register_url = 'https://github.com/coroslab/COROS-MCP'
    athlete_steps = 'Sign in with the email and password of your COROS app. COROS lets the Atlas look once an hour, so a new workout can take up to an hour.'
    terms_note = ('COROS MCP: the Atlas registers itself, no approval. At least 1 hour between checks and 50 activity files per athlete in 24 hours. '
                  'COROS does not recommend it as a general data service; for many athletes it points to its Open API, which needs an application.')
    history_note = 'The last 30 days at the first check, then new workouts and nights every hour.'
    waiting_for = 'A test with a real COROS account and watch.'
    raw_signals = ()
    limits = ('At most 45 activity files per athlete in 24 hours; older ones follow the next day.', 'COROS can change its answers without notice.',
              'FIT files exported from the COROS app can still be added by hand.')
    unsupported = {'historical_sync': 'COROS allows 50 activity files a day, so an earlier period comes as exported FIT files.'}

    def __init__(self, transport=None):
        super().__init__(transport)
        self.get, self.put = {}.get, (lambda k, v: None)          # routes gives the sealed settings store
        self.owner, self.known, self.tz, self.problems, self.left, self.again = None, set(), ZoneInfo('UTC'), [], None, None
        self.used, self.by_link = [], False
        self.lifts = []

    # ---- set-up: nothing for a person to configure
    def configured(self):
        return True

    def describe(self):
        return {**super().describe(), 'env': []}

    def http(self):
        c = super().http()
        c.timeout = httpx.Timeout(20.0, read=60.0)
        return c

    def _send(self, c, method, url, what, **kw):
        try:
            r = c.request(method, url, **kw)
        except httpx.HTTPError as exc:
            raise _Temporary(f'COROS could not be reached for {what} ({type(exc).__name__}). Try again later.') from None
        if r.status_code >= 500:
            raise _Temporary(f'COROS answered {r.status_code} for {what}. Try again later.')
        return self._check(r, what)

    def _client(self, redirect_uri: str) -> dict:
        """The Atlas's own registration at COROS: made once for each callback address, then kept."""
        start = _coros_https(os.environ.get('ATLAS_COROS_SERVER', '').strip() or GATEWAY)      # a region can be forced: https://mcpeu.coros.com
        key = f'coros_client:{start}:{redirect_uri}'
        got = self.get(key)
        if got:
            return got
        with self.http() as c:
            c.follow_redirects = True                             # the shared address sends the caller to a region
            r = self._send(c, 'GET', f'{start}/.well-known/oauth-authorization-server', 'the sign-in settings')
            _coros_https(r.url)
            c.follow_redirects = False
            meta = self._body(r, 'the sign-in settings')
            out = {'issuer': _coros_https(meta.get('issuer'))}
            for k, name in (('authorize', 'authorization_endpoint'), ('token', 'token_endpoint'), ('register', 'registration_endpoint')):
                out[k] = _coros_https(meta.get(name))
            out['revoke'] = _coros_https(meta['revocation_endpoint']) if meta.get('revocation_endpoint') else None
            r = self._send(c, 'POST', out['register'], 'the registration', json={
                'client_name': APP, 'redirect_uris': [redirect_uri], 'grant_types': ['authorization_code', 'refresh_token'],
                'response_types': ['code'], 'scope': SCOPE, 'token_endpoint_auth_method': 'none'})
            out['client_id'] = str(self._body(r, 'the registration').get('client_id') or '')
        if not out['client_id']:
            raise ConnectorError('COROS did not register the Atlas. Try again later.')
        self.put(key, out)
        return out

    @staticmethod
    def _body(r, what) -> dict:
        try:
            d = r.json()
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise ConnectorError(f'COROS gave an answer for {what} that the Atlas does not understand.')
        return d

    # ---- OAuth
    def authorize_url(self, redirect_uri, state, code_challenge):
        o = self._client(redirect_uri)
        return self._q(o['authorize'], {'response_type': 'code', 'client_id': o['client_id'], 'redirect_uri': redirect_uri, 'scope': SCOPE,
                                        'code_challenge': code_challenge, 'code_challenge_method': 'S256', 'resource': f'{o["issuer"]}/mcp', 'state': state})

    def _token(self, o: dict, data: dict, what: str) -> TokenSet:
        with self.http() as c:
            d = self._body(self._send(c, 'POST', o['token'], what, data={'client_id': o['client_id'], **data}), what)
        if not d.get('access_token'):
            raise ConnectorError('COROS did not return an access key.')
        return TokenSet(d['access_token'], d.get('refresh_token'), utc_now() + float(d.get('expires_in') or 3600), _subject(d.get('id_token')),
                        d.get('scope') or SCOPE, {k: o.get(k) for k in ('issuer', 'token', 'revoke', 'client_id')})

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token(self._client(redirect_uri), {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri,
                                                        'code_verifier': code_verifier}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('COROS access expired; connect again.')
        try:
            new = self._token(tokens.extra, {'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access')
        except (_Temporary, RateLimited):
            return tokens                                         # not a refusal: the next check tries again
        new.refresh_token, new.user_id = new.refresh_token or tokens.refresh_token, tokens.user_id
        return new

    def revoke(self, tokens):
        # the counters stay: connecting again does not give a new hour or 50 new files
        self.owner = self.owner or tokens.user_id
        st = self._state()
        self.put(self._key, {k: st[k] for k in ('files', 'checked') if k in st})
        if tokens.extra.get('revoke'):
            with self.http() as c:
                self._send(c, 'POST', tokens.extra['revoke'], 'disconnecting', data={
                    'token': tokens.refresh_token or tokens.access_token, 'client_id': tokens.extra['client_id'],
                    'token_type_hint': 'refresh_token' if tokens.refresh_token else 'access_token'})

    # ---- one tool call
    def _rpc(self, c, tokens, body, session=None):
        head = {'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/json, text/event-stream'}
        if session:
            head['Mcp-Session-Id'] = session
        r = self._send(c, 'POST', f'{tokens.extra["issuer"]}/mcp', 'the data', json={'jsonrpc': '2.0', **body}, headers=head)
        if 'text/event-stream' not in r.headers.get('content-type', ''):
            return self._body(r, 'the data') if r.content else {}, r
        for event in re.split(r'\r?\n\r?\n', r.text):
            d = _json('\n'.join(x[5:].lstrip() for x in event.splitlines() if x.startswith('data:')))
            if isinstance(d, dict) and d.get('id') == body.get('id'):
                return d, r
        raise ConnectorError('COROS gave an answer that the Atlas does not understand.')

    def call(self, tokens, tool: str, args: dict) -> dict:
        if tool not in READ_TOOLS:
            raise ConnectorError(f'The Atlas does not use the COROS tool {tool}.')
        with self.http() as c:
            _, r = self._rpc(c, tokens, {'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': APP, 'version': '1'}}})
            d, _ = self._rpc(c, tokens, {'id': 2, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}}, r.headers.get('mcp-session-id'))
        res = d.get('result')
        if d.get('error') or not isinstance(res, dict) or res.get('isError'):
            said = (d.get('error') or {}).get('message') if isinstance(d.get('error'), dict) else tool_text(res) if isinstance(res, dict) else ''
            said = ' '.join(str(said or 'no reason given').split())[:120]
            if re.search(r'quota|limit|too many|frequen', said, re.I):       # not the workout's fault: it is asked for again later
                raise RateLimited(f'COROS asked for a pause: {said}')
            raise ConnectorError(f'COROS did not give {tool}: {said}')
        return res

    # ---- what was already fetched (kept sealed, per account)
    @property
    def _key(self):
        return 'coros_state:' + hashlib.sha256(str(self.owner).encode()).hexdigest()

    def _state(self) -> dict:
        return self.get(self._key) or {}

    def _save(self, **new):
        self.put(self._key, {**self._state(), **new})

    def begin(self, owner: str, known: set[str], tz: str | None, whole: bool = False) -> str | None:
        """Before a check. -> why it has to wait, or None. owner: the COROS account. known: ids already in the Atlas.
        whole: the athlete agreed to more storage, so everything is fetched once more."""
        self.owner = owner
        try:
            self.tz = ZoneInfo(tz or 'UTC')
        except (KeyError, ValueError, OSError):
            pass
        st, now = self._state(), utc_now()
        if whole:
            self._save(again=[], days={})
        if now - st.get('checked', 0) < self.min_gap_s - 5:
            return 'COROS allows one check an hour'
        self.again = [] if whole else st.get('again')
        self.known = known if self.again is None else set(self.again)
        self._save(checked=now)
        return None

    def fetch(self, tokens, start, end, stored=None):
        self.problems = []
        got = super().fetch(tokens, start, end, stored)
        got.errors += self.problems
        if self.again is not None:                                # fetching once more can take several days
            open_ = (self._state().get('open') or {}).get('activity')
            self._save(again=[*self.again, *(i.id for i in got.items if i.kind == 'activity')] if open_ else None)
        return got

    def test_connection(self, tokens):
        return {'ok': None, 'detail': 'COROS allows one check an hour, so it is not asked now. The last check shows whether the key works.'}

    def list_items(self, tokens, kind, start, end, cached=None):
        """A period stays open until COROS has given all of it: another kind that works must not hide this one's failure."""
        if kind not in self.kinds:
            return []
        end = max(end, dt.datetime.now(self.tz).date())           # COROS counts days in the athlete's time zone
        open_ = self._state().get('open') or {}
        if open_.get(kind):
            start = max(min(start, dt.date.fromisoformat(open_[kind])), end - dt.timedelta(days=MAX_BACK))
        self.left = start.isoformat()
        self._save(open={**open_, kind: self.left})
        out = self._sleep(tokens, start, end) if kind == 'sleep' else self._workouts(tokens, start, end)
        self._save(open={**open_, kind: self.left})
        return out

    def _sleep(self, tokens, start, end):
        from .exports import _sleep_item
        res = self.call(tokens, 'querySleepOverview', {'startDate': f'{start:%Y%m%d}', 'endDate': f'{end:%Y%m%d}'})
        text, out = tool_text(res), []
        for n in nights(text):
            it = _sleep_item('coros', n['wake'].date().isoformat(), n['wake'], n['bed'], n['asleep_h'], device='COROS watch', synthetic='SYNTHETIC' in text)
            if it and start.isoformat() <= it.date <= end.isoformat():
                it.raw = {'bed': n['bed'].isoformat(), 'wake': n['wake'].isoformat(), 'asleep_h': n['asleep_h']}
                out.append(it)
        if not out and re.search(r'Main Sleep', text):
            self.problems.append('COROS sent nights in a form the Atlas does not understand yet. None were read.')
        else:
            self.left = None
        return out

    def _workouts(self, tokens, start, end):
        now = utc_now()
        st = self._state()
        done, waiting, days = set(st.get('skip', [])), dict(st.get('waiting', {})), dict(st.get('days', {}))
        self.used, self.by_link = [t for t in st.get('files', []) if now - t < 86400], bool(st.get('by_link'))
        rows, a = [], start
        while a <= end:
            b = min(end, a + dt.timedelta(days=WEEK - 1))
            got, said = records(self.call(tokens, 'querySportRecords', {'startDate': f'{a:%Y%m%d}', 'endDate': f'{b:%Y%m%d}', 'limit': PER_CALL}))
            if said and not any(r['label'] or r['date'] for r in got):
                raise ConnectorError(f'COROS lists {said} workouts in a form the Atlas does not understand yet. None were read.')
            rows += [{**r, 'week': a.isoformat()} for r in got]
            a = b + dt.timedelta(days=1)
        jobs, by_day = [], {}
        for r in rows:
            if r['label']:
                if f'coros-{r["label"]}' not in self.known and r['label'] not in done:
                    jobs.append({'key': r['label'], 'n': 1, 'date': r['date'] or r['week'],
                                 'args': {'labelId': r['label'], **({'sportType': int(r['sport'])} if str(r['sport'] or '').isdigit() else {})}})
            elif r['date']:
                by_day[r['date']] = by_day.get(r['date'], 0) + 1
        for d, n in by_day.items():
            if days.get(d) != n and f'day {d}' not in done:
                x = d.replace('-', '')
                jobs.append({'key': f'day {d}', 'day': d, 'n': min(n, 10), 'date': d, 'args': {'startDate': x, 'endDate': x, 'limit': 10}})
        out, left, over, stop, said = [], [], 0, False, None
        try:
            for j in sorted(jobs, key=lambda j: j['date'], reverse=True):              # the newest first
                first, last, n = waiting.get(j['key'], (now, 0, 0))
                if stop or len(self.used) + j['n'] > FILES_A_DAY:
                    over += not stop
                    left.append(j['date'])
                    continue
                if n and now - last < (3000 if n < 3 else RETRY_S):                    # asked a while ago: not at every check
                    left.append(j['date'])
                    continue
                try:
                    got, unread, short = self._files(tokens, j)
                except (_Temporary, RateLimited) as exc:                               # COROS itself, not this workout
                    self.problems.append(str(exc))
                    left.append(j['date'])
                    stop = True
                    continue
                except ConnectorError as exc:
                    got, unread, short = [], 0, str(exc)
                out += got
                if unread:
                    self.problems.append(f'A COROS file of {j["date"]} could not be read.')
                if short:
                    said = said or short
                    if now - first > GIVE_UP_S:
                        waiting.pop(j['key'], None)
                        done.add(j['key'])
                        self.problems.append(f'COROS gave no file for a workout of {j["date"]} in 5 days. Add it from the COROS app as a FIT file.')
                    else:
                        waiting[j['key']] = (first, now, n + 1)
                        left.append(j['date'])
                    continue
                waiting.pop(j['key'], None)
                if 'day' in j:
                    days[j['day']] = by_day[j['day']]
                elif not got:
                    done.add(j['key'])                                                 # a sport the Atlas does not use, or an unreadable file
        finally:
            self._save(files=self.used[-120:], skip=sorted(done)[-500:], waiting=dict(list(waiting.items())[-200:]), days=dict(sorted(days.items())[-90:]),
                       by_link=self.by_link)
        if said:
            self.problems.append(said)
        if over:
            self.problems.append(f'COROS gives 50 workout files a day. {over} older ones follow by themselves.')
        self.left = min(left) if left else None
        return out

    def lift_sessions(self, tokens, start, end) -> list[dict]:
        """Weight training found in the files of the check that just ran. No dates are compared: a file is fetched only once."""
        return self.lifts

    def _ask(self, tokens, tool, job):
        """One call that costs files: COROS counts files and links together."""
        if len(self.used) + job['n'] > FILES_A_DAY:
            raise RateLimited('COROS gives 50 workout files a day. The rest follows by itself.')
        self.used += [utc_now()] * job['n']
        return self.call(tokens, tool, job['args'])

    def _embedded(self, tokens, job):
        return fit_files(self._ask(tokens, 'downloadActivityFitFiles', job))

    def _linked(self, tokens, job):
        out = []
        for u in file_links(self._ask(tokens, 'queryActivityFitFileDownloadUrls', job))[:job['n']]:
            if self._transport is None and not _public(u):
                continue
            with self.http() as c:
                try:
                    with c.stream('GET', u) as r:
                        data = b''
                        for part in r.iter_bytes() if r.status_code == 200 else ():
                            data += part
                            if len(data) > MAX_FILE:
                                break
                except httpx.HTTPError as exc:
                    raise _Temporary(f'A COROS file could not be fetched ({type(exc).__name__}).') from None
            if data[8:12] == b'.FIT' and len(data) <= MAX_FILE:
                out.append(data)
        return out

    def _files(self, tokens, job) -> tuple[list[Item], int, str | None]:
        """The FIT files of one workout (or of one day) -> sessions, how many files could not be read, and what is still missing."""
        from . import fit_lifts
        from .exports import ExportError, read_fit
        why = None
        ways = [self._embedded, self._linked]
        for way in reversed(ways) if self.by_link else ways:                           # the way that worked last time goes first
            try:
                files = way(tokens, job)
            except (_Temporary, RateLimited):
                raise
            except ConnectorError as exc:
                files, why = [], why or str(exc)
            if files:
                self.by_link = way == self._linked
                break
        if not files:
            raise ConnectorError(why or f'COROS listed a workout of {job["date"]} but gave no file for it yet.')
        out, unread = [], 0
        for data in files:
            try:
                found = read_fit(data, 'COROS watch', self.tz, synthetic=self._transport is not None)
            except ExportError:
                unread += 1
                continue
            self.lifts += fit_lifts.sessions(data, self.tz, device='COROS watch', item_id=f'coros-{job["key"]}' if 'day' not in job else None,
                                             synthetic=self._transport is not None)
            for it in found:
                key = job['key'] if 'day' not in job else it.id.removeprefix('fit:act:')
                part = 0 if 'day' in job else sum(1 for x in out if x.id.startswith(f'coros-{key}'))        # a triathlon is one file with several sports
                it.id = f'coros-{key}' + (f'-{part + 1}' if part else '')
                it.raw = {'labelId': job['args'].get('labelId'), 'sportType': job['args'].get('sportType'), 'listed_by_reader': it.summary}
                out.append(it)
        return out, unread, f'COROS gave {len(files)} of {job["n"]} workout files of {job["date"]} so far.' if len(files) < job['n'] else None
