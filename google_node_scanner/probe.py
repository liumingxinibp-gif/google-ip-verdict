"""Google 送中探测：与浏览器插件一致的口径。"""
from http.client import BadStatusLine
import socket
import ssl
import time

import certifi
import requests
import urllib3

GOOGLE_URL = "https://www.google.com/?hl=en"
API_URL = "https://daily-cloudcode-pa.googleapis.com/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

RES_LABEL = {"clean": "可用", "cn": "送中", "captcha": "限流", "dead": "不通", "other": "其他"}
RES_ORDER = ["clean", "cn", "captcha", "dead", "other"]
DIRECT_NODE = "直连（不走代理）"


def classify(url, code):
    """根据最终 URL 与状态码判定节点在 Google 眼中的状态。"""
    if code == 429 or "/sorry/" in (url or ""):
        return "captcha"
    host = ""
    if "://" in (url or ""):
        try:
            host = url.split("://", 1)[1].split("/", 1)[0].split(":")[0].lower()
        except Exception:
            host = ""
    if host.endswith("google.com.hk"):
        return "cn"
    if code == 200 and host == "www.google.com":
        return "clean"
    return "other"


ERROR_LABELS = {
    "SSLCertVerificationError": "TLS 证书或主机名验证失败",
    "SSLEOFError": "TLS 连接意外中断 (EOF)",
    "SSLError": "TLS 连接失败",
    "Timeout": "连接超时",
    "ProxyError": "代理连接失败",
    "ConnectionError": "网络连接失败",
    "PermissionError": "系统拒绝访问",
    "InvalidPort": "代理端口无效",
}


def _ca_context():
    context = ssl.create_default_context(cafile=certifi.where())
    context.hostname_checks_common_name = False
    return context


class _NoConnectResponse(OSError):
    """The local listener did not speak HTTP during CONNECT."""


class _ProxyConnection(urllib3.connection.HTTPSConnection):
    def _tunnel(self):
        try:
            return super()._tunnel()
        except (BadStatusLine, ConnectionResetError) as exc:
            # urllib3 may report a later disconnect with the same exception.
            # Only mark the CONNECT phase, before any TLS or origin traffic.
            raise _NoConnectResponse from exc


class _ProxyPool(urllib3.HTTPSConnectionPool):
    ConnectionCls = _ProxyConnection


class _ProbeAdapter(requests.adapters.HTTPAdapter):
    """Set the destination context on the pool key for direct, CONNECT and SOCKS."""

    def __init__(self):
        self.context = _ca_context()
        super().__init__()

    def proxy_manager_for(self, proxy, **kwargs):
        manager = super().proxy_manager_for(proxy, **kwargs)
        if proxy.startswith("http://"):
            # Copy the mapping: the default is shared across urllib3 managers.
            manager.pool_classes_by_scheme = dict(manager.pool_classes_by_scheme, https=_ProxyPool)
        return manager

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        if verify is not True:
            raise ValueError("TLS verification required")
        host, options = super().build_connection_pool_key_attributes(request, verify, cert)
        options["ssl_context"] = self.context
        return host, options


def _session():
    adapter = _ProbeAdapter()
    session = requests.Session()
    session.trust_env = False
    session.mount("https://", adapter)
    return session


def _causes(error):
    """Requests and urllib3 may wrap the underlying error several times."""
    stack = [error]
    seen = set()
    while stack:
        item = stack.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        yield item
        stack.extend(item.args)
        stack.extend((item.__cause__ or item.__context__, getattr(item, "reason", None),
                      getattr(item, "original_error", None)))


