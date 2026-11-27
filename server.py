"""Ron's private, dependency-free status dashboard."""
import concurrent.futures
from contextlib import contextmanager
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).parent
DATA = Path(os.environ.get('DASHBOARD_DATA', ROOT / 'data'))
INTERVAL = 300
TARGETS = [
    ('Skies Ready', 'https://skiesready.com', 'Website'),
    ('Homarr', 'https://homarr-upstream-rlukenbaugh.spider.usbx.me/', 'Media'),
    ('Seerr', 'https://seerr-rlukenbaugh.spider.usbx.me/', 'Media'),
    ('Sonarr', 'https://rlukenbaugh.spider.usbx.me/sonarr/', 'Media'),
    ('Radarr', 'https://rlukenbaugh.spider.usbx.me/radarr/', 'Media'),
    ('SABnzbd', 'https://rlukenbaugh.spider.usbx.me/sabnzbd/', 'Media'),
    ('Prowlarr', 'https://rlukenbaugh.spider.usbx.me/prowlarr/', 'Media'),
    ('Lidarr', 'https://rlukenbaugh.spider.usbx.me/lidarr/', 'Media'),
]
state_lock = threading.Lock()
current = {'checked_at': None, 'checks': [], 'error': None,
           'capabilities': [], 'capabilities_checked_at': None}

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

@contextmanager
def connect():
    con = sqlite3.connect(DATA / 'history.sqlite', timeout=10)
    try:
        with con:
            con.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at TEXT, name TEXT, previous TEXT, status TEXT, detail TEXT)')
            yield con
    finally:
        con.close()

def probe(target):
    name, url, group = target
    start = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'RonDashboard/0.1'})
        with urllib.request.urlopen(req, timeout=12) as response:
            code = response.status
        status, detail = 'available', f'HTTP {code}'
    except urllib.error.HTTPError as exc:
        code = exc.code
        status = 'protected' if code in (401, 403) else 'problem'
        detail = f'HTTP {code}'
        exc.close()
    except Exception as exc:
        status, detail = 'unreachable', type(exc).__name__
    return dict(name=name, url=url, group=group, status=status, detail=detail,
                latency_ms=round((time.monotonic()-start)*1000))

def sample():
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        checks = list(pool.map(probe, TARGETS))
    stamp = now()
    with state_lock:
        old = {x['name']: x['status'] for x in current['checks']}
    with connect() as con:
        if not old:
            old = dict(con.execute('SELECT name,status FROM events WHERE id IN (SELECT MAX(id) FROM events GROUP BY name)'))
        for check in checks:
            previous = old.get(check['name'])
            if previous != check['status']:
                con.execute('INSERT INTO events(at,name,previous,status,detail) VALUES(?,?,?,?,?)',
                            (stamp, check['name'], previous, check['status'], check['detail']))
        cutoff = (dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=30)).isoformat()
        con.execute('DELETE FROM events WHERE at < ?', (cutoff,))
    with state_lock:
        current.update(checked_at=stamp, checks=checks, error=None)

def monitor():
    while True:
        try:
            sample()
        except Exception:
            with state_lock:
                current['error'] = 'Monitoring could not complete. Check the server service log.'
        time.sleep(INTERVAL)

def metrics():
    result = {'hostname': socket.gethostname(), 'cores': os.cpu_count()}
    if Path('/proc/meminfo').exists():
        mem = {line.split(':')[0]: int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines()}
        result.update(memory_total=mem['MemTotal'], memory_used=mem['MemTotal']-mem['MemAvailable'])
        result['uptime_seconds'] = int(float(Path('/proc/uptime').read_text().split()[0]))
        result['load'] = os.getloadavg()[0]
    disk = shutil.disk_usage(DATA)
    result.update(disk_total=disk.total, disk_used=disk.used)
    return result

