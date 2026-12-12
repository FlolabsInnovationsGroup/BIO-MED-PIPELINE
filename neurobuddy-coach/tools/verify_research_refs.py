"""Re-check every study in backend/atlas/research.py against its Crossref record (owner 2026-12-12).

Run from neurobuddy-coach/:  python tools/verify_research_refs.py
For each DOI it fetches https://api.crossref.org/works/<doi> and checks that the record exists and that the year, the
first author's family name and the first words of the title match the library. Exit code 1 if anything differs.
Crossref lists no authors for a few consensus statements; those are reported as "no authors on Crossref" and pass.
"""
from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.atlas.research import REFERENCES  # noqa: E402


def norm(s: str) -> str:
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9 ]+', ' ', re.sub(r'<[^>]+>', ' ', s)).split() and ' '.join(re.sub(r'[^a-z0-9 ]+', ' ', s).split())


def main() -> int:
    bad = 0
    for key, ref in REFERENCES.items():
        url = 'https://api.crossref.org/works/' + urllib.parse.quote(ref['doi'], safe='/()')
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'atlas-reference-check'}), timeout=30) as r:
                msg = json.load(r)['message']
        except Exception as exc:  # noqa: BLE001
            print(f'FAIL {key}: {ref["doi"]} not found ({exc})'); bad += 1; continue
        problems = []
        years = {p[0] for k in ('published-print', 'published-online', 'issued') for p in (msg.get(k) or {}).get('date-parts', []) if p}
        if ref['year'] not in years:
            problems.append(f'year {ref["year"]} not in {sorted(years)}')
        title = norm((msg.get('title') or [''])[0])
        if norm(ref['title'])[:25] not in title and title[:25] not in norm(ref['title']):
            problems.append(f'title differs: {title[:80]}')
        authors = msg.get('author') or []
        if authors:
            fam = norm(authors[0].get('family', ''))
            if fam.split()[0] not in norm(ref['authors'].split(',')[0]):
                problems.append(f'first author {fam} not in "{ref["authors"].split(",")[0]}"')
        print(('FAIL ' if problems else 'ok   ') + key + ('' if authors else ' (no authors on Crossref)') + ('; ' + '; '.join(problems) if problems else ''))
        bad += bool(problems)
        time.sleep(0.2)
    print(f'{len(REFERENCES) - bad} of {len(REFERENCES)} references match Crossref')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
