"""命令行模式：python run.py --cli [--limit N] [--api] [--port N]。

有 Clash 配置和 mihomo 内核时批量扫描全部节点；
没有时自动退化为端口模式：只探测 --port / 自动检测到的本地代理端口当前出口。
"""
import json
import os
import sys
from datetime import datetime

from .clash import Config, find_clash_config, find_core
from .engine import ScanEngine
from .probe import DIRECT_NODE, ERROR_LABELS, RES_LABEL, probe_api, probe_google
from .proxy_port import find_working_port, quick_port
from .settings import load_settings


def _out_base():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _write_results(out, port, config, results):
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"time": datetime.now().isoformat(timespec="seconds"), "port": port,
                   "config": config, "results": results}, f, ensure_ascii=False, indent=1)


def _print_result(res):
    label = RES_LABEL.get(res["status"], res["status"])
    detail = ERROR_LABELS.get(res.get("err"), "")
    print(f"{label:>4} {res.get('ms', 0):5d}ms {res['node']} {detail} {res.get('api', '')}".rstrip(),
          flush=True)


def _port_only(argv, port, out, result=None):
    print("mode=port-only port=%s（未检测到可批量扫描的 Clash 配置/内核，只测当前出口）" % port)
    res = result or probe_google(port, timeout=12.0)
    if "--api" in argv:
        res["api"] = probe_api(port, timeout=5.0)
    res["node"] = "当前代理出口（端口 %s）" % port
    _print_result(res)
    _write_results(out, port, "", [res])
    print("saved:", out)
    return 1 if res.get("status") == "dead" else 0


def cli_main(argv):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    settings = load_settings()
    port_arg = None
    if "--port" in argv:
        try:
            port_arg = int(argv[argv.index("--port") + 1])
            if not 1 <= port_arg <= 65535:
                raise ValueError
        except (ValueError, IndexError):
            print("请指定有效的本地代理端口（1–65535）。")
            return 1
    path = (settings.get("config_path") or "").strip() or find_clash_config()
    cfg = None
    if path:
        try:
            cfg = Config.read(path)
        except Exception:
            print("无法读取 Clash 配置，请检查配置文件。")
            path = ""
    if cfg and cfg.issue:
        print(cfg.issue)
    sp = str(settings.get("port") or "").strip()
    port = port_arg or (int(sp) if sp.isascii() and sp.isdigit() and len(sp) <= 5 and 0 < int(sp) <= 65535 else None)
    core = (settings.get("core_path") or "").strip() or find_core()
    out = os.path.join(_out_base(), "latest-results.json")

    # 没有 Clash 配置/节点，或没有 mihomo 内核：端口模式，只测当前出口
    if not cfg or not cfg.nodes or not core:
        result = None
        if port is None:
            port, _src, result = find_working_port(cfg)
        if not port and result:
            print("代理出口检测失败 · " + ERROR_LABELS.get(result.get("err"), "连接失败"))
            return 1
        if not port:
            print("未检测到可用的本地代理端口（可用 --port 指定，或在设置中填写）")
            return 1
        return _port_only(argv, port, out, result)

    if not port:
        port = (cfg.port if cfg else None) or quick_port(cfg)[0] or 7897
    print("config:", path)
    print("port=%s mode=%s nodes=%d core=%s" % (port, cfg.mode, len(cfg.nodes), core))
    nodes = cfg.nodes
    limit = None
    if "--limit" in argv:
        try:
            limit = int(argv[argv.index("--limit") + 1])
        except Exception:
            limit = None
    if limit:
        nodes = nodes[:limit]
    nodes = [DIRECT_NODE] + [n for n in nodes if n != DIRECT_NODE]
    check_api = "--api" in argv
    workers = int(settings.get("workers", 4) or 4)
    n = 1 if len(nodes) < 8 else max(1, min(workers, len(nodes) // 8, 6))
    engine = ScanEngine(cfg, core, nodes, check_api=check_api, workers=n)
    results = []

    def on_result(res):
        results.append(res)
        _print_result(res)

    errs = engine.run(on_result)
    _write_results(out, port, path, results)
    c = {}
    for r in results:
        c[r["status"]] = c.get(r["status"], 0) + 1
    print("---")
    print("summary:", c, "errors:", errs)
    for r in results:
        if r["status"] in ("clean", "cn"):
            print(r["status"], r["node"], r.get("ms"), r.get("api", ""))
    print("saved:", out)
    return 1 if errs else 0
