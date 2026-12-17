"""扫描引擎：每个并发 worker 起一个临时 mihomo 侧车进程，逐个节点切换后探测 Google。"""
import atexit
import os
import random
import re
import shutil
import socket
import string
import subprocess
import tempfile
import threading
import time

import requests

from .clash import DEFAULT_DNS
from .probe import DIRECT_NODE, probe_api, probe_google

_SIDECARS = []


def _cleanup_sidecars():
    for p in list(_SIDECARS):
        try:
            if p.poll() is None:
                p.terminate()
        except Exception:
            pass


atexit.register(_cleanup_sidecars)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Sidecar:
    """临时 mihomo 实例：使用原配置的 dns/hosts/proxies，但监听独立随机端口，
    不会影响用户正在使用的 7897/7890 代理和当前节点。"""

    def __init__(self, core, cfg):
        self.core = core
        self.cfg = cfg
        self.mixed_port = free_port()
        self.api_port = free_port()
        self.secret = "".join(random.choices(string.ascii_letters + string.digits, k=16))
        self.work = tempfile.mkdtemp(prefix="gcn-probe-")
        self.base = "http://127.0.0.1:%d" % self.api_port
        self.proc = None
        self.sess = None
        self.log_path = os.path.join(self.work, "mihomo.log")
        self._log_f = None
        self.error = ""

    def start(self):
        dns = self.cfg.dns if (self.cfg and self.cfg.dns) else DEFAULT_DNS
        # 侧车数据目录是空的，没有 MMDB；部分订阅（如 NCloud）的 dns.fallback-filter 开了 geoip，
        # 会触发内核下载 MMDB 失败退出。这里关掉 geoip 回退判定，避免依赖 MMDB 文件。
        dns = re.sub(r"(?m)^(\s*)geoip:\s*true\s*(?:#.*)?$", r"\1geoip: false", dns)
        hosts = self.cfg.hosts if self.cfg else ""
        proxies = self.cfg.proxies if self.cfg else ""
        if not proxies.strip():
            self.error = "配置中没有 proxies 块"
            return False
        cfg_path = os.path.join(self.work, "probe.yaml")
        parts = [
            "mixed-port: %d" % self.mixed_port,
            "mode: global",
            "log-level: warning",
            "allow-lan: false",
            "external-controller: 127.0.0.1:%d" % self.api_port,
            "secret: %s" % self.secret,
            "ipv6: false",
            dns,
            hosts,
            proxies,
        ]
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write("\n".join(p for p in parts if p) + "\n")
        try:
            self._log_f = open(self.log_path, "w", encoding="utf-8", errors="replace")
            popen_kwargs = {"stdout": self._log_f, "stderr": subprocess.STDOUT}
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.proc = subprocess.Popen(
                [self.core, "-d", self.work, "-f", cfg_path], **popen_kwargs)
        except Exception as e:
            self.error = "启动内核失败: %s" % e
            return False
        _SIDECARS.append(self.proc)
        self.sess = requests.Session()
        self.sess.headers.update({"Authorization": "Bearer " + self.secret})
        for _ in range(80):
            if self.proc.poll() is not None:
                self.error = "内核退出: " + self._tail_log()
                return False
            try:
                if self.sess.get(self.base + "/version", timeout=0.6).status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(0.2)
        self.error = "内核启动超时 " + self._tail_log()
        return False

    def _tail_log(self):
        try:
            if self._log_f:
                self._log_f.flush()
            with open(self.log_path, encoding="utf-8", errors="replace") as f:
                lines = [x.strip() for x in f.read().splitlines() if x.strip()]
            return " | ".join(lines[-2:])[:200]
        except Exception:
            return ""

    def select(self, node):
        r = self.sess.put(self.base + "/proxies/GLOBAL", json={"name": node}, timeout=4)
        if r.status_code not in (200, 204):
            raise RuntimeError("HTTP %s" % r.status_code)

    def stop(self):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=1)
                except Exception:
                    self.proc.kill()
        except Exception:
            pass
        try:
            if self.sess:
                self.sess.close()
        except Exception:
            pass
        try:
            if self._log_f:
                self._log_f.close()
        except Exception:
            pass
        try:
            shutil.rmtree(self.work, ignore_errors=True)
        except Exception:
            pass


class ScanEngine:
    def __init__(self, cfg, core, nodes, check_api=False, workers=4):
        self.cfg = cfg
        self.core = core
        self.nodes = list(nodes)
        self.check_api = check_api
        self.workers = max(1, min(int(workers), len(self.nodes) or 1))
        self.stop_event = threading.Event()

    def run(self, on_result):
        parts = [self.nodes[i::self.workers] for i in range(self.workers)]
        errors = []

        def work(part):
            side = None
            try:
                for node in part:
                    if self.stop_event.is_set():
                        break
                    if node == DIRECT_NODE:
                        g = probe_google(None)
                        res = {"node": node}
                        res.update(g)
                        if self.check_api and g["status"] in ("clean", "cn", "captcha"):
                            res["api"] = probe_api(None)
                        on_result(res)
                        continue
                    if side is None:
                        side = Sidecar(self.core, self.cfg)
                        if not side.start():
                            errors.append(side.error or "临时内核启动失败")
                            return
                    res = {"node": node}
                    try:
                        side.select(node)
                    except Exception as e:
                        res.update(status="dead", code=0, ms=0, url="",
                                   err="切换失败 %s" % type(e).__name__)
                        on_result(res)
                        continue
                    g = probe_google(side.mixed_port)
                    res.update(g)
                    if self.check_api and g["status"] in ("clean", "cn", "captcha"):
                        res["api"] = probe_api(side.mixed_port)
                    on_result(res)
            except Exception as e:
                errors.append(repr(e))
            finally:
                if side:
                    side.stop()

        threads = []
        for part in parts:
            if not part:
                continue
            t = threading.Thread(target=work, args=(part,), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        return errors
