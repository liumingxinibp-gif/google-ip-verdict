"""Local CONNECT and SOCKS5 end points that terminate TLS without forwarding traffic."""
from contextlib import contextmanager
import socketserver
import ssl
import threading
import unittest
from unittest.mock import patch

from google_node_scanner import probe

try:
    import trustme
except ImportError:
    trustme = None


def _headers(stream):
    while True:
        line = stream.readline(8192)
        if not line or line == b"\r\n":
            return


class Handler(socketserver.StreamRequestHandler):
    timeout = 4

    def handle(self):
        events = self.server.events
        mode = self.server.mode
        try:
            first = self.rfile.read(1)
            if first == b"C":
                line = first + self.rfile.readline(8192)
                if not line.startswith(b"CONNECT probe.test:443 "):
                    return
                events.append("CONNECT")
                _headers(self.rfile)
                if mode == "socks":
                    return
                if mode == "refused":
                    self.wfile.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n")
                    return
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            elif first == b"\x05" and mode == "socks":
                events.append("SOCKS")
                self.rfile.read(self.rfile.read(1)[0])
                self.wfile.write(b"\x05\x00")
                if self.rfile.read(4) != b"\x05\x01\x00\x03":
                    return  # Greeting-only check.
                if self.rfile.read(self.rfile.read(1)[0]) != b"probe.test":
                    return
                self.rfile.read(2)
                events.append("REMOTE_DNS")
                self.wfile.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x01\xbb")
            else:
                return
            if mode == "eof":
                # Consume the ClientHello before closing, to avoid a TCP reset.
                header = self.rfile.read(5)
                self.rfile.read(int.from_bytes(header[3:], "big"))
                return
            with self.server.context.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    if not stream.readline(8192).startswith(b"GET / "):
                        return
                    _headers(stream)
                events.append("GET")
                tls.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
        except (OSError, IndexError):
            # Expected when a client rejects the test certificate or ends a greeting.
            return


@contextmanager
def local_proxy(mode):
    ca = trustme.CA()
    name = "wrong.test" if mode == "wrong-host" else "probe.test"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca.issue_cert(name).configure_cert(context)
    trusted = trustme.CA() if mode == "untrusted" else ca
    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server, \
            trusted.cert_pem.tempfile() as pem, patch.object(probe.certifi, "where", return_value=pem), \
            patch.object(probe, "GOOGLE_URL", "https://probe.test/"):
        server.mode, server.context, server.events = mode, context, []
        worker = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        worker.start()
        try:
            yield server.server_address[1], server.events
        finally:
            server.shutdown()
            worker.join()


@unittest.skipUnless(trustme, "install trustme to run loopback TLS tests")
class LoopbackTLS(unittest.TestCase):
    def test_verified_connect(self):
        with local_proxy("http") as (port, events):
            self.assertEqual(probe.probe_google(port)["code"], 200)
            self.assertEqual(events, ["CONNECT", "GET"])

    def test_verified_socks_with_proxy_dns(self):
        with local_proxy("socks") as (port, events):
            row = probe.probe_google(port)
            self.assertEqual(row["code"], 200, (row, events))
            self.assertEqual(events, ["CONNECT", "SOCKS", "SOCKS", "REMOTE_DNS", "GET"])

    def test_rejected_handshakes(self):
        for mode, kind in [("wrong-host", "SSLCertVerificationError"),
                           ("untrusted", "SSLCertVerificationError"),
                           ("eof", "SSLEOFError"), ("refused", "ProxyError")]:
            with self.subTest(mode=mode), local_proxy(mode) as (port, events), \
                    patch.object(probe, "_accepts_socks5") as socks:
                self.assertEqual(probe.probe_google(port)["err"], kind)
                self.assertEqual(events, ["CONNECT"])
                socks.assert_not_called()
