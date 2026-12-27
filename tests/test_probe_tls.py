"""Offline TLS diagnostics and transport selection. No subscription or public DNS."""
from http.client import RemoteDisconnected
import ssl
import unittest
from unittest.mock import Mock, patch

import requests
import urllib3

from google_node_scanner import engine, probe, proxy_port, ui


class ProbeTests(unittest.TestCase):
    def test_adapter_applies_verified_context_to_all_pools(self):
        request = requests.Request("GET", probe.GOOGLE_URL).prepare()
        with probe._session() as session:
            self.assertFalse(session.trust_env)
            adapter = session.get_adapter(request.url)
            for proxies in [None, probe._proxies(1234), probe._proxies(1234, "socks5h")]:
                pool = adapter.get_connection_with_tls_context(request, True, proxies=proxies)
                context = pool.conn_kw["ssl_context"]
                self.assertIs(context, adapter.context)
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertTrue(context.check_hostname)
                self.assertGreater(context.cert_store_stats()["x509_ca"], 0)

    def test_no_protocol_retry_and_no_raw_details(self):
        cases = [
            (requests.exceptions.SSLError(ssl.SSLEOFError("private")), "SSLEOFError"),
            (requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING"), "SSLEOFError"),
            (requests.exceptions.SSLError("private"), "SSLError"),
            (requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED"), "SSLCertVerificationError"),
            (requests.exceptions.ProxyError(urllib3.exceptions.SSLError(
                ssl.SSLCertVerificationError("private"))), "SSLCertVerificationError"),
            (requests.exceptions.ProxyError(PermissionError("private")), "PermissionError"),
            (requests.exceptions.ProxyError("private"), "ProxyError"),
            (requests.exceptions.ProxyError(OSError("Tunnel connection failed: 407 private")), "ProxyError"),
            (requests.ConnectionError(RemoteDisconnected("private")), "ConnectionError"),
            (requests.ConnectTimeout("private"), "Timeout"),
            (requests.ReadTimeout("private"), "Timeout"),
        ]
        for error, kind in cases:
            with self.subTest(kind=kind), patch.object(requests.Session, "get", side_effect=error) as get, \
                    patch.object(probe, "_accepts_socks5") as socks:
                row = probe.probe_google(1234)
                self.assertEqual(row["err"], kind)
                self.assertEqual(row["status"], "dead")
                self.assertNotIn("private", str(row))
                self.assertEqual(ui.result_detail(row), probe.ERROR_LABELS[kind])
                self.assertEqual("证书" in ui.result_detail(row), kind == "SSLCertVerificationError")
                get.assert_called_once()
                self.assertEqual(get.call_args.kwargs["proxies"], probe._proxies(1234))
                socks.assert_not_called()

    def test_no_direct_request_on_invalid_port(self):
        with patch.object(requests.Session, "get") as get:
            for port in (0, "", -1, 65536):
                self.assertEqual(probe.probe_google(port)["err"], "InvalidPort")
            get.assert_not_called()

    def test_keep_tls_failure_if_no_port_works(self):
        failure = {"status": "dead", "err": "SSLEOFError"}
        with patch.object(proxy_port, "candidate_ports", return_value=[(1234, "A"), (1235, "B")]), \
                patch.object(proxy_port, "port_open", return_value=True):
            self.assertEqual(proxy_port.find_working_port(probe=Mock(side_effect=[failure, None])),
                             (None, "A", failure))
            ok = {"status": "clean"}
            self.assertEqual(proxy_port.find_working_port(probe=Mock(side_effect=[failure, ok])),
                             (1235, "B", ok))

    def test_isolated_worker_uses_sidecar_and_retains_tls_error(self):
        results = []
        with patch.object(engine, "Sidecar") as factory, \
                patch.object(requests.Session, "get", side_effect=requests.exceptions.SSLError(
                    ssl.SSLEOFError())) as get, patch.object(probe, "_accepts_socks5") as socks:
            factory.return_value.mixed_port = 4321
            errors = engine.ScanEngine(None, "fake", ["synthetic"]).run(results.append)
            self.assertFalse(errors)
            self.assertEqual(results[0]["err"], "SSLEOFError")
            self.assertEqual(get.call_args.kwargs["proxies"], probe._proxies(4321))
            get.assert_called_once()
            socks.assert_not_called()
            factory.return_value.stop.assert_called_once()
