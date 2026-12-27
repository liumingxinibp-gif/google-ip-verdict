"""Clash / mihomo 配置、内核与端口发现（Windows / macOS）。"""
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import socket
import sys

import yaml

from .probe import DIRECT_NODE

DEFAULT_DNS = """dns:
  enable: true
  ipv6: false
  enhanced-mode: fake-ip
  nameserver:
    - 223.5.5.5
    - 119.29.29.29"""

INFO_WORDS = ("流量", "剩余", "到期", "套餐", "官网", "客服", "重置", "距离", "温馨提示", "网址",
              "跳转域名", "请勿连接", "域名", "过期", "群组", "电报")

CORE_CANDIDATES = [
    r"C:\Program Files\Clash Verge\verge-mihomo.exe",
    r"C:\Program Files (x86)\Clash Verge\verge-mihomo.exe",
]

# macOS：Clash Verge 官方安装包把内核放在 .app 内部；Homebrew / 手动安装的 mihomo 常见于以下位置。
# Finder 启动的 .app 里 PATH 往往只有 /usr/bin:/bin:/usr/sbin:/sbin，所以必须写绝对路径。
MAC_CORE_CANDIDATES = [
    "/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo",
    os.path.expanduser("~/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo"),
    "/opt/homebrew/bin/verge-mihomo",
    "/usr/local/bin/verge-mihomo",
    "/opt/homebrew/bin/mihomo",
    "/usr/local/bin/mihomo",
]

PORT_CANDIDATES = [7897, 7890, 7891, 10809, 10808, 1080, 2080, 8080]


def _config_candidates():
    """按优先级列出各平台常见 Clash 客户端的 live 配置文件路径。"""
    home = os.path.expanduser("~")
    cands = []
    if sys.platform == "darwin":
        support = os.path.join(home, "Library", "Application Support")
        for app_id in ("io.github.clash-verge-rev.clash-verge-rev",
                       "io.github.clash-verge-rev.clash-verge-rev.dev"):
            base = os.path.join(support, app_id)
            cands += [
                os.path.join(base, "clash-verge.yaml"),
                os.path.join(base, "config.yaml"),
            ]
        cands += [
            os.path.join(support, "clash-verge", "clash-verge.yaml"),
            os.path.join(support, "clash-nyanpasu", "clash-nyanpasu.yaml"),
            os.path.join(home, ".config", "clash", "config.yaml"),
            os.path.join(home, ".config", "mihomo", "config.yaml"),
        ]
        return cands
    if sys.platform.startswith("linux"):
        xdg = os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config"))
        data = os.environ.get("XDG_DATA_HOME", os.path.join(home, ".local", "share"))
        return [
            os.path.join(data, "io.github.clash-verge-rev.clash-verge-rev", "clash-verge.yaml"),
            os.path.join(data, "io.github.clash-verge-rev.clash-verge-rev", "config.yaml"),
            os.path.join(xdg, "clash", "config.yaml"),
            os.path.join(xdg, "mihomo", "config.yaml"),
            os.path.join(xdg, "clash-nyanpasu", "clash-nyanpasu.yaml"),
        ]
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        cands += [
            os.path.join(appdata, "io.github.clash-verge-rev.clash-verge-rev", "clash-verge.yaml"),
            os.path.join(appdata, "io.github.clash-verge-rev.clash-verge-rev", "config.yaml"),
            os.path.join(appdata, "clash-verge", "clash-verge.yaml"),
            os.path.join(appdata, "clash-nyanpasu", "clash-nyanpasu.yaml"),
        ]
    cands += [
        os.path.join(home, ".config", "clash", "config.yaml"),
        os.path.join(home, ".config", "mihomo", "config.yaml"),
    ]
    return cands


def config_signature(manual="", dependencies=()):
    """Watch missing paths as well, including caches created after startup."""
    paths = [manual] if manual else _config_candidates()
    stamps = []
    for path in [*paths, *dependencies]:
        try:
            st = os.stat(path)
            stamps.append((path, st.st_mtime_ns, st.st_size, st.st_ino))
        except OSError:
            stamps.append((path, None))
    return tuple(stamps)


def find_clash_config():
    """Prefer the most recently written live subscription over stale alternatives."""
    existing = [s for s in config_signature() if s[1] is not None]
    existing.sort(key=lambda s: s[1], reverse=True)
    for path, *_ in existing:
        try:
            data = _mapping(_read_text(path))
            if "proxies" in data or "proxy-providers" in data:
                return path
        except Exception:
            continue
    return existing[0][0] if existing else None


def find_core():
    """寻找可用的 mihomo / clash 内核可执行文件。"""
    cands = []
    if sys.platform == "darwin":
        cands += MAC_CORE_CANDIDATES
    elif os.name == "nt":
        cands += CORE_CANDIDATES
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            cands.append(os.path.join(local, "Programs", "Clash Verge", "verge-mihomo.exe"))
    else:
        cands += [
            "/usr/bin/verge-mihomo",
            "/usr/local/bin/verge-mihomo",
            "/usr/bin/mihomo",
            "/usr/local/bin/mihomo",
        ]
    for c in cands:
        if os.path.isfile(c) and (os.name == "nt" or os.access(c, os.X_OK)):
            return c
    for name in ("verge-mihomo", "mihomo", "clash-meta", "clash"):
        w = shutil.which(name)
        if w:
            return w
    return None


