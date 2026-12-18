"""Archify tree input for the Security view (owner 2026-12-14 15:31Z). Usage: python3 gen_tree.py <rev> <out.json> <explain.json>"""
import json, re, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sec_data as S
REV, OUT, EXP = sys.argv[1], sys.argv[2], sys.argv[3]
REPO_DIR = os.environ.get('REPO_DIR', '/tmp/latest/BIO-MED-PIPELINE-8a92637')
def srcs(lst):
    out = []
    for p, rx in lst:
        L = open(os.path.join(REPO_DIR, p)).read().splitlines()
        i = next(i for i, l in enumerate(L) if re.search(rx, l)) + 1
        out.append({"path": p, "line": i, "end_line": i})
    return out
nodes, exp = [], {}
def add(t, parent=None):
    nid, label, sub, tech, atlas, prot, why, s = t[:8]
    n = {"id": nid, "label": label, "sublabel": sub, "sources": srcs(s)}
    if parent: n["parent"] = parent
    nodes.append(n)
    exp[nid] = {"label": label, "sub": sub, "tech": tech, "atlas": atlas, "prot": prot, "why": why,
                "src": [f"{x['path']}:{x['line']}" for x in n["sources"]]}
add(S.ROOT)
for b in S.BRANCHES:
    add(b, 'security')
    for l in b[8]:
        add(l, b[0])
doc = {"schema_version": 1, "diagram_type": "tree",
       "meta": {"title": "Atlas security", "subtitle": "Every protection in the Atlas code. Click any box for what it is, what it does in the Atlas, what it protects against and why it matters.",
                "output": "security.html", "quality_profile": "showcase", "feedback_links": False,
                "repository": {"url": "https://github.com/FlolabsInnovationsGroup/BIO-MED-PIPELINE.git", "provider": "github",
                               "link_mode": "local-only", "revision": REV}},
       "layout": {"direction": "right"},
       "nodes": nodes}
json.dump(doc, open(OUT, 'w'), indent=1)
json.dump(exp, open(EXP, 'w'), ensure_ascii=False)
print(len(nodes), 'nodes')
