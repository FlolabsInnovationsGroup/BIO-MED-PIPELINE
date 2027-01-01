"""The plain frame of every athlete-facing page: HTML and CSS only, no script, no tracking."""
from __future__ import annotations

from html import escape

STYLE = """
*{box-sizing:border-box}body{margin:0;font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f4f6f8;color:#1c2430}
main{max-width:760px;margin:0 auto;padding:20px 16px 60px}h1{font-size:1.5rem;margin:.2em 0}h2{font-size:1.15rem;margin:0 0 .3em}
.card{background:#fff;border:1px solid #dde3ea;border-radius:12px;padding:18px;margin:16px 0}
.intro{color:#4a5563;font-size:.95rem}.q{border:0;border-bottom:1px solid #eef1f4;margin:0;padding:12px 0}.q:last-of-type{border-bottom:0}
.q legend{font-weight:600;padding:0;margin-bottom:6px}.opts{display:flex;flex-wrap:wrap;gap:6px}
.opts label{display:inline-flex;align-items:center;gap:6px;border:1px solid #cfd7e0;border-radius:999px;padding:6px 12px;cursor:pointer;font-size:.92rem;background:#fafbfc}
.opts input{accent-color:#1f6feb}.opts label:has(input:checked){background:#e7f0ff;border-color:#1f6feb}
.ten label{min-width:42px;justify-content:center;padding:6px 8px}.anchors{display:flex;justify-content:space-between;font-size:.8rem;color:#6b7684;margin-top:4px}
textarea{width:100%;min-height:96px;font:inherit;border:1px solid #cfd7e0;border-radius:8px;padding:10px}
button{font:inherit;font-weight:600;background:#1f6feb;color:#fff;border:0;border-radius:10px;padding:12px 22px;cursor:pointer}
.err{background:#fdecea;border:1px solid #f5c2bd;color:#8a1c12;border-radius:10px;padding:12px}.small{font-size:.85rem;color:#6b7684}
.src{font-size:.78rem;color:#8a94a1;margin-top:8px}
"""


def page(title: str, body: str) -> str:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="robots" content="noindex,nofollow"><title>{escape(title)}</title><style>{STYLE}</style></head>'
            f'<body><main>{body}</main></body></html>')
