"""Build the Atlas pipeline math wheel (Archify Atlas-view style) as one standalone HTML file.
Usage: python3 gen_wheel.py <out.html>
No external requests: inline CSS and JS only (fits the Architecture route's strict CSP)."""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wheel_data as W

DESC = {
    'P01': 'Heart, lungs, blood and pulse: HRV, heart rate response, VO2max, lactate thresholds, blood markers, PPG and breathing.',
    'P02': 'The Neuro-Buddy EEG engine: spectrum, band power, alpha peak, 1/f slope, P300, motor rhythms and sleep EEG.',
    'P03': 'Movement from video and sensors: running gait, lifting, cycling and swimming form, and muscle activity (EMG).',
    'P04': 'Strength, sprint and endurance: 1RM estimates, the sprint force-velocity profile, running economy and race equivalents.',
    'P05': 'Daily recovery and readiness: sleep, wellness, soreness, the morning heart check, sleep studies and recovery blood.',
    'P06': 'Mood, stress and well-being from the emailed check-in, and skin conductance at rest.',
    'P07': 'Food, body weight and body fat: a full nutrient sum per day, per-kg values and energy availability.',
    'P08': 'Weather, heat and travel: dew point, heat index, WBGT and jet lag adaptation.',
    'P09': 'Changes from baseline in blood, resting EEG and screening tests linked with injury in published studies.',
    'P11': 'Competition results per sport and event, with the same video engine as training.',
}

def build():
    pipes = []
    for p in W.P:
        mods = []
        for m in p['modules']:
            mods.append({'id': m['id'], 'name': m['name'], 'calcs': [
                {'n': c[0], 'f': c[1], 't': c[2], 'a': c[3], 'w': c[4], 'l': c[5]} for c in m['calcs']]})
        pipes.append({'id': p['id'], 'name': p['name'], 'color': p['color'], 'desc': DESC[p['id']], 'modules': mods})
    base = {'title': W.BASELINE['title'], 'sub': W.BASELINE['sub'],
            'calcs': [{'n': c[0], 'f': c[1], 't': c[2], 'a': c[3], 'w': c[4], 'l': c[5]} for c in W.BASELINE['calcs']]}
    links = [{'s': a, 'd': b, 'n': n} for a, b, n in W.LINKS]
    data = json.dumps({'pipes': pipes, 'base': base, 'links': links}, ensure_ascii=False).replace('</', '<\\/')
    return TEMPLATE.replace('__DATA__', data)