def peers():
    wanted = {'asus': 'ASUS Windows PC', 'rons-mac-mini-1': 'Mac mini'}
    try:
        run = subprocess.run(['tailscale', 'status', '--json'], capture_output=True, text=True, timeout=4, check=True)
        entries = json.loads(run.stdout).get('Peer', {}).values()
        found = {p.get('DNSName', '').split('.')[0].lower(): p for p in entries}
        return [dict(name=label, online=found.get(host, {}).get('Online'),
                     address=next(iter(found.get(host, {}).get('TailscaleIPs', [])), None))
                for host, label in wanted.items()]
    except Exception:
        return [dict(name=label, online=None) for label in wanted.values()]

def ai_service(address, kind):
    """Read model inventory only; never load a model or submit a prompt."""
    port, path, key, field = (11434, '/api/tags', 'models', 'name') if kind == 'Ollama' else (1234, '/v1/models', 'data', 'id')
    result = dict(name=kind, status='unreachable', models=[], model_count=0)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(f'http://{address}:{port}{path}', timeout=3) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('Model inventory too large')
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
            raise ValueError('Unexpected API response')
        models = [m[field][:200] for m in payload[key] if isinstance(m, dict) and isinstance(m.get(field), str)]
        if len(models) != len(payload[key]):
            raise ValueError('Unexpected model inventory')
        result.update(status='models_available' if models else 'api_available', models=models[:8], model_count=len(models))
    except urllib.error.HTTPError as exc:
        result['status'] = 'protected' if exc.code in (401, 403) else 'unexpected'
        exc.close()
    except (ValueError, TypeError):
        result['status'] = 'unexpected'
    except Exception:
        pass
    return result

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def capability_snapshot(devices):
    cards = [dict(name='Ubuntu VPS', online=True,
                  tasks=['Dashboard and website monitoring: running', 'Scheduled dashboard checks: running', 'Remote job dispatch: needs setup'], services=[])]
    work = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for device in devices:
            card = dict(name=device['name'], online=device['online'], services=[], tasks=[
                ('Windows application jobs' if device['name'] == 'ASUS Windows PC' else 'Mac application and media jobs') + ': needs setup',
                'Remote job execution: needs setup'])
            cards.append(card)
            for kind in ('Ollama', 'LM Studio'):
                if device['online'] is True and device.get('address'):
                    work.append((card, pool.submit(ai_service, device['address'], kind)))
                else:
                    card['services'].append(dict(name=kind, status='offline' if device['online'] is False else 'unknown', models=[], model_count=0))
        for card, future in work:
            card['services'].append(future.result())
    return cards

def capability_monitor():
    while True:
        try:
            cards = capability_snapshot(peers())
            with state_lock:
                current.update(capabilities=cards, capabilities_checked_at=now())
        except Exception:
            # Leave the prior timestamp intact so the UI can flag stale data.
            pass
        time.sleep(60)

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route = self.path.split('?')[0]
        if route == '/api/status':
            with state_lock:
                payload = dict(current)
            with connect() as con:
                con.row_factory = sqlite3.Row
                payload['events'] = [dict(row) for row in con.execute('SELECT at,name,previous,status,detail FROM events ORDER BY id DESC LIMIT 40')]
            payload.update(server=metrics(), devices=peers(), interval_seconds=INTERVAL, server_time=now())
            self.reply(200, json.dumps(payload).encode(), 'application/json')
        elif route in ('/', '/index.html'):
            self.reply(200, (ROOT / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif route == '/favicon.ico':
            self.reply(204, b'', 'image/x-icon')
        else:
            self.reply(404, b'Not found', 'text/plain')

    def reply(self, code, body, content_type):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

def main():
    DATA.mkdir(parents=True, exist_ok=True)
    with connect():
        pass
    threading.Thread(target=monitor, daemon=True).start()
    threading.Thread(target=capability_monitor, daemon=True).start()
    ThreadingHTTPServer((os.environ.get('DASHBOARD_BIND', '127.0.0.1'), int(os.environ.get('PORT', 8787))), Handler).serve_forever()

if __name__ == '__main__':
    main()
