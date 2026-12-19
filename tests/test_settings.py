"""Private preferences and explicit cloud connectivity checks."""
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from voxbridge import studio
from voxbridge.model_studio import preferences


class SettingsTest(unittest.TestCase):
    def test_density_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            for density in ("comfortable", "compact"):
                data = {"density": density, "theme": "system"}
                preferences(Path(folder), {}, data)
                self.assertEqual(preferences(Path(folder), {}), data)
            with self.assertRaises(ValueError):
                preferences(Path(folder), {}, {"density": "invalid"})

    def test_no_probe_without_consent_or_with_isolation(self):
        with patch.object(studio, "cloud_state") as state:
            for data in ({}, {"cloud": True}, {"cloud": True, "strict": True},
                         {"cloud": False, "strict": False}):
                with self.assertRaises(ValueError):
                    studio.test_cloud_connection(data)
            state.assert_not_called()

    def test_catalog_only_and_no_redirects(self):
        calls = []

        class Catalog(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append((self.path, self.headers.get("Authorization")))
                self.send_response(self.server.code)
                if self.server.code == 302:
                    self.send_header("Location", "/other")
                self.end_headers()
                self.wfile.write(b'{"data":[]}')

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Catalog) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            cfg = {"provider": "openai-compatible", "base_url": f"http://127.0.0.1:{server.server_port}/v1"}
            data = {"cloud": True, "strict": False}
            try:
                with patch.object(studio, "cloud_state", return_value=cfg), \
                     patch.object(studio, "cloud_api_key", return_value=("example", "env")):
                    server.code = 200
                    studio.test_cloud_connection(data)
                    for code in (302, 401):
                        server.code = code
                        with self.assertRaises(ValueError):
                            studio.test_cloud_connection(data)
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(calls, [("/v1/models", "Bearer example")] * 3)
