"""控制 Clash / mihomo 内核：查当前节点、切换节点。

Windows 优先走 Clash Verge 的命名管道（\\\\.\\pipe\\verge-mihomo-*）；
macOS / Linux 优先走 Clash Verge 的 Unix domain socket（$TMPDIR/verge-mihomo.sock、
/tmp/verge/verge-mihomo.sock、服务模式的 /var/run/clash-verge-service/users/<uid>/verge-mihomo.sock）；
最后回退本机 HTTP(S) 控制接口（配置中的 external-controller 或默认回环端口）。
HTTP 只接受本机回环；远程控制接口必须在设置中明确填写 HTTPS 地址。
默认端口发现不携带控制密钥；密钥仅发送给与其绑定的控制端点。
"""
import ipaddress
import json
import os
import re
import socket
import sys
import tempfile
import threading
from urllib.parse import quote, urlsplit

import requests


def _decode_chunked(b):
    out = bytearray()
    i = 0
    while True:
        j = b.find(b"\r\n", i)
        if j < 0:
            break
        line = b[i:j]
        i = j + 2
        try:
            size = int(line.split(b";")[0].strip(), 16)
        except Exception:
            break
        if size == 0:
            break
        out += b[i:i + size]
        i += size + 2
    return bytes(out)


def _request_bytes(method, path, body=None):
    head = "%s %s HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n" % (method, path)
    data = b""
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        head += "Content-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(data)
    else:
        head += "\r\n"
    return head.encode("utf-8") + data


def _unix_raw(sock_path, method, path, body=None, timeout=6):
    """通过 Unix domain socket 发送一条 HTTP/1.1 请求并读回完整响应。"""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        s.sendall(_request_bytes(method, path, body))
        try:
            s.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        chunks = []
        while True:
            c = s.recv(65536)
            if not c:
                break
            chunks.append(c)
        return b"".join(chunks)
    finally:
        try:
            s.close()
        except OSError:
            pass


def _sock_in_dir(base):
    out = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for n in names:
        if n.startswith("verge-mihomo") and n.endswith(".sock"):
            out.append(os.path.join(base, n))
    return out


def macos_socket_candidates():
    """Clash Verge Rev 在 macOS 上的 mihomo API socket 候选路径。"""
    cands = []

    def add(p):
        if p and p not in cands:
            cands.append(p)

    bases = []
    for v in (os.environ.get("TMPDIR"), tempfile.gettempdir(), "/tmp/verge", "/tmp"):
        if v and v not in bases:
            bases.append(v)
    for base in bases:
        for n in ("verge-mihomo.sock", "verge-mihomo-dev.sock"):
            add(os.path.join(base, n))
        for p in _sock_in_dir(base):
            add(p)
    home = os.path.expanduser("~")
    for base in (
        "/var/run",
        os.path.join(home, "Library", "Application Support", "io.github.clash-verge-rev.clash-verge-rev"),
        os.path.join(home, "Library", "Application Support", "io.github.clash-verge-rev.clash-verge-rev.dev"),
    ):
        for p in _sock_in_dir(base):
            add(p)
    # 服务模式（TUN / 系统服务）
    try:
        uid = os.getuid()
    except Exception:
        uid = None
    if uid is not None:
        add("/var/run/clash-verge-service/users/%d/verge-mihomo.sock" % uid)
        add("/run/clash-verge-service/users/%d/verge-mihomo.sock" % uid)
    return [p for p in cands if os.path.exists(p)]


def linux_socket_candidates():
    """Linux 下 Clash Verge Rev 的 mihomo API socket 候选路径（附加支持）。"""
    cands = []

    def add(p):
        if p and p not in cands:
            cands.append(p)

    home = os.path.expanduser("~")
    xdg_data = os.environ.get("XDG_DATA_HOME", os.path.join(home, ".local", "share"))
    for base in (
        os.path.join(xdg_data, "io.github.clash-verge-rev.clash-verge-rev"),
        "/tmp",
        "/tmp/verge",
        "/run",
        "/var/run",
    ):
        for n in ("verge-mihomo.sock", "verge-mihomo-dev.sock"):
            add(os.path.join(base, n))
        for p in _sock_in_dir(base):
            add(p)
    try:
        uid = os.getuid()
    except Exception:
        uid = None
    if uid is not None:
        add("/run/clash-verge-service/users/%d/verge-mihomo.sock" % uid)
    return [p for p in cands if os.path.exists(p)]


def _socket_endpoint(endpoint):
    """用户在设置里手填的控制接口如果是 unix socket 路径，返回其路径。"""
    ep = (endpoint or "").strip()
    if not ep:
        return ""
    if ep.startswith("unix://"):
        return ep[len("unix://"):]
    if os.name != "nt" and ep.startswith("/"):
        return ep
    return ""


