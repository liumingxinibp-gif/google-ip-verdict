"""Clash / mihomo 配置、内核与端口发现（Windows / macOS）。"""
import os
import re
import shutil
import socket
import sys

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


def find_clash_config():
    """常见 Clash 客户端 live 配置路径，优先返回带节点列表的那个。"""
    existing = [p for p in _config_candidates() if os.path.isfile(p)]
    for p in existing:
        try:
            if Config.read(p).nodes:
                return p
        except Exception:
            continue
    return existing[0] if existing else None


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


class Config:
    """从 Clash / mihomo YAML 中提取扫描所需的最小信息（不依赖 PyYAML）。"""

    def __init__(self, text):
        self.text = text
        self.lines = text.splitlines()
        self.port = (self._int(r"^mixed-port:\s*['\"]?(\d+)")
                     or self._int(r"^port:\s*['\"]?(\d+)")
                     or self._int(r"^socks-port:\s*['\"]?(\d+)"))
        self.mode = self._str(r"^mode:\s*(\S+)") or "rule"
        self.controller = self._str(r"^external-controller:\s*(.+?)\s*$") or ""
        if self.controller in ("''", '""'):
            self.controller = ""
        self.secret = self._str(r"^secret:\s*(.+?)\s*$") or ""
        self.dns = self._block("dns")
        self.hosts = self._block("hosts")
        self.proxies = self._block("proxies")
        self.nodes = self._nodes()

    def _int(self, pat):
        m = re.search(pat, self.text, re.M)
        return int(m.group(1)) if m else None

    def _str(self, pat):
        m = re.search(pat, self.text, re.M)
        if not m:
            return None
        return m.group(1).strip().strip("'\"")

    def _block(self, key):
        s = None
        for i, line in enumerate(self.lines):
            if re.match(rf"^{key}:", line):
                s = i
                break
        if s is None:
            return ""
        e = len(self.lines)
        for i in range(s + 1, len(self.lines)):
            if re.match(r"^[A-Za-z0-9_-]+:", self.lines[i]):
                e = i
                break
        return "\n".join(self.lines[s:e])

    def _nodes(self):
        names = []
        for item in self._proxy_items():
            n = self._item_name(item)
            if not n:
                continue
            if any(w in n for w in INFO_WORDS):
                continue
            names.append(n)
        seen = set()
        out = []
        for n in names:
            if n not in seen:
                seen.add(n)
                out.append(n)
        return out

    def _proxy_items(self):
        """把 proxies 列表切成单条节点文本，兼容键顺序任意（如 NCloud 的 cipher 在前、name 在后）。"""
        if not self.proxies:
            return []
        raw_lines = self.proxies.splitlines()
        head = raw_lines[0]
        after = head.split(":", 1)[1].strip() if ":" in head else ""
        if after.startswith("["):
            flow = after + "\n" + "\n".join(raw_lines[1:])
            body = flow.strip()
            if body.startswith("["):
                body = body[1:]
            if body.rstrip().endswith("]"):
                body = body.rstrip()[:-1]
            return self._split_flow(body)
        lines = raw_lines[1:]
        indents = []
        for line in lines:
            m = re.match(r"^(\s*)-\s", line)
            if m:
                indents.append(len(m.group(1)))
        if not indents:
            return []
        base = min(indents)
        items = []
        cur = None
        for line in lines:
            m = re.match(r"^(\s*)-\s*(.*)$", line)
            if m and len(m.group(1)) == base:
                if cur is not None:
                    items.append("\n".join(cur))
                cur = ["  " + m.group(2)]
            elif cur is not None:
                cur.append(line)
        if cur is not None:
            items.append("\n".join(cur))
        return [x for x in items if x.strip()]

    @staticmethod
    def _split_flow(body):
        """按顶层逗号切分 YAML flow 列表/映射里的单条节点（忽略引号与括号内的逗号）。"""
        out = []
        cur = []
        depth = 0
        quote = ""
        i = 0
        while i < len(body):
            c = body[i]
            if quote:
                cur.append(c)
                if c == "\\" and quote == '"' and i + 1 < len(body):
                    cur.append(body[i + 1])
                    i += 2
                    continue
                if c == quote:
                    if quote == "'" and i + 1 < len(body) and body[i + 1] == "'":
                        cur.append(body[i + 1])
                        i += 2
                        continue
                    quote = ""
                i += 1
                continue
            if c in "'\"":
                quote = c
                cur.append(c)
            elif c in "[{(":
                depth += 1
                cur.append(c)
            elif c in "]})":
                depth -= 1
                cur.append(c)
            elif c == "," and depth == 0:
                out.append("".join(cur))
                cur = []
            else:
                cur.append(c)
            i += 1
        if "".join(cur).strip():
            out.append("".join(cur))
        return [x.strip() for x in out if x.strip()]

    @staticmethod
    def _scalar(raw):
        """取一个 YAML 标量值：去引号、去行尾注释，支持单/双引号转义。"""
        raw = raw.strip()
        if not raw:
            return ""
        if raw[0] == '"':
            out = []
            i = 1
            while i < len(raw):
                c = raw[i]
                if c == "\\" and i + 1 < len(raw):
                    nxt = raw[i + 1]
                    out.append({"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/"}.get(nxt, nxt))
                    i += 2
                    continue
                if c == '"':
                    break
                out.append(c)
                i += 1
            return "".join(out)
        if raw[0] == "'":
            out = []
            i = 1
            while i < len(raw):
                c = raw[i]
                if c == "'":
                    if i + 1 < len(raw) and raw[i + 1] == "'":
                        out.append("'")
                        i += 2
                        continue
                    break
                out.append(c)
                i += 1
            return "".join(out)
        m = re.search(r"\s+#", raw)
        if m:
            raw = raw[:m.start()]
        return raw.strip()

    @classmethod
    def _item_name(cls, item):
        text = item.strip()
        if text.startswith("{"):
            m = re.search(r"(?:^|[{,])\s*(?:\"name\"|'name'|name)\s*:\s*", text)
            if not m:
                return ""
            rest = text[m.end():]
            if rest[:1] in ("'", '"'):
                q = rest[0]
                i = 1
                while i < len(rest):
                    if rest[i] == "\\" and q == '"' and i + 1 < len(rest):
                        i += 2
                        continue
                    if rest[i] == q:
                        if q == "'" and i + 1 < len(rest) and rest[i + 1] == "'":
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                return cls._scalar(rest[:i])
            m2 = re.search(r"[,}]", rest)
            return cls._scalar(rest[:m2.start()] if m2 else rest)
        best = None
        for m in re.finditer(r"^[ \t]*(?:-\s+)?(?:\"name\"|'name'|name)\s*:\s*(.*)$", item, re.M):
            indent = len(m.group(0)) - len(m.group(0).lstrip(" \t"))
            if best is None or indent < best[0]:
                best = (indent, m.group(1))
        if best is None:
            return ""
        return cls._scalar(best[1])

    @classmethod
    def read(cls, path):
        if not path or not os.path.isfile(path):
            raise FileNotFoundError(path or "config path empty")
        with open(path, encoding="utf-8") as f:
            return cls(f.read())
