"""Pseudonyms and data minimisation for everything sent to the AI (security plan item 13).

Anthropic has to read what it analyses, so encryption cannot hide it. What can be done: athlete and team names never
leave the Atlas. Before a request goes out, every known athlete and team name (the full name and each part of it of 3+
letters) is replaced by a stable code such as "Athlete-7KQ2" or "Team-M3XD", and email addresses are removed. The
answer comes back with the codes, which are swapped back to the names for the coach. Codes are an HMAC of the athlete
or team id under a key derived from the Atlas data key: stable (so prompt caching still works) and meaningless outside.

Limits, said plainly: a name the Atlas does not know (a coach's or a doctor's name typed into a note) is not replaced;
nicknames and misspellings are not caught.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
from typing import Callable

EMAIL = re.compile(r'[\w.+-]+@[\w-]+(\.[\w-]+)+')
_source: Callable[[], list[tuple[str, str, str]]] | None = None   # -> [(kind 'athlete'|'team', id, name)]
_key: Callable[[], bytes] | None = None


def configure(source, key) -> None:
    global _source, _key
    _source, _key = source, key


def enabled() -> bool:
    return _source is not None and _key is not None


_VOCAB: set[str] | None = None


def _vocabulary() -> set[str]:
    """Words of the Atlas's own prompts: a first name or surname that is also one of these words ("Will", "Sleep")
    is not swapped on its own, so the instructions are never rewritten. The full name is always swapped."""
    global _VOCAB
    if _VOCAB is None:
        words = set()
        try:
            from .. import ai_analysis
            from . import coach_chat, reports_chat, ui_modes, modes_common
            for mod in (ai_analysis, coach_chat, reports_chat, ui_modes, modes_common):
                for v in vars(mod).values():
                    if isinstance(v, str) and len(v) > 200:
                        words |= {w.lower() for w in re.findall(r'[A-Za-z]{3,}', v)}
        except Exception:
            pass
        _VOCAB = words
    return _VOCAB


def _code(kind: str, ident: str) -> str:
    d = hmac.new(_key(), f'{kind}:{ident}'.encode(), hashlib.sha256).digest()
    tag = base64.b32encode(d).decode()[:4]
    return f'{"Athlete" if kind == "athlete" else "Team"}-{tag}'


class Mapping:
    def __init__(self):
        self.forward: list[tuple[re.Pattern, str]] = []
        self.back: dict[str, str] = {}
        self._back_rx = None
        if not enabled():
            return
        pairs = []
        for kind, ident, name in _source():
            name = (name or '').strip()
            if len(name) < 2:
                continue
            code = _code(kind, ident)
            self.back[code] = name
            pairs.append((name, code))
            parts = [p for p in re.split(r'[\s\-]+', name) if len(p) >= 3 and p.lower() not in _vocabulary()]
            if len(parts) > 1 or (parts and parts[0] != name):
                pairs += [(p, code) for p in parts]
        # longest first so "Jane Doe" is replaced before "Jane"
        seen = set()
        for text, code in sorted(pairs, key=lambda x: -len(x[0])):
            if text.lower() in seen:
                continue
            seen.add(text.lower())
            self.forward.append((re.compile(r'(?<![\w-])' + re.escape(text) + r'(?![\w-])', re.I), code))
        self._back_rx = re.compile('|'.join(re.escape(c) for c in self.back)) if self.back else None

    def hide(self, text: str) -> str:
        if not isinstance(text, str) or not text:
            return text
        text = EMAIL.sub('[email removed]', text)
        for rx, code in self.forward:
            text = rx.sub(code, text)
        return text

    def show(self, text: str) -> str:
        if not isinstance(text, str) or not self._back_rx:
            return text
        return self._back_rx.sub(lambda m: self.back[m.group(0)], text)

    def hide_obj(self, obj):
        """Strings inside system blocks / messages (text and tool content); images and other binary blocks unchanged."""
        if isinstance(obj, str):
            return self.hide(obj)
        if isinstance(obj, list):
            return [self.hide_obj(x) for x in obj]
        if isinstance(obj, dict):
            if obj.get('type') in ('image', 'document') and 'source' in obj:
                return obj
            return {k: (v if k in ('type', 'role', 'cache_control', 'media_type', 'id', 'tool_use_id') else self.hide_obj(v))
                    for k, v in obj.items()}
        return obj

    def show_obj(self, obj):
        if isinstance(obj, str):
            return self.show(obj)
        if isinstance(obj, list):
            return [self.show_obj(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self.show_obj(v) for k, v in obj.items()}
        return obj
