# HPI preview boot: wait for code upload (token-protected), then build venv and run the Atlas.
import os, sys, hashlib, hmac, tarfile, subprocess, shutil, http.server, threading
SHA = os.environ['ATLAS_CODE_SHA256'].strip().lower()
TOKEN = os.environ['ATLAS_UPLOAD_TOKEN'].strip()
PORT = int(os.environ.get('PORT', '8765'))
CODE_DIR = '/data/hpi-code'; os.makedirs(CODE_DIR, exist_ok=True)
CODE = os.path.join(CODE_DIR, SHA + '.tar.gz')
RT = '/data/_runtime/hpi-' + SHA[:12]
def ok(p):
    if not os.path.exists(p): return False
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''): h.update(b)
    return h.hexdigest() == SHA
if not ok(CODE):
    done = threading.Event()
    class H(http.server.BaseHTTPRequestHandler):
        def _send(self, c, b):
            self.send_response(c); self.send_header('Content-Type', 'text/plain'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
        def do_GET(self):
            self._send(200 if self.path.startswith('/api/v2/health') else 503, b'waiting for code upload\n')
        def do_PUT(self):
            if self.path != '/__hpi_upload' or not hmac.compare_digest(self.headers.get('X-Upload-Token', ''), TOKEN):
                return self._send(403, b'no\n')
            n = int(self.headers.get('Content-Length', '0'))
            if n <= 0 or n > 200 * 1024 * 1024: return self._send(400, b'size\n')
            tmp = CODE + '.part'
            with open(tmp, 'wb') as f:
                left = n
                while left:
                    b = self.rfile.read(min(left, 1 << 20))
                    if not b: break
                    f.write(b); left -= len(b)
            if ok(tmp):
                os.replace(tmp, CODE); self._send(200, b'stored\n'); done.set()
            else:
                os.remove(tmp); self._send(400, b'sha256 mismatch\n')
    srv = http.server.ThreadingHTTPServer(('0.0.0.0', PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print('[hpi-boot] waiting for upload on', PORT, flush=True)
    done.wait(); srv.shutdown(); srv.server_close()
print('[hpi-boot] code ok', SHA, flush=True)
subprocess.run('apt-get update -qq && apt-get install -y -qq --no-install-recommends libgl1 libegl1 libgles2 libglib2.0-0 >/dev/null', shell=True)
src = os.path.join(RT, 'src'); vpy = os.path.join(RT, 'venv/bin/python')
marker = os.path.join(RT, '.ready')
if not os.path.exists(marker):
    shutil.rmtree(RT, ignore_errors=True); os.makedirs(src)
    with tarfile.open(CODE) as t: t.extractall(src, filter='data')
    subprocess.check_call([sys.executable, '-m', 'venv', os.path.join(RT, 'venv')])
    app = os.path.join(src, 'hpi/neurobuddy-coach')
    subprocess.check_call([vpy, '-m', 'pip', 'install', '-q', '--no-cache-dir', '--require-hashes', '-r', os.path.join(app, 'requirements.lock')])
    subprocess.call([vpy, '-m', 'pip', 'install', '-q', '--no-cache-dir', 'sqlcipher3-binary>=0.6,<1'])
    open(marker, 'w').write('ok')
for d in os.listdir('/data/_runtime'):
    p = os.path.join('/data/_runtime', d)
    if p != RT and d.startswith('hpi-'): shutil.rmtree(p, ignore_errors=True)
app = os.path.join(src, 'hpi/neurobuddy-coach')
os.chdir(app)
print('[hpi-boot] starting uvicorn', flush=True)
os.execv(vpy, [vpy, '-m', 'uvicorn', 'backend.app:app', '--host', '0.0.0.0', '--port', str(PORT)])
