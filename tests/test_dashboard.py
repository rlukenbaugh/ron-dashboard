import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

spec = importlib.util.spec_from_file_location('dashboard', Path(__file__).parents[1] / 'server.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

class MonitoringTests(unittest.TestCase):
    def test_offline_devices_are_not_probed_or_marked_ready(self):
        with patch.object(app, 'ai_service') as probe:
            cards = app.capability_snapshot([dict(name='Mac mini', online=False)])
            probe.assert_not_called()
            self.assertEqual([s['status'] for s in cards[1]['services']], ['offline', 'offline'])

    def test_empty_or_invalid_inventory_cannot_claim_models(self):
        opener = type('Opener', (), {})()
        with patch.object(app.urllib.request, 'build_opener', return_value=opener):
            opener.open = lambda *args, **kwargs: io.BytesIO(b'{"models":[]}')
            self.assertEqual(app.ai_service('100.64.0.1', 'Ollama')['status'], 'api_available')
            opener.open = lambda *args, **kwargs: io.BytesIO(b'{"wrong":[]}')
            self.assertEqual(app.ai_service('100.64.0.1', 'Ollama')['status'], 'unexpected')
            opener.open = lambda *args, **kwargs: io.BytesIO(b'{"models":[{"name":"example:8b"}]}')
            result = app.ai_service('100.64.0.1', 'Ollama')
            self.assertEqual(result['status'], 'models_available')
            self.assertEqual(result['models'], ['example:8b'])

    def test_ai_endpoint_timeout_is_unreachable(self):
        opener = type('Opener', (), {'open': lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError())})()
        with patch.object(app.urllib.request, 'build_opener', return_value=opener):
            self.assertEqual(app.ai_service('100.64.0.1', 'LM Studio')['status'], 'unreachable')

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