def _error_kind(error):
    causes = tuple(_causes(error))
    tls = [e for e in causes if isinstance(e, (ssl.SSLError, requests.exceptions.SSLError,
                                               urllib3.exceptions.SSLError))]
    if any(isinstance(e, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e)
           for e in tls):
        return "SSLCertVerificationError"
    if any(isinstance(e, ssl.SSLEOFError) or "UNEXPECTED_EOF_WHILE_READING" in str(e)
           for e in tls):
        return "SSLEOFError"
    if tls:
        return "SSLError"
    if any(isinstance(e, (TimeoutError, requests.Timeout, urllib3.exceptions.ReadTimeoutError))
           for e in causes):
        return "Timeout"
    if any(isinstance(e, PermissionError) for e in causes):
        return "PermissionError"
    if (isinstance(error, requests.exceptions.ProxyError)
            or any(isinstance(e, _NoConnectResponse) or str(e).startswith("Tunnel connection failed:")
                   for e in causes)):
        return "ProxyError"
    if isinstance(error, (requests.ConnectionError, OSError)):
        return "ConnectionError"
    return type(error).__name__


def _failed_connect_handshake(error):
    # A closed or malformed CONNECT response is consistent with SOCKS-only ports.
    # HTTP refusals (407, 502...), TLS failures and timeouts are not.
    return (_error_kind(error) == "ProxyError"
            and any(isinstance(e, _NoConnectResponse)
                    for e in _causes(error)))


class InvalidPort(ValueError):
    pass


def _proxies(port, scheme="http"):
    if port is None:
        return None
    if not str(port).isascii() or not str(port).isdigit() or not 1 <= int(port) <= 65535:
        raise InvalidPort
    p = "%s://127.0.0.1:%d" % (scheme, int(port))
    return {"http": p, "https": p}


def _accepts_socks5(port, timeout):
    """Recognize a local SOCKS5 listener without asking it to connect anywhere."""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout) as conn:
            conn.sendall(b"\x05\x01\x00")
            answer = b""
            while len(answer) < 2:
                chunk = conn.recv(2 - len(answer))
                if not chunk:
                    break
                answer += chunk
            return answer == b"\x05\x00"
    except OSError:
        return False


def _get(s, url, port, timeout, **kwargs):
    proxies = _proxies(port)
    started = time.monotonic()
    try:
        return s.get(url, proxies=proxies, timeout=timeout, **kwargs)
    except requests.ConnectionError as exc:
        if not proxies or not _failed_connect_handshake(exc):
            raise
        remaining = timeout - (time.monotonic() - started)
        # Never substitute a direct request for a configured proxy.
        if remaining < 0.1 or not _accepts_socks5(port, min(0.5, remaining)):
            raise
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise
        return s.get(url, proxies=_proxies(port, "socks5h"), timeout=remaining, **kwargs)


def probe_google(port, timeout=12.0):
    """Use a fresh session per node. Only None requests the direct comparison."""
    t0 = None
    try:
        with _session() as s:
            t0 = time.monotonic()
            r = _get(s, GOOGLE_URL, port, timeout, allow_redirects=True,
                     headers={"Connection": "close", "User-Agent": UA,
                              "Accept-Language": "en-US,en;q=0.9"})
            return {"status": classify(r.url, r.status_code), "code": r.status_code,
                    "ms": int((time.monotonic() - t0) * 1000), "url": r.url}
    except Exception as exc:
        kind = _error_kind(exc)
        elapsed = int((time.monotonic() - t0) * 1000) if t0 is not None else 0
        return {"status": "dead", "code": 0, "ms": elapsed,
                "url": "", "err": kind, "err_msg": ERROR_LABELS.get(kind, "连接失败")}


def probe_api(port, timeout=5.0):
    """可选的 Gemini HTTP 连通性检测。"""
    try:
        with _session() as s:
            r = _get(s, API_URL, port, timeout, headers={"Connection": "close", "User-Agent": UA})
            return str(r.status_code)
    except Exception:
        return "000"


def probe_login(port, timeout=4.0):
    """检测登录端点是否响应。"""
    try:
        with _session() as s:
            r = _get(s, "https://oauth2.googleapis.com/token", port, timeout,
                     headers={"Connection": "close", "User-Agent": UA})
            return "ok" if r.status_code < 500 else "dead"
    except Exception:
        return "dead"
