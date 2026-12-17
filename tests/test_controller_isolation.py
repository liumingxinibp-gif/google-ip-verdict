"""Offline unit coverage for controller isolation. No actual sockets or settings reads."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from google_node_scanner import controller as c


class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data
        self.content = b"json" if data is not None else b""

    def json(self):
        if self._data is None:
            raise ValueError("No JSON response")
        return self._data


class ControllerIsolationTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.responses = {}
        self.fs = SimpleNamespace(name="nt", listdir=Mock(return_value=[]))
        fake_requests = SimpleNamespace(Session=self.session, RequestException=OSError)
        for patcher in (patch.object(c, "os", self.fs), patch.object(c, "requests", fake_requests)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def session(self):
        testcase = self

        class FakeSession:
            trust_env = True

            def __enter__(self):
                return self

            def __exit__(self, *ignored):
                pass

            def request(self, method, url, **kwargs):
                testcase.assertFalse(self.trust_env)
                testcase.assertIs(kwargs["allow_redirects"], False)
                testcase.assertIs(kwargs["verify"], True)
                secret = kwargs["headers"].get("Authorization")
                testcase.calls.append((method, url, secret))
                response = testcase.responses[(method, url)]
                if isinstance(response, Exception):
                    raise response
                return response

        return FakeSession()

    def add_version(self, origin, status=200, data=None):
        self.responses[("GET", origin + "/version")] = FakeResponse(
            status, {"version": "test-only"} if data is None else data,
        )

    def test_declared_key_does_not_follow_fallbacks(self):
        declared, a, b = [f"http://127.0.0.1:{p}" for p in (9150, 9090, 9097)]
        self.add_version(declared, 401)
        self.add_version(a, 302)
        self.add_version(b)
        cfg = SimpleNamespace(controller="127.0.0.1:9150", secret="fixture-cfg-key")
        live = c.LiveController(cfg, user_secret="fixture-unbound-manual")
        self.assertTrue(live.available())
        self.assertEqual(live.base, b)
        self.assertEqual(self.calls, [
            ("GET", declared + "/version", "Bearer fixture-cfg-key"),
            ("GET", a + "/version", None),
            ("GET", b + "/version", None),
        ])
        self.responses[("GET", b + "/proxies")] = FakeResponse(
            data={"proxies": {"GLOBAL": {"now": "fixture"}}},
        )
        self.assertEqual(live.current_node(), "fixture")
        self.assertEqual(self.calls[-1], ("GET", b + "/proxies", None))

    def test_declared_default_port_is_not_retried_without_auth(self):
        a, b = "http://127.0.0.1:9090", "http://127.0.0.1:9097"
        self.add_version(a, 401)
        self.add_version(b, 503)
        cfg = SimpleNamespace(controller="localhost:9090", secret="fixture")
        self.assertFalse(c.LiveController(cfg).available())
        self.assertEqual(self.calls, [
            ("GET", a + "/version", "Bearer fixture"),
            ("GET", b + "/version", None),
        ])

    def test_auto_cannot_send_to_non_loopback(self):
        a, b = "http://127.0.0.1:9090", "http://127.0.0.1:9097"
        self.add_version(a, 404)
        self.add_version(b, 404)
        for endpoint in ("192.0.2.10:9090", "http://0.0.0.0:9090",
                         "https://controller.example:9443", "https://localhost:9443"):
            with self.subTest(endpoint=endpoint):
                self.calls.clear()
                cfg = SimpleNamespace(controller=endpoint, secret="fixture")
                self.assertFalse(c.LiveController(cfg).available())
                self.assertEqual(self.calls, [
                    ("GET", a + "/version", None), ("GET", b + "/version", None),
                ])

    def test_explicit_endpoint_does_not_borrow_another_key(self):
        origin = "https://controller.example:9443"
        self.add_version(origin)
        cfg = SimpleNamespace(controller="127.0.0.1:9090", secret="fixture-cfg-key")
        self.assertTrue(c.LiveController(cfg, endpoint=origin).available())
        self.assertEqual(self.calls, [("GET", origin + "/version", None)])
        self.calls.clear()
        self.assertTrue(c.LiveController(cfg, endpoint=origin, user_secret="fixture-manual").available())
        self.assertEqual(self.calls, [("GET", origin + "/version", "Bearer fixture-manual")])

    def test_exact_origin_can_inherit_config_key(self):
        origin = "http://127.0.0.1"
        self.add_version(origin)
        cfg = SimpleNamespace(controller="http://localhost:80/", secret="fixture")
        self.assertTrue(c.LiveController(cfg, endpoint="127.0.0.1").available())
        self.assertEqual(self.calls, [("GET", origin + "/version", "Bearer fixture")])

    def test_nonlocal_insecure_or_malformed_explicit_address_is_not_probed(self):
        for endpoint in ("192.0.2.10:9090", "http://controller.example",
                         "http://127.0.0.1:0", "http://127.0.0.1:65536",
                         "https://controller.example/path", "https://controller.example/?q=x"):
            with self.subTest(endpoint=endpoint):
                self.assertFalse(c.LiveController(endpoint=endpoint, user_secret="fixture").available())
                self.assertEqual(self.calls, [])

    def test_ipv6_loopback(self):
        origin = "http://[::1]:8181"
        self.add_version(origin)
        self.assertTrue(c.LiveController(endpoint="[0:0:0:0:0:0:0:1]:8181", user_secret="fixture").available())
        self.assertEqual(self.calls, [("GET", origin + "/version", "Bearer fixture")])
        self.assertEqual(c._controller_base("::1"), "http://[::1]")

    def test_http_only_2xx_are_successful(self):
        origin = "http://127.0.0.1:9150"
        self.add_version(origin)
        live = c.LiveController(endpoint=origin)
        self.assertTrue(live.available())
        self.responses[("GET", origin + "/configs")] = FakeResponse(301, {"mode": "global"})
        with self.assertRaisesRegex(RuntimeError, r"HTTP 301"):
            live._get("/configs")
        self.responses[("PUT", origin + "/proxies/GLOBAL")] = FakeResponse(307)
        with self.assertRaisesRegex(RuntimeError, r"HTTP 307"):
            live._put("/proxies/GLOBAL", {"name": "fixture"})
        self.responses[("PUT", origin + "/proxies/GLOBAL")] = FakeResponse(204)
        self.assertEqual(live._put("/proxies/GLOBAL", {"name": "fixture"}), {})

    def test_200_without_version_object_is_not_a_controller(self):
        origin = "http://127.0.0.1:9150"
        self.add_version(origin, data={"message": "version", "version": None})
        self.assertFalse(c.LiveController(endpoint=origin).available())
        self.assertEqual(self.calls, [("GET", origin + "/version", None)])

    def test_http_error_never_echoes_transport_detail(self):
        origin = "http://127.0.0.1:9150"
        live = c.LiveController(endpoint=origin)
        self.responses[("GET", origin + "/configs")] = OSError("fixture-sensitive")
        with self.assertRaisesRegex(RuntimeError, r"^控制接口请求失败（OSError）$"):
            live._http_request("GET", origin, "/configs", "fixture-sensitive", timeout=1)

    def test_ipc_strict_response_and_native_priority(self):
        path = "verge-mihomo-production-fixture"
        self.fs.listdir.return_value = [path]
        live = c.LiveController()
        with patch.object(live, "_pipe_version", return_value=True) as version:
            self.assertTrue(live.available())
            version.assert_called_once()
        self.assertEqual(live.backend, "pipe")
        self.assertEqual(self.calls, [])
        for status in ("", "HTTP/1.1 100 Continue", "HTTP/1.1 302 Found", "HTTP/1.1 403 Forbidden"):
            with patch.object(live, "_pipe_call", return_value=(status, b"{}")):
                with self.assertRaises(RuntimeError):
                    live._ipc_request("PUT", "/fixture")
        with patch.object(live, "_pipe_call", return_value=("HTTP/1.1 204 No Content", b"")):
            self.assertEqual(live._ipc_request("PUT", "/fixture"), {})
        self.assertTrue(c.LiveController._ipc_version_ok(b'HTTP/1.1 200 OK\r\n\r\n{"version":"fixture"}'))
        self.assertFalse(c.LiveController._ipc_version_ok(b'HTTP/1.1 302 Found\r\n\r\n{"version":"fixture"}'))

    def test_explicit_unix_socket_is_not_replaced_by_http(self):
        self.fs.name = "posix"
        live = c.LiveController(endpoint="unix:///tmp/controller-fixture.sock", user_secret="fixture")
        with patch.object(live, "_unix_version", return_value=False) as version:
            self.assertFalse(live.available())
            version.assert_called_once_with("/tmp/controller-fixture.sock")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
