"""Dropbox (App folder) for video and other files no watch app pushes (owner 2026-12-11). The athlete connects Dropbox
from their Atlas; every file they save into Dropbox's "Apps/<FloLabs app name>" folder (a sprint clip, a lifting set,
a lab PDF) arrives in their Atlas and the any-file sorter puts it on the right shelf (P03 / P04 / P11 video ...).

Dropbox Developer Terms (checked 2026-12-11): user data only as the user authorizes (the consent text names the AI);
production status needs Dropbox's approval (development mode links at most 500 users; production must be requested
within two weeks of the 50th). OAuth 2.0 code flow with token_access_type=offline (short access token + refresh token),
scopes files.metadata.read files.content.read; App folder access only, so the Atlas never sees the rest of Dropbox.
Webhook: GET ?challenge= echo; POST signed X-Dropbox-Signature = hex HMAC-SHA256(app secret, body), body
{"list_folder": {"accounts": [...]}}. Disconnect = POST /2/auth/token/revoke.
"""
from __future__ import annotations

import hashlib
import hmac
import json

from .base import ConnectorError, FileRefused, NotAllowed, Provider, TokenSet, utc_now

AUTH = 'https://www.dropbox.com/oauth2/authorize'
API = 'https://api.dropboxapi.com'
CONTENT = 'https://content.dropboxapi.com'
SCOPE = 'files.metadata.read files.content.read'
MAX_FILE = 2 * 1024 ** 3


def signature_ok(body: bytes, header: str | None, app_secret: str) -> bool:
    if not header or not app_secret:
        return False
    return hmac.compare_digest(hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest(), header.strip().lower())


class Dropbox(Provider):
    id, name = 'dropbox', 'Dropbox'
    kinds = ('file',)                # files, not sessions: routes.sync_files hands each one to the any-file sorter
    file_source = True
    pipelines = {}
    docs_url = 'https://www.dropbox.com/developers/documentation/http/documentation'
    register_url = 'https://www.dropbox.com/developers/apps'
    terms_note = ('Dropbox Developer Terms: files used only as the athlete authorizes; App folder only; production '
                  'approval needed past 50 athletes.')
    history_note = 'Files the athlete saves into the Atlas folder in Dropbox (videos, PDFs, recordings).'

    def _check(self, r, what):
        """Dropbox says why in the JSON body (error_summary). A missing permission also answers 401, so without the reason it
        would read as "connect again", which alone does not help."""
        if r.status_code < 400 or r.status_code == 429:
            return super()._check(r, what)
        try:
            d = r.json()
        except ValueError:
            d = {}
        d = d if isinstance(d, dict) else {}
        why = str(d.get('error_summary') or '').strip('/. ')[:80]
        if why.startswith('missing_scope'):
            need = (d.get('error') or {}).get('required_scope') if isinstance(d.get('error'), dict) else None
            raise NotAllowed(f'Dropbox does not let the Atlas read {what}: the permission {str(need or "files.content.read")[:60]} is missing. '
                             'FloLabs switches it on in the Dropbox App Console (Permissions, then Submit). After that, disconnect Dropbox here and connect it again.')
        if r.status_code in (401, 403) or not why:
            return super()._check(r, what)
        raise ConnectorError(f'Dropbox answered {r.status_code} for {what} ({why}).')

    def _auth(self, tokens):
        return {'Authorization': f'Bearer {tokens.access_token}'}

    def authorize_url(self, redirect_uri, state, code_challenge):
        # force_reauthentication: Dropbox signs out whoever is signed in to it in this browser and shows its login, so on a
        # shared computer an athlete can't connect someone else's Dropbox by mistake (owner 2026-12-23).
        cid, _ = self.credentials()
        return self._q(AUTH, {'client_id': cid, 'response_type': 'code', 'redirect_uri': redirect_uri, 'state': state,
                              'token_access_type': 'offline', 'scope': SCOPE, 'force_reauthentication': 'true'})

    def _token(self, data, what):
        cid, secret = self.credentials()
        with self.http() as c:
            r = self._check(c.post(f'{API}/oauth2/token', data={'client_id': cid, 'client_secret': secret, **data}), what)
        d = r.json() or {}
        if not d.get('access_token'):
            raise ConnectorError('Dropbox did not return an access key.')
        return TokenSet(d['access_token'], d.get('refresh_token'), utc_now() + float(d.get('expires_in') or 14400),
                        d.get('account_id'), d.get('scope') or SCOPE)

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Dropbox access expired; connect again.')
        new = self._token({'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access')
        new.refresh_token, new.user_id = tokens.refresh_token, tokens.user_id      # Dropbox keeps the refresh token
        return new

    def revoke(self, tokens):
        with self.http() as c:
            r = c.post(f'{API}/2/auth/token/revoke', headers=self._auth(tokens))
        if r.status_code not in (200, 401):
            self._check(r, 'disconnecting')

    def list_items(self, tokens, kind, start, end, cached=None):
        return []

    def list_files(self, tokens) -> list[dict]:
        """Files in the App folder (top level and sub-folders): id, name, size, content_hash, client_modified."""
        out, cursor = [], None
        with self.http() as c:
            for _ in range(20):
                if cursor:
                    r = c.post(f'{API}/2/files/list_folder/continue', headers=self._auth(tokens), json={'cursor': cursor})
                else:
                    r = c.post(f'{API}/2/files/list_folder', headers=self._auth(tokens), json={'path': '', 'recursive': True})
                d = self._check(r, 'the Atlas folder').json() or {}
                out += [e for e in d.get('entries') or [] if e.get('.tag') == 'file']
                cursor = d.get('cursor')
                if not d.get('has_more'):
                    break
        return out

    def download(self, tokens, file_id: str, fh) -> int:
        """Stream one file into fh (an open binary file). -> bytes written."""
        size = 0
        with self.http() as c:
            with c.stream('POST', f'{CONTENT}/2/files/download',
                          headers={**self._auth(tokens), 'Dropbox-API-Arg': json.dumps({'path': file_id})}) as r:
                if r.status_code != 200:
                    r.read()
                    self._check(r, 'a file')
                    raise ConnectorError(f'Dropbox answered {r.status_code} for a file.')
                for chunk in r.iter_bytes(8 * 1024 * 1024):
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise FileRefused('A file in the Atlas folder is larger than 2 GB; it was skipped.')
                    fh.write(chunk)
        return size
