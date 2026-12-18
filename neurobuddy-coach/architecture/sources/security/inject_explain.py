"""Add the Atlas explanation panel to the Archify security tree: clicking a box shows what it is, what it does in the
Atlas, what it protects against and why it matters. Usage: python3 inject_explain.py <archify.html> <explain.json> <out.html>"""
import json, sys
src, exp, out = sys.argv[1:4]
html = open(src, encoding='utf-8').read()
MARK = 'Atlas: security explanations'
if MARK not in html:
    data = json.dumps(json.load(open(exp, encoding='utf-8')), ensure_ascii=False).replace('</', '<\\/')
    block = '''<style>/* %s */
#atlas-sx{position:fixed;right:18px;top:18px;width:390px;max-height:calc(100vh - 36px);overflow:auto;z-index:2147483000;
background:#0b1020f5;color:#e8eefc;border:1px solid #22d3ee;border-radius:14px;padding:16px 18px 18px;font:13.5px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;
box-shadow:0 18px 40px -18px #000c;display:none}
#atlas-sx.on{display:block}#atlas-sx .ey{font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;color:#22d3ee;font-weight:600}
#atlas-sx h2{font-size:17px;margin:4px 0 2px}#atlas-sx .sb{color:#94a3b8;margin:0 0 8px}
#atlas-sx .k{font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;color:#94a3b8;margin-top:11px}
#atlas-sx .k.p{color:#fbbf24}#atlas-sx .v{margin:2px 0 0}
#atlas-sx .src{margin-top:12px;font:11px ui-monospace,Menlo,Consolas,monospace;color:#7dd3fc;word-break:break-all}
#atlas-sx button{position:absolute;right:10px;top:8px;background:none;border:0;color:#94a3b8;font-size:20px;cursor:pointer}
#atlas-sx-hint{position:fixed;right:18px;bottom:18px;z-index:2147482999;background:#0b1020e6;color:#cbd5e1;border:1px solid #334155;
border-radius:10px;padding:7px 12px;font:12.5px system-ui,sans-serif}
@media (max-width:820px){#atlas-sx{left:12px;right:12px;width:auto;top:auto;bottom:12px;max-height:55vh}}
</style>
<div id="atlas-sx" role="dialog" aria-live="polite" aria-label="Explanation"><button type="button" aria-label="Close">&times;</button><div id="atlas-sx-body"></div></div>
<div id="atlas-sx-hint">Click any box for a full explanation</div>
<script>/* %s */
(function(){var D=%s,box=document.getElementById('atlas-sx'),body=document.getElementById('atlas-sx-body'),hint=document.getElementById('atlas-sx-hint');
function e(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function show(id){var x=D[id];if(!x)return;hint.style.display='none';
body.innerHTML='<div class="ey">Security method</div><h2>'+e(x.label)+'</h2><p class="sb">'+e(x.sub)+'</p>'+
'<div class="k">In technical terms</div><div class="v">'+e(x.tech)+'</div>'+
'<div class="k">In the Atlas</div><div class="v">'+e(x.atlas)+'</div>'+
'<div class="k p">Protects against</div><div class="v">'+e(x.prot)+'</div>'+
'<div class="k">Why it matters</div><div class="v">'+e(x.why)+'</div>'+
'<div class="src">Code: '+x.src.map(e).join('<br>')+'</div>';box.classList.add('on');box.scrollTop=0}
document.addEventListener('click',function(ev){var n=ev.target.closest&&ev.target.closest('[data-node-id]');if(n)show(n.getAttribute('data-node-id'))},true);
document.addEventListener('keydown',function(ev){if(ev.key==='Escape')box.classList.remove('on');
if((ev.key==='Enter'||ev.key===' ')&&document.activeElement&&document.activeElement.closest){var n=document.activeElement.closest('[data-node-id]');if(n)show(n.getAttribute('data-node-id'))}},true);
box.querySelector('button').addEventListener('click',function(){box.classList.remove('on')});})();
</script>''' % (MARK, MARK, data)
    i = html.rfind('</body>')
    html = html[:i] + block + html[i:]
open(out, 'w', encoding='utf-8').write(html)
print('ok', len(html))