def port_open(port, timeout=0.25):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def detect_port(cfg=None):
    """优先用配置里的端口，否则探测常见本地代理端口。返回可用端口或 None。"""
    cands = []
    if cfg is not None and cfg.port:
        cands.append(cfg.port)
    for p in PORT_CANDIDATES:
        if p not in cands:
            cands.append(p)
    for p in cands:
        if port_open(p):
            return p
    return None


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    """Preserve textual identifiers even when YAML 1.1 infers a number or bool."""

    def construct_mapping(self, node, deep=False):
        data = super().construct_mapping(node, deep=deep)
        for key, value in node.value:
            if (key.value in ("name", "password", "username", "secret", "uuid", "psk")
                    and isinstance(value, yaml.ScalarNode)):
                data[key.value] = value.value
        return data


def _mapping(text):
    text = text.lstrip("\ufeff")
    if text.lstrip().startswith("{"):
        try:
            data = json.loads(text)  # Includes UTF-16 surrogate pairs in escaped JSON.
        except json.JSONDecodeError:
            data = yaml.load(text, Loader=_Loader)
    else:
        data = yaml.load(text, Loader=_Loader)
    if not isinstance(data, dict):
        raise ValueError("需要 Clash / mihomo 配置")
    return data


def _block(key, value):
    if not value:
        return ""
    return yaml.safe_dump({key: value}, allow_unicode=True, sort_keys=False).rstrip()


def _port(value):
    if str(value).isascii() and str(value).isdigit() and len(str(value)) <= 5:
        port = int(value)
        if 1 <= port <= 65535:
            return port
    return None


def _provider_file(base, raw):
    # Treat subscription paths as untrusted, including Windows UNC/device paths.
    if not base or not isinstance(raw, str) or not raw:
        return None
    relative = PureWindowsPath(raw)
    if relative.anchor or ".." in relative.parts or ":" in raw or "\x00" in raw:
        return None
    root = Path(base).resolve()
    path = (root / raw).resolve()
    return path if path.is_relative_to(root) else None


def _read_text(path):
    raw = Path(path).read_bytes()
    return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")


class Config:
    """One local snapshot shared by node discovery and the isolated core."""

    def __init__(self, text, base=None):
        data = _mapping(text)
        self.text = text
        ports = [_port(data.get(k)) for k in ("mixed-port", "port", "socks-port")]
        self.ports = list(dict.fromkeys(p for p in ports if p))
        self.port = self.ports[0] if self.ports else None
        self.mode = str(data.get("mode") or "rule")
        self.controller = str(data.get("external-controller") or "")
        self.secret = str(data.get("secret") or "")
        dns = data.get("dns")
        if isinstance(dns, dict):
            dns = dict(dns)
            dns.pop("listen", None)  # Don't compete with the running client's DNS server.
        self.dns = _block("dns", dns)
        self.hosts = _block("hosts", data.get("hosts"))
        self.dependencies = {}
        self.issue = ""
        rows = data.get("proxies") or []
        if not isinstance(rows, list):
            raise ValueError("proxies 应为列表")
        rows = list(rows)
        providers = data.get("proxy-providers") or {}
        if not isinstance(providers, dict):
            raise ValueError("proxy-providers 应为映射")
        for provider in providers.values():
            try:
                rows.extend(self._provider_rows(provider, base))
            except (OSError, RuntimeError, ValueError, yaml.YAMLError):
                self.issue = "节点提供器缺少缓存或格式不支持，请更新缓存或导出含 proxies 的配置。"

        selected = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get("name")
            if (not isinstance(name, str) or not name.strip() or "\x00" in name
                    or name in (DIRECT_NODE, "DIRECT", "REJECT", "GLOBAL")
                    or str(row.get("type", "")).lower() in ("direct", "reject")
                    or any(word in name for word in INFO_WORDS)):
                continue
            selected.setdefault(name, row)
        self.nodes = list(selected)
        self.proxies = _block("proxies", list(selected.values()))
        if not self.nodes and not self.issue:
            self.issue = "配置没有可扫描节点，请导出含 proxies 的 Clash 配置。"

    def _provider_rows(self, provider, base):
        if not isinstance(provider, dict) or any(provider.get(k) for k in (
                "filter", "exclude-filter", "exclude-type")):
            raise ValueError
        if provider.get("type") == "inline":
            rows = provider.get("payload")
        else:
            path = _provider_file(base, provider.get("path"))
            if path is None:
                raise ValueError
            self.dependencies[path] = None
            if not path.is_file():
                raise ValueError
            text = _read_text(path)
            self.dependencies[path] = text
            rows = _mapping(text).get("proxies")
        if not isinstance(rows, list):
            raise ValueError
        override = provider.get("override") or {}
        if not isinstance(override, dict) or set(override) - {"additional-prefix", "additional-suffix"}:
            raise ValueError
        prefix = str(override.get("additional-prefix") or "")
        suffix = str(override.get("additional-suffix") or "")
        return [dict(row, name=prefix + row["name"] + suffix) for row in rows
                if isinstance(row, dict) and isinstance(row.get("name"), str)]

    def unchanged(self, path):
        try:
            return (self.text == _read_text(path)
                    and all((text == _read_text(p) if p.is_file() else text is None)
                            for p, text in self.dependencies.items()))
        except (OSError, ValueError):
            return False

    @classmethod
    def read(cls, path):
        if not path or not os.path.isfile(path):
            raise FileNotFoundError("配置不存在")
        return cls(_read_text(path), Path(path).parent)
