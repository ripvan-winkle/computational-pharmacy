import unittest
from fastapi.testclient import TestClient
from demo_api import app


class IsolatedDemoTests(unittest.TestCase):
    def test_fixed_only_and_no_main_endpoints(self):
        with TestClient(app) as client:
            self.assertEqual(client.get('/demo/').status_code, 200)
            self.assertEqual(client.get('/demo/api/status').json()['status'], 'not_configured')
            self.assertEqual(client.post('/demo/api/start', json={}).status_code, 503)
            self.assertEqual(client.post('/demo/api/start', json={'question':'private'}).status_code, 400)
            self.assertEqual(client.get('/demo/api/replay').status_code, 404)
            for method, path in [('get','/readings'), ('get','/runs'), ('get','/document/anything'),
                                 ('post','/executions'), ('post','/search'), ('get','/openapi.json'),
                                 ('get','/demo/api/../readings')]:
                self.assertEqual(getattr(client, method)(path).status_code, 404)