def _controller_base(endpoint, *, explicit=False):
    """验证控制接口的 origin；不从隐式配置向非回环地址发请求。"""
    ep = (endpoint or "").strip()
    if not ep or re.search(r"[\s\x00-\x1f\x7f\\%?#]", ep):
        return ""
    if "://" not in ep:
        try:
            if ipaddress.ip_address(ep).version == 6:
                ep = "[%s]" % ep
        except ValueError:
            pass
        ep = "http://" + ep

    try:
        url = urlsplit(ep)
        host = url.hostname
        port = url.port
    except ValueError:
        return ""
    if not host or url.scheme not in ("http", "https") or url.path not in ("", "/"):
        return ""
    if url.username is not None or url.password is not None or port == 0:
        return ""
    authority = (r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?" if url.netloc.startswith("[")
                 else r"[^:\[\]@]+(?::[0-9]+)?")
    if not re.fullmatch(authority, url.netloc):
        return ""

    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        # localhost 明文请求固定走 IPv4 回环，不让 hosts / DNS 改变密钥的去向。
        # 仅监听 IPv6 的本机控制器请填 [::1]:端口。
        loopback = host.lower() == "localhost"
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return ""
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            return ""
        if loopback and url.scheme == "http":
            host = "127.0.0.1"
        elif loopback and not explicit:
            # HTTPS keeps the supplied hostname for certificate verification.
            # Implicit discovery may only dial a literal loopback address.
            return ""
    else:
        mapped = getattr(addr, "ipv4_mapped", None)
        loopback = addr.is_loopback or bool(mapped and mapped.is_loopback)
        host = "[%s]" % addr.compressed if addr.version == 6 else addr.compressed

    if not loopback and not (explicit and url.scheme == "https"):
        return ""
    if port == {"http": 80, "https": 443}[url.scheme]:
        port = None
    return "%s://%s%s" % (url.scheme, host, (":%d" % port) if port is not None else "")


def _is_success(code):
    return 200 <= code < 300


def _ipc_status_code(line):
    result = re.fullmatch(r"HTTP/\d(?:\.\d)? ([0-9]{3})(?: [^\r\n]*)?", line)
    return int(result[1]) if result else 0


def _require_success(code):
    if not _is_success(code):
        raise RuntimeError("HTTP %s" % code if code else "无效的控制接口响应")


class LiveController:
    def __init__(self, cfg=None, endpoint="", user_secret=""):
        self.cfg = cfg
        self.endpoint = (endpoint or "").strip()
        self.user_secret = (user_secret or "").strip()
        self.backend = None      # "pipe" | "unix" | "http"
        self.pipe_path = None
        self.base = ""
        self.secret = ""
        self._lock = threading.Lock()

    # ---------- backend discovery ----------
    @property
    def backend_name(self):
        if self.backend == "pipe":
            return "Clash Verge 管道"
        if self.backend == "unix":
            return "Clash Verge 本地套接字"
        if self.backend == "http":
            scheme, _, address = self.base.partition("://")
            return "%s %s" % (scheme.upper(), address)
        return ""

    def _pipe_call(self, method, path, body=None, timeout=6):
        pipe = self.pipe_path
        result = {}

        def run():
            try:
                f = open(pipe, "r+b", buffering=0)
                f.write(_request_bytes(method, path, body))
                chunks = []
                while True:
                    c = f.read(65536)
                    if not c:
                        break
                    chunks.append(c)
                f.close()
                result["raw"] = b"".join(chunks)
            except Exception as e:
                result["err"] = e

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            raise TimeoutError("控制管道超时")
        if "err" in result:
            raise result["err"]
        return self._parse_response(result["raw"])

    @staticmethod
    def _parse_response(raw):
        head_b, delimiter, rest = raw.partition(b"\r\n\r\n")
        if not delimiter:
            return "", b""
        text = head_b.decode("latin-1", "replace")
        status = text.split("\r\n")[0]
        body_b = _decode_chunked(rest) if "chunked" in text.lower() else rest
        return status, body_b

    def _ipc_request(self, method, path, body=None):
        if self.backend == "unix":
            st, b = self._parse_response(_unix_raw(self.pipe_path, method, path, body))
        else:
            st, b = self._pipe_call(method, path, body)
        _require_success(_ipc_status_code(st))
        if not b:
            return {}
        try:
            return json.loads(b.decode("utf-8", "replace"))
        except Exception:
            return {}

    def _http_headers(self, secret):
        h = {"Content-Type": "application/json"}
        if secret:
            if re.search(r"[\x00-\x1f\x7f]", secret):
                raise ValueError("控制密钥格式无效")
            h["Authorization"] = "Bearer " + secret
        return h

    def _http_request(self, method, base, path, secret, timeout, body=None):
        """单端点请求，不使用环境代理 / netrc，不跟随重定向。"""
        headers = self._http_headers(secret)
        kwargs = {"json": body} if body is not None else {}
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.request(
                    method, base + path, headers=headers, timeout=timeout,
                    allow_redirects=False, verify=True, **kwargs,
                )
        except (requests.RequestException, UnicodeError, ValueError) as e:
            # UI 可能展示此错误；消息不能包含请求头、密钥或完整 URL。
            raise RuntimeError("控制接口请求失败（%s）" % type(e).__name__) from None
        _require_success(response.status_code)
        return response

    def _http_candidates(self):
        cfg_base = _controller_base(getattr(self.cfg, "controller", ""))
        cfg_secret = getattr(self.cfg, "secret", "") or ""
        if self.endpoint:
            if _socket_endpoint(self.endpoint):
                return []
            base = _controller_base(self.endpoint, explicit=True)
            if not base:
                return []
            # 手填密钥只配手填地址；配置密钥仅在同一 origin 时继承。
            return [(base, self.user_secret or (cfg_secret if base == cfg_base else ""))]
        cands = [(cfg_base, cfg_secret)] if cfg_base else []
        for base in ("http://127.0.0.1:9090", "http://127.0.0.1:9097"):
            if base != cfg_base:
                cands.append((base, ""))
        return cands

    @staticmethod
    def _ipc_version_ok(raw):
        status, body = LiveController._parse_response(raw)
        return _is_success(_ipc_status_code(status)) and b'"version"' in body

    @staticmethod
    def _pipe_version(pipe_path):
        try:
            res = {}

            def run():
                try:
                    f = open(pipe_path, "r+b", buffering=0)
                    f.write(b"GET /version HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                    res["raw"] = f.read(65536)
                    f.close()
                except Exception as e:
                    res["err"] = e

            t = threading.Thread(target=run, daemon=True)
            t.start()
            t.join(3)
            return LiveController._ipc_version_ok(res.get("raw", b""))
        except Exception:
            return False

    @staticmethod
    def _unix_version(sock_path):
        if not sock_path or not os.path.exists(sock_path):
            return False
        try:
            raw = _unix_raw(sock_path, "GET", "/version", timeout=3)
            return LiveController._ipc_version_ok(raw)
        except Exception:
            return False

    def _init_backend(self):
        with self._lock:
            if self.backend:
                return True
            if os.name != "nt":
                sock_ep = _socket_endpoint(self.endpoint)
                if sock_ep:
                    cands = [sock_ep]
                elif not self.endpoint:
                    cands = macos_socket_candidates() if sys.platform == "darwin" else linux_socket_candidates()
                else:
                    cands = []
                for p in cands:
                    if self._unix_version(p):
                        self.pipe_path = p
                        self.backend = "unix"
                        return True
            if os.name == "nt" and not self.endpoint:
                try:
                    names = os.listdir(r"\\.\pipe")
                except Exception:
                    names = []
                cands = [n for n in names if n.startswith("verge-mihomo-")]
                cands.sort(key=lambda n: (0 if "production" in n else 1, n))
                for name in cands:
                    p = "\\\\.\\pipe\\" + name
                    if self._pipe_version(p):
                        self.pipe_path = p
                        self.backend = "pipe"
                        return True
            for base, secret in self._http_candidates():
                try:
                    data = self._http_request("GET", base, "/version", secret, timeout=2).json()
                    version = data.get("version") if isinstance(data, dict) else None
                    if isinstance(version, str) and version.strip():
                        self.base = base
                        self.secret = secret
                        self.backend = "http"
                        return True
                except Exception:
                    continue
            return False

    def available(self):
        return self._init_backend()

    def _get(self, path):
        if not self._init_backend():
            raise RuntimeError("未连接 Clash 控制接口")
        if self.backend in ("pipe", "unix"):
            return self._ipc_request("GET", path)
        r = self._http_request("GET", self.base, path, self.secret, timeout=5)
        return r.json() if r.content else {}

    def _put(self, path, body):
        if not self._init_backend():
            raise RuntimeError("未连接 Clash 控制接口")
        if self.backend in ("pipe", "unix"):
            return self._ipc_request("PUT", path, body)
        self._http_request("PUT", self.base, path, self.secret, timeout=5, body=body)
        return {}

    # ---------- public API ----------
    def current_node(self):
        p = self._get("/proxies").get("proxies", {})
        node = (p.get("GLOBAL") or {}).get("now")
        if not node:
            node = next((info["now"] for info in p.values()
                         if info.get("type") == "Selector" and info.get("now")), "")
        # Nested selectors and URL tests can point to another group.
        seen = set()
        while node:
            if node in seen:
                return ""
            seen.add(node)
            child = (p.get(node) or {}).get("now")
            if not child:
                return node
            node = child
        return ""

    def mode(self):
        try:
            return self._get("/configs").get("mode", "")
        except Exception:
            return ""

    def switch(self, node):
        """切换节点：总是设置 GLOBAL；规则模式下再同步节点选择类 Selector 组。"""
        if not self._init_backend():
            raise RuntimeError("未连接 Clash 控制接口（Clash 是否在运行？可在设置中填写控制接口）")
        self._put("/proxies/GLOBAL", {"name": node})
        mode = self.mode()
        if mode and mode != "global":
            p = self._get("/proxies").get("proxies", {})
            groups = []
            for name, info in p.items():
                if info.get("type") == "Selector" and node in (info.get("all") or []):
                    score = 0
                    if "节点选择" in name or name in ("PROXY", "Proxy", "Select"):
                        score = 2
                    groups.append((score, name))
            groups.sort(reverse=True)
            for _, name in groups[:1]:
                try:
                    self._put("/proxies/" + quote(name, safe=""), {"name": node})
                except Exception:
                    pass
        return True
