"""本地代理端口发现：不依赖 Clash Verge，适配任意本地 HTTP 代理（Clash / mihomo / 小火箭 / v2rayN / Shadowsocks 等）。

候选顺序：系统代理 → Clash 配置端口 → 常见本地代理端口 → 本机回环监听端口。
自动模式会逐个用 Google 探针验证，只接受“看起来像 Google 响应”的端口，
避免把普通 HTTP 服务误当代理。
"""
import os
import re
import subprocess
import sys

from .probe import probe_google

COMMON_PORTS = [
    7897, 7890, 7891, 7892, 7893, 7894, 10808, 10809, 1080, 1087, 1086,
    2080, 2081, 6152, 6153, 20171, 20172, 8889, 8118, 1081, 3128, 8080,
]
MAX_PROBE = 24


def parse_proxy_server(raw):
    """从 Windows ProxyServer 字符串解析 HTTP 代理端口。

    支持 `127.0.0.1:7897`、`http=127.0.0.1:7897;https=127.0.0.1:7897`、`http://127.0.0.1:7897`。
    """
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    parts = [p.strip() for p in text.split(";") if p.strip()]
    entries = {}
    loose = []
    for p in parts:
        m = re.match(r"^(https?|socks5?|socks)=(.+)$", p, re.I)
        if m:
            entries[m.group(1).lower()] = m.group(2).strip()
        else:
            loose.append(p)
    order = [entries.get(k) for k in ("http", "https", "socks5", "socks")] + loose
    for val in order:
        if not val:
            continue
        v = re.sub(r"^[a-zA-Z0-9+.-]+://", "", val).strip()
        host, _, port = v.rpartition(":")
        if not host:
            continue
        if port.isdigit():
            pv = int(port)
            if 1 <= pv <= 65535:
                return pv
    return None


def system_proxy_port():
    """读取系统代理（Windows 注册表 / macOS scutil / 环境变量）。返回 (port, source) 或 (None, "")."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
                try:
                    enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
                except OSError:
                    enabled = 0
                if enabled:
                    try:
                        server, _ = winreg.QueryValueEx(k, "ProxyServer")
                    except OSError:
                        server = ""
                    p = parse_proxy_server(server)
                    if p:
                        return p, "系统代理"
        except Exception:
            pass
        # 环境变量（部分绿色版 VPN / 终端启动场景）
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            p = parse_proxy_server(os.environ.get(name, ""))
            if p:
                return p, "环境变量"
        return None, ""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True,
                                 timeout=3).stdout
            kv = {}
            for line in out.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    kv[k.strip()] = v.strip()
            for en_key, port_key in (("HTTPEnable", "HTTPPort"), ("HTTPSEnable", "HTTPSPort"),
                                     ("SOCKSEnable", "SOCKSPort")):
                if kv.get(en_key) == "1" and str(kv.get(port_key, "")).isdigit():
                    p = int(kv[port_key])
                    if 1 <= p <= 65535:
                        return p, "系统代理"
        except Exception:
            pass
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            p = parse_proxy_server(os.environ.get(name, ""))
            if p:
                return p, "环境变量"
        return None, ""
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        p = parse_proxy_server(os.environ.get(name, ""))
        if p:
            return p, "环境变量"
    return None, ""


def listening_ports():
    """本机回环正在监听的 TCP 端口（从高到低，排除常见的系统 / 开发端口）。"""
    ports = []
    if sys.platform == "win32":
        try:
            out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True,
                                 text=True, errors="replace", timeout=5,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            for line in out.splitlines():
                m = re.match(r"^\s*TCP\s+(127\.0\.0\.1|0\.0\.0\.0|\[::1\]|\[::\]):(\d+)\s+\S+\s+\S*LISTEN", line, re.I)
                if m:
                    ports.append(int(m.group(2)))
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            out = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"], capture_output=True,
                                 text=True, errors="replace", timeout=5).stdout
            for line in out.splitlines():
                m = re.search(r"(?:127\.0\.0\.1|\*|\[::1\]|localhost):(\d+)\s+\(LISTEN\)", line)
                if m:
                    ports.append(int(m.group(1)))
        except Exception:
            pass
    else:
        try:
            with open("/proc/net/tcp", encoding="utf-8") as f:
                for line in f.readlines()[1:]:
                    cols = line.split()
                    if len(cols) > 3 and cols[3] == "0A":
                        hexip, _, hexport = cols[1].partition(":")
                        if hexip in ("0100007F", "00000000"):
                            ports.append(int(hexport, 16))
        except Exception:
            pass
    seen = set()
    out = []
    for p in sorted(set(ports), reverse=True):
        if 1024 <= p <= 65535 and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def candidate_ports(cfg=None):
    """按优先级返回 (port, source) 候选列表。"""
    cands = []
    seen = set()

    def add(p, src):
        if p is None:
            return
        try:
            p = int(p)
        except Exception:
            return
        if not (1 <= p <= 65535) or p in seen:
            return
        seen.add(p)
        cands.append((p, src))

    sp, sp_src = system_proxy_port()
    add(sp, sp_src)
    for port in getattr(cfg, "ports", [getattr(cfg, "port", None)]):
        add(port, "来自 Clash 配置")
    for p in COMMON_PORTS:
        add(p, "常见代理端口")
    for p in listening_ports():
        add(p, "本机监听端口")
    return cands


def looks_like_google(res):
    """响应是否确实来自 Google（用于排除非代理的普通 HTTP 服务）。"""
    if not res:
        return False
    st = res.get("status")
    if st in ("clean", "cn", "captcha"):
        return True
    url = str(res.get("url", "")).lower()
    if "google." in url and res.get("code") in (200, 301, 302, 303, 307, 308):
        return True
    return False


def port_open(port, timeout=0.25):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def find_working_port(cfg=None, timeout=4.0, probe=None):
    """自动寻找可用的本地代理端口。返回 (port, source, result)；失败时可返回 (None, 来源, TLS 错误)，不把失败端口当作可用。"""
    probe = probe or probe_google
    failure = None
    tried = 0
    for p, src in candidate_ports(cfg):
        if tried >= MAX_PROBE:
            break
        if not port_open(p):
            continue
        tried += 1
        try:
            res = probe(p, timeout=timeout)
        except Exception:
            continue
        if looks_like_google(res):
            return p, src, res
        if not failure and res and res.get("err") in ("SSLError", "SSLEOFError", "SSLCertVerificationError"):
            failure = (None, src, res)
    return failure or (None, "", None)


def quick_port(cfg=None):
    """不联网的快速猜测：系统代理 → Clash 配置端口 → 常见端口 → 任意监听端口。"""
    for p, src in candidate_ports(cfg):
        if port_open(p):
            return p, src
    return None, ""
