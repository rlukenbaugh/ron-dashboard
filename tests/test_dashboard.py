import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

spec = importlib.util.spec_from_file_location('dashboard', Path(__file__).parents[1] / 'server.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

class MonitoringTests(unittest.TestCase):
    def test_device_uses_unique_tailscale_name(self):
        result = type('Result', (), {'stdout': '{"Peer":{"a":{"HostName":"rons-mac-mini","DNSName":"rons-mac-mini-1.example.ts.net.","Online":true},"b":{"HostName":"rons-mac-mini","DNSName":"rons-mac-mini.example.ts.net.","Online":false}}}'})()
        with patch.object(app.subprocess, 'run', return_value=result):
            self.assertTrue(app.peers()[1]['online'])

    def test_auth_is_protected_not_outage(self):
        with patch.object(app.urllib.request, 'urlopen', side_effect=urllib.error.HTTPError('https://example.com', 401, 'Auth', {}, None)):
            self.assertEqual(app.probe(('Example', 'https://example.com', 'Test'))['status'], 'protected')

    def test_changes_persist_and_restart_does_not_duplicate_baseline(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'DATA', Path(folder)), patch.object(app, 'TARGETS', [('Example','https://example.com','Test')]):
            app.current = {'checks': [], 'checked_at': None, 'error': None}
            record = dict(name='Example', url='https://example.com', status='available', detail='HTTP 200', latency_ms=1)
            with patch.object(app, 'probe', return_value=record):
                app.sample()
                app.sample()
                app.current['checks'] = []
                app.sample()
            with app.connect() as con:
                self.assertEqual(con.execute('SELECT COUNT(*) FROM events').fetchone()[0], 1)
            with patch.object(app, 'probe', return_value={**record,'status':'unreachable'}):
                app.sample()
            with app.connect() as con:
                self.assertEqual(con.execute('SELECT previous,status FROM events ORDER BY id DESC LIMIT 1').fetchone(), ('available','unreachable'))

if __name__ == '__main__':
    unittest.main()