TEMPLATE = r'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Atlas pipelines: the math wheel</title>
<style>
:root{--bg:#060914;--panel:#0b1020;--border:#1c2540;--text:#e8eefc;--muted:#8d9bbd;--blue:#60A5FA;--gold:#FBBF24}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font:13px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
.app{display:flex;flex-direction:column;height:100vh;border:1px solid var(--border);border-radius:12px;overflow:hidden}
header{display:flex;align-items:center;gap:12px;padding:12px 18px;border-bottom:1px solid var(--border)}
header .t{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:14px;color:var(--muted)}header .t b{color:var(--text)}
header .sp{flex:1}button{border:1px solid var(--border);border-radius:6px;padding:5px 12px;background:none;color:var(--text);cursor:pointer;font:inherit;font-size:12px}
button:hover{background:#ffffff10}
main{flex:1;display:flex;min-height:0}
.stage{flex:1;position:relative;min-width:0}
svg{width:100%;height:100%;display:block}
.side{width:400px;flex:none;overflow:auto;border-left:1px solid var(--border);padding:14px 18px 28px;background:var(--panel)}
.h{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:16px 0 8px}.h:first-child{margin-top:0}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:8px}.card{border:1px solid var(--border);border-radius:8px;padding:8px 10px}
.card b{display:block;font-family:ui-monospace,Menlo,monospace;font-size:20px}.card span{color:var(--muted);font-size:12px}
.hist{display:flex;align-items:flex-end;gap:6px;height:70px}.hist div{flex:1;border-radius:3px 3px 0 0;background:#64748b}.hist div.hot{background:var(--gold)}
.hl{display:flex;justify-content:space-between;color:var(--muted);font-size:11px;margin-top:4px}
.row{display:flex;align-items:center;gap:8px;padding:5px 6px;border-radius:6px;cursor:pointer}.row:hover,.row.on{background:#34d39918}
.row .dot{width:9px;height:9px;border-radius:50%;flex:none}.row .nm{flex:1;font-family:ui-monospace,Menlo,monospace;font-size:12px}.row .ct{color:var(--muted);font-family:ui-monospace,monospace;font-size:12px}
.p{color:var(--muted);margin:4px 0 10px}
h2{font-size:17px;margin:2px 0 2px}h3{font-size:13px;margin:16px 0 6px;color:var(--text)}
.calc{border:1px solid var(--border);border-radius:8px;padding:9px 11px;margin:8px 0;cursor:pointer}
.calc.on{border-color:var(--gold);box-shadow:0 0 0 1px var(--gold) inset}
.calc .cn{font-weight:600}.calc .cf{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11.5px;background:#ffffff08;border-radius:6px;padding:6px 8px;margin:6px 0;white-space:pre-wrap;color:#cfe1ff}
.calc .k{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em;margin-top:6px}
.calc .v{margin:1px 0 0}
.lvl{display:inline-block;font-size:10.5px;border-radius:9px;padding:0 7px;margin-left:6px;border:1px solid var(--border);color:var(--muted)}
.tip{position:absolute;pointer-events:none;background:#0b1020ee;border:1px solid var(--border);border-radius:6px;padding:4px 8px;font-size:12px;display:none;max-width:280px}
.legend{position:absolute;left:16px;bottom:12px;color:var(--muted);font-size:11.5px;line-height:1.7}
.legend i{display:inline-block;width:9px;height:9px;border-radius:50%;margin:0 5px 0 12px;vertical-align:-1px}.legend i:first-child{margin-left:0}
.arc{cursor:pointer}.arc:focus{outline:none}.arc:focus path.band{stroke:#fff;stroke-width:1}
.spike{cursor:pointer}
@media (max-width:900px){main{flex-direction:column}.side{width:auto;border-left:0;border-top:1px solid var(--border);max-height:50vh}.stage{min-height:420px}}
</style></head><body>
<div class="app">
<header><span class="t"><b>Atlas</b> <span id="totals"></span></span><span class="sp"></span>
<button id="clear" type="button">Clear selection</button></header>
<main><div class="stage" id="stage"><svg id="svg" viewBox="-500 -500 1000 1000" role="img" aria-label="Pipeline math wheel"></svg>
<div class="tip" id="tip"></div>
<div class="legend"><i style="background:var(--blue)"></i>arithmetic or statistic<i style="background:var(--gold)"></i>model fit or signal processing<br>Arc = pipeline, tick = part, spike = calculation (longer = deeper), curve = shared data or shared engine, centre = baseline engine</div>
</div>
<aside class="side" id="side" aria-live="polite"></aside></main></div>
<script>
const D = __DATA__;
const NS='http://www.w3.org/2000/svg', svg=document.getElementById('svg'), side=document.getElementById('side'), tip=document.getElementById('tip');
const R0=150, R1=300, R2=318, TICK=286;
let sel=null, selCalc=null, weights=D.pipes.map(()=>1), anim=null;
const nCalc=p=>p.modules.reduce((s,m)=>s+m.calcs.length,0);
const allCalcs=[].concat(...D.pipes.map(p=>[].concat(...p.modules.map(m=>m.calcs)))).concat(D.base.calcs);
document.getElementById('totals').textContent=D.pipes.length+' pipelines · '+D.pipes.reduce((s,p)=>s+p.modules.length,0)+' parts · '+D.pipes.reduce((s,p)=>s+nCalc(p),0)+' calculations · '+D.links.length+' shared links';
function el(t,a,parent){const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(parent)parent.appendChild(e);return e}
function pol(r,a){return [r*Math.cos(a-Math.PI/2), r*Math.sin(a-Math.PI/2)]}
function arcPath(r,a0,a1){const [x0,y0]=pol(r,a0),[x1,y1]=pol(r,a1);return `M${x0} ${y0}A${r} ${r} 0 ${a1-a0>Math.PI?1:0} 1 ${x1} ${y1}`}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function layout(){
  const GAP=0.035, tot=weights.reduce((s,w,i)=>s+w*nCalc(D.pipes[i]),0), avail=2*Math.PI-GAP*D.pipes.length;
  let a=GAP/2; const out=[];
  D.pipes.forEach((p,i)=>{const span=avail*weights[i]*nCalc(p)/tot; const L={a0:a,a1:a+span,mods:{},calcs:[]};
    const n=nCalc(p); let k=0;
    p.modules.forEach(m=>{const ma0=a+span*k/n; m.calcs.forEach(c=>{L.calcs.push({c,ang:a+span*(k+0.5)/n,m});k++});
      L.mods[m.id]={a0:ma0,a1:a+span*k/n,mid:(ma0+a+span*k/n)/2}});
    out.push(L); a+=span+GAP});
  return out}
function draw(){
  svg.textContent=''; const L=layout();
  el('circle',{cx:0,cy:0,r:R0,fill:'none',stroke:'#1c2540'},svg);
  el('circle',{cx:0,cy:0,r:TICK-14,fill:'none',stroke:'#141b30'},svg);
  // shared-data curves
  const g=el('g',{},svg);
  D.links.forEach(l=>{const [sp,sm]=l.s.split('.'),[dp,dm]=l.d.split('.');
    const si=D.pipes.findIndex(p=>p.id===sp), di=D.pipes.findIndex(p=>p.id===dp);
    const a=L[si].mods[sm].mid, b=L[di].mods[dm].mid; const [x0,y0]=pol(TICK-16,a),[x1,y1]=pol(TICK-16,b);
    const [cx0,cy0]=pol(R0*0.55,a),[cx1,cy1]=pol(R0*0.55,b);
    const on=sel===null||sel===si||sel===di;
    const path=el('path',{d:`M${x0} ${y0}C${cx0} ${cy0} ${cx1} ${cy1} ${x1} ${y1}`,fill:'none',stroke:D.pipes[si].color,'stroke-width':on&&sel!==null?2.2:1.4,opacity:sel===null?.55:(on?.95:.08)},g);
    path.addEventListener('mousemove',e=>showTip(e,l.n+' ('+l.s+' → '+l.d+')'));path.addEventListener('mouseleave',hideTip)});
  // centre
  const cg=el('g',{class:'arc',tabindex:0,role:'button','aria-label':'Shared baseline engine'},svg);
  el('circle',{cx:0,cy:0,r:62,fill:sel==='base'?'#1b2a4a':'#0e1530',stroke:'#2b3a63'},cg);
  el('text',{x:0,y:-6,'text-anchor':'middle',fill:'#e8eefc','font-size':15,'font-weight':600},cg).textContent='Baseline';
  el('text',{x:0,y:13,'text-anchor':'middle',fill:'#8d9bbd','font-size':11.5},cg).textContent='engine, z and |z| ≥ 3';
  cg.addEventListener('click',()=>select('base'));cg.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' ')select('base')});
  // pipelines
  D.pipes.forEach((p,i)=>{const Li=L[i], dim=sel!==null&&sel!==i, op=dim?.22:1;
    const ag=el('g',{class:'arc',tabindex:0,role:'button','aria-label':p.id+' '+p.name,opacity:op},svg);
    el('path',{class:'band',d:arcPath(R1,Li.a0,Li.a1),stroke:p.color,'stroke-width':4,fill:'none'},ag);
    const hit=el('path',{d:arcPath(R1-8,Li.a0,Li.a1),stroke:'transparent','stroke-width':40,fill:'none'},ag);
    // module ticks
    p.modules.forEach(m=>{const M=Li.mods[m.id];
      el('path',{d:arcPath(TICK,M.a0+0.004,M.a1-0.004),stroke:p.color,'stroke-width':7,fill:'none',opacity:.35},ag);
      const [tx0,ty0]=pol(TICK-12,M.mid),[tx1,ty1]=pol(TICK+4,M.mid);el('line',{x1:tx0,y1:ty0,x2:tx1,y2:ty1,stroke:p.color,'stroke-width':1.5},ag)});
    // label
    const mid=(Li.a0+Li.a1)/2, deg=mid*180/Math.PI, flip=deg>90&&deg<270, rl=R2+118;
    const [lx,ly]=pol(rl,mid); const lab=el('text',{x:lx,y:ly,'text-anchor':'middle','dominant-baseline':'middle',fill:p.color,'font-size':sel===i?16:13.5,'font-family':'ui-monospace,Menlo,monospace',transform:`rotate(${flip?deg+180:deg} ${lx} ${ly})`},ag);
    lab.textContent=p.id+' '+p.name; if(dim&&Li.a1-Li.a0<0.3)lab.textContent=p.id;
    if(sel===i)p.modules.forEach(m=>{const M=Li.mods[m.id],md=M.mid*180/Math.PI,fl=md>180,[mx,my]=pol(TICK-24,M.mid);
      const t=el('text',{x:mx,y:my,'text-anchor':fl?'start':'end','dominant-baseline':'middle',fill:'#e2e8f0','font-size':11.5,stroke:'#060914','stroke-width':4,'paint-order':'stroke',transform:`rotate(${fl?md+90:md-90} ${mx} ${my})`},ag);t.textContent=m.name});
    ag.addEventListener('click',()=>select(sel===i?null:i));ag.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' ')select(sel===i?null:i)});
    ag.addEventListener('mousemove',e=>showTip(e,p.id+' '+p.name+' · '+p.modules.length+' parts · '+nCalc(p)+' calculations'));ag.addEventListener('mouseleave',hideTip);
    // spikes
    Li.calcs.forEach(o=>{const len=[0,34,58,88][o.c.l], [x0,y0]=pol(R2,o.ang),[x1,y1]=pol(R2+len,o.ang);
      const on=selCalc===o.c, sg=el('g',{class:'spike',opacity:op},svg), col=o.c.l===3?'#FBBF24':'#60A5FA';
      el('line',{x1:x0,y1:y0,x2:x1,y2:y1,stroke:on?'#fff':p.color,'stroke-width':on?2.5:1.6,opacity:.85},sg);
      el('circle',{cx:x1,cy:y1,r:on?6:4,fill:col,stroke:on?'#fff':'none'},sg);
      const [hx,hy]=pol(R2+len/2,o.ang); el('circle',{cx:hx,cy:hy,r:Math.max(10,len/2),fill:'transparent'},sg);
      sg.addEventListener('click',ev=>{ev.stopPropagation();selCalc=o.c;if(sel!==i){select(i,true)}else{draw();renderSide()}scrollToCalc()});
      sg.addEventListener('mousemove',e=>showTip(e,p.id+' · '+o.m.name+': '+o.c.n));sg.addEventListener('mouseleave',hideTip)});
  })}
