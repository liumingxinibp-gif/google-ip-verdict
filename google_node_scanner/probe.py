"""Google 送中探测：与浏览器插件一致的口径。"""
import socket
import time

import requests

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


def _proxies(port, scheme="http"):
    if port is None or str(port).strip() in ("", "0"):
        return None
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
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        remaining = timeout - (time.monotonic() - started)
        # Never substitute a direct request for a configured proxy.
        if not proxies or remaining < 0.1 or not _accepts_socks5(port, min(0.5, remaining)):
            raise
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise
        return s.get(url, proxies=_proxies(port, "socks5h"), timeout=remaining, **kwargs)


def probe_google(port, timeout=12.0):
    """通过 127.0.0.1:port 探测 Google；port 为 None/0 时直连（不经过本地代理、忽略系统代理环境变量）。

    每次新建 Session 并带 Connection: close，避免连接池复用旧节点的 TCP 隧道。
    """
    s = requests.Session()
    s.trust_env = False
    t0 = time.time()
    try:
        r = _get(s, GOOGLE_URL, port, timeout, allow_redirects=True,
                  headers={"Connection": "close", "User-Agent": UA,
                           "Accept-Language": "en-US,en;q=0.9"})
        dt = time.time() - t0
        return {"status": classify(r.url, r.status_code), "code": r.status_code,
                "ms": int(dt * 1000), "url": r.url}
    except Exception as e:
        return {"status": "dead", "code": 0, "ms": int((time.time() - t0) * 1000),
                "url": "", "err": type(e).__name__, "err_msg": str(e)[:120]}
    finally:
        s.close()


def probe_api(port, timeout=5.0):
    """可选：探测 Gemini 后端域名（能连通通常返回 404）；port 为 None/0 时直连。"""
    s = requests.Session()
    s.trust_env = False
    try:
        r = _get(s, API_URL, port, timeout,
                  headers={"Connection": "close", "User-Agent": UA})
        return str(r.status_code)
    except Exception:
        return "000"
    finally:
        s.close()


def probe_login(port, timeout=4.0):
    """探测 Google 登录/令牌端点 oauth2.googleapis.com（Antigravity 必需）；返回 ok / dead。"""
    s = requests.Session()
    s.trust_env = False
    try:
        r = _get(s, "https://oauth2.googleapis.com/token", port, timeout,
                  headers={"Connection": "close", "User-Agent": UA})
        return "ok" if r.status_code < 500 else "dead"
    except Exception:
        return "dead"
    finally:
        s.close()
