import unittest
from unittest.mock import Mock, patch

import requests
from google_node_scanner.probe import _get, _accepts_socks5, _NoConnectResponse


class ProxyTransportTests(unittest.TestCase):
    def test_http_and_direct(self):
        for port, expected in ((7890, "http://127.0.0.1:7890"), (None, None)):
            session = Mock()
            with patch("google_node_scanner.probe._accepts_socks5") as socks:
                _get(session, "https://example.test", port, 2)
                socks.assert_not_called()
            proxies = session.get.call_args.kwargs["proxies"]
            self.assertEqual(proxies and proxies["https"], expected)

    def test_socks_fallback_resolves_dns_at_proxy(self):
        session = Mock()
        session.get.side_effect = [requests.ConnectionError(_NoConnectResponse()), "success"]
        with patch("google_node_scanner.probe._accepts_socks5", return_value=True):
            self.assertEqual(_get(session, "https://example.test", 1080, 3), "success")
        schemes = [c.kwargs["proxies"]["https"] for c in session.get.call_args_list]
        self.assertEqual(schemes, ["http://127.0.0.1:1080", "socks5h://127.0.0.1:1080"])

    def test_failed_proxy_does_not_use_direct(self):
        session = Mock()
        session.get.side_effect = requests.exceptions.ProxyError(_NoConnectResponse())
        with patch("google_node_scanner.probe._accepts_socks5", return_value=False):
            with self.assertRaises(requests.exceptions.ProxyError):
                _get(session, "https://example.test", 1080, 2)
        self.assertEqual(session.get.call_count, 1)

    def test_socks_handshake_only_on_loopback(self):
        with patch("google_node_scanner.probe.socket.create_connection") as connect:
            sock = connect.return_value.__enter__.return_value
            sock.recv.side_effect = [bytes([5]), bytes([0])]
            self.assertTrue(_accepts_socks5(1080, .2))
            connect.assert_called_once_with(("127.0.0.1", 1080), .2)
            sock.sendall.assert_called_once_with(bytes([5, 1, 0]))