function showTip(e,t){const r=document.getElementById('stage').getBoundingClientRect();tip.textContent=t;tip.style.display='block';tip.style.left=(e.clientX-r.left+14)+'px';tip.style.top=(e.clientY-r.top+10)+'px'}
function hideTip(){tip.style.display='none'}
function animateTo(target){const from=weights.slice(), t0=performance.now();cancelAnimationFrame(anim);
  const step=t=>{const k=Math.min(1,(t-t0)/450), e=k<.5?2*k*k:1-Math.pow(-2*k+2,2)/2;weights=from.map((w,i)=>w+(target[i]-w)*e);draw();if(k<1)anim=requestAnimationFrame(step)};anim=requestAnimationFrame(step)}
function select(i,keepCalc){sel=i;if(!keepCalc)selCalc=null;
  const target=D.pipes.map((p,j)=>{if(typeof i!=='number')return 1;const tot=D.pipes.reduce((s,q)=>s+nCalc(q),0);return j===i?Math.max(1,0.45*(tot-nCalc(p))/(0.55*nCalc(p))):1});
  animateTo(target);renderSide();side.scrollTop=0;if(keepCalc)setTimeout(scrollToCalc,30)}
function calcHTML(c,idx){return `<div class="calc${selCalc===c?' on':''}" data-i="${idx}"><div class="cn">${esc(c.n)}<span class="lvl">${['','arithmetic','statistic','model or signal'][c.l]}</span></div>
<div class="cf">${esc(c.f)}</div><div class="k">In technical terms</div><div class="v">${esc(c.t)}</div>
<div class="k">In the Atlas</div><div class="v">${esc(c.a)}</div><div class="k">Why it matters</div><div class="v">${esc(c.w)}</div></div>`}
function renderSide(){let h='';
  if(sel===null){
    const lv=[1,2,3].map(l=>allCalcs.filter(c=>c.l===l).length), mx=Math.max(...lv);
    h+=`<div class="h">Selection</div><p class="p">Hover the wheel for names. Click a pipeline arc to open it and see the math of each calculation, click a spike for one calculation, or click the centre for the baseline engine every pipeline shares.</p>
<div class="h">Totals</div><div class="cards"><div class="card"><b>${D.pipes.length}</b><span>pipelines</span></div><div class="card"><b>${D.pipes.reduce((s,p)=>s+p.modules.length,0)}</b><span>parts</span></div>
<div class="card"><b>${D.pipes.reduce((s,p)=>s+nCalc(p),0)}</b><span>calculations</span></div><div class="card"><b>${D.links.length}</b><span>shared links</span></div></div>
<div class="h">Calculation depth</div><div class="hist">${lv.map((v,k)=>`<div class="${k===2?'hot':''}" style="height:${Math.max(4,70*v/mx)}px" title="${v}"></div>`).join('')}</div>
<div class="hl"><span>arithmetic ${lv[0]}</span><span>statistic ${lv[1]}</span><span>model or signal ${lv[2]}</span></div>
<div class="h">Pipelines · parts / calculations</div>
<div class="row" data-p="base"><span class="dot" style="background:#e8eefc"></span><span class="nm">Baseline engine</span><span class="ct">shared / ${D.base.calcs.length}</span></div>`+
    D.pipes.map((p,i)=>`<div class="row" data-p="${i}"><span class="dot" style="background:${p.color}"></span><span class="nm">${p.id} ${esc(p.name)}</span><span class="ct">${p.modules.length} / ${nCalc(p)}</span></div>`).join('');
  } else if(sel==='base'){
    h+=`<div class="h">Selection</div><h2>${esc(D.base.title)}</h2><p class="p">${esc(D.base.sub)}. The same code runs for every metric in every pipeline, so a flag means the same thing everywhere.</p>`+D.base.calcs.map((c,k)=>calcHTML(c,'b'+k)).join('');
  } else {const p=D.pipes[sel];
    const ins=D.links.filter(l=>l.d.startsWith(p.id+'.')),outs=D.links.filter(l=>l.s.startsWith(p.id+'.'));
    h+=`<div class="h">Selection</div><h2 style="color:${p.color}">${p.id} ${esc(p.name)}</h2><p class="p">${esc(p.desc)} Every result below is compared with the athlete's own baseline by the shared baseline engine (z score, flag at |z| ≥ 3).</p>`;
    p.modules.forEach((m,mi)=>{h+=`<h3>${esc(m.name)}</h3>`+m.calcs.map((c,k)=>calcHTML(c,mi+'.'+k)).join('')});
    if(ins.length||outs.length){h+='<div class="h">Shared with other pipelines</div>'+ins.concat(outs).map(l=>`<p class="p" style="margin:3px 0">${esc(l.s)} → ${esc(l.d)}: ${esc(l.n)}</p>`).join('')}
  }
  side.innerHTML=h;
  side.querySelectorAll('.row').forEach(r=>r.addEventListener('click',()=>{const v=r.dataset.p;select(v==='base'?'base':+v)}));
  side.querySelectorAll('.calc').forEach(d=>d.addEventListener('click',()=>{const id=d.dataset.i;
    if(typeof sel==='number'){const [mi,k]=id.split('.').map(Number);selCalc=D.pipes[sel].modules[mi].calcs[k];draw();
      side.querySelectorAll('.calc').forEach(x=>x.classList.toggle('on',x===d))}}));
}
function scrollToCalc(){const on=side.querySelector('.calc.on');if(on)on.scrollIntoView({block:'center',behavior:'smooth'})}
document.getElementById('clear').addEventListener('click',()=>select(null));
document.addEventListener('keydown',e=>{if(e.key==='Escape')select(null)});
svg.addEventListener('click',e=>{if(e.target===svg)select(null)});
draw();renderSide();
</script></body></html>'''

if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else 'wheel.html'
    open(out, 'w').write(build())
    print('wrote', out, os.path.getsize(out))
