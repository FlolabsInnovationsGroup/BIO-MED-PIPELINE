import sys
SNIP='''<script>/* Atlas: open each box's explanation as soon as the box is clicked (owner 2026-12-14). */(function(){function go(e){var n=e.target&&e.target.closest&&e.target.closest('[data-node-id]');if(!n)return;setTimeout(function(){var b=document.getElementById('btn-focus-explain');if(b&&b.offsetParent!==null)b.click();},80);}document.addEventListener('click',go,false);document.addEventListener('keydown',function(e){if(e.key==='Enter')go(e);},false);})();</script>'''
for f in sys.argv[1:]:
    s=open(f).read()
    if 'Atlas: open each box' in s: continue
    i=s.rindex('</body>'); s=s[:i]+SNIP+s[i:]; open(f,'w').write(s); print('patched',f)
