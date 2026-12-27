"""Synthetic local subscriptions only. No client settings, network or real nodes."""
from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import yaml

import run
from google_node_scanner import clash, cli, engine, proxy_port, settings, ui
from google_node_scanner.controller import LiveController
from google_node_scanner.probe import DIRECT_NODE


def subscription(name):
    return json.dumps({"proxies": [
        {"type": "http", "name": name, "server": "127.0.0.1", "port": 1}
    ]})


class LocalFiles(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "live.yaml"
        self.cache = self.root / "cache.yaml"


class ParserTests(LocalFiles):
    def test_formats_and_sidecar_names(self):
        cases = [
            ("\ufeffproxies: [{name: B, type: http}]", ["B"]),
            (subscription("🌐 香港 / A,#"), ["🌐 香港 / A,#"]),
            (r'proxies: [{name: "\u4e59"},{name: "x, #\"y"}]', ["乙", 'x, #"y']),
            ("proxies:\n- type: http\n  name: 'it''s A' # comment\n- name: 001", ["it's A", "001"]),
            ("proxies: [{name: on}, {name: off}, {name: on}, {name: 剩余流量}]", ["on", "off"]),
            ("proxy-providers:\n  demo:\n    type: inline\n    payload: [{name: B}]", ["B"]),
        ]
        for raw, names in cases:
            with self.subTest(raw=raw):
                cfg = clash.Config(raw)
                self.assertEqual(cfg.nodes, names)
                rows = yaml.safe_load(cfg.proxies)["proxies"]
                self.assertEqual([r["name"] for r in rows], names)

    def test_utf16_merge_and_isolation(self):
        self.config.write_text("""
defaults: &base {type: http, port: 1, server: 127.0.0.1, password: 0001}
proxies:
  - <<: *base
    name: 示例
  - {name: 示例, type: socks5}
  - {name: skip, type: direct}
  - {name: 直连（不走代理）, type: http}
dns: {enable: true, listen: '127.0.0.1:53'}
secret: 002
rules: [MATCH,DIRECT]
""", encoding="utf-16")
        cfg = clash.Config.read(self.config)
        self.assertEqual(cfg.secret, "002")
        self.assertNotIn("listen", cfg.dns)
        self.assertEqual(yaml.safe_load(cfg.proxies), {"proxies": [
            dict(name="示例", type="http", port=1, server="127.0.0.1", password="0001")]})

    def test_provider_cache_appears_and_changes(self):
        self.config.write_text("""
proxy-providers:
  local:
    type: http
    url: https://example.invalid/unused
    path: ./cache.yaml
    override: {additional-prefix: '[test] '}
""", encoding="utf-8")
        with patch("requests.Session.request", side_effect=AssertionError) as request:
            first = clash.Config.read(self.config)
            self.assertEqual(first.nodes, [])
            self.assertIn("缓存", first.issue)
            self.cache.write_text(subscription("A"), encoding="utf-8")
            self.assertFalse(first.unchanged(self.config))
            second = clash.Config.read(self.config)
            self.assertEqual(second.nodes, ["[test] A"])
            stamp = self.cache.stat().st_mtime_ns
            self.cache.write_text(subscription("B"), encoding="utf-8")
            os.utime(self.cache, ns=(stamp, stamp))
            self.assertFalse(second.unchanged(self.config))
            self.assertEqual(clash.Config.read(self.config).nodes, ["[test] B"])
            request.assert_not_called()

    def test_no_remote_or_escaping_paths(self):
        for path in ("../other.yaml", "//server/path", "C:/other", "/tmp/out", "https://example.invalid"):
            with self.subTest(path=path), patch.object(clash, "_read_text") as read:
                cfg = clash.Config(json.dumps({"proxy-providers": {"p": {"path": path}}}), self.root)
                self.assertTrue(cfg.issue)
                read.assert_not_called()

    def test_newest_subscription_wins_over_stale_candidate(self):
        with patch.object(clash, "_config_candidates", return_value=[self.config, self.cache]):
            self.config.write_text(subscription("A"), encoding="utf-8")
            os.utime(self.config, (100, 100))
            before = clash.config_signature()
            self.cache.write_text(subscription("B"), encoding="utf-8")
            self.assertNotEqual(before, clash.config_signature())
            self.assertEqual(clash.find_clash_config(), self.cache)
            self.cache.write_text("port: 8080", encoding="utf-8")
            self.assertEqual(clash.find_clash_config(), self.config)

    def test_bad_document_is_rejected(self):
        for raw in ("proxies: [", "unconverted-string", "proxies: bad", "!!python/object:bad {}"):
            with self.assertRaises((ValueError, yaml.YAMLError)):
                clash.Config(raw)


class TransportTests(unittest.TestCase):
    def test_separate_listeners(self):
        cfg = clash.Config("mixed-port: 0\nport: '2222'\nsocks-port: 3333")
        with patch.object(proxy_port, "system_proxy_port", return_value=(None, "")), \
                patch.object(proxy_port, "listening_ports", return_value=[]), \
                patch.object(proxy_port, "port_open", return_value=True):
            port, _, _ = proxy_port.find_working_port(
                cfg, probe=lambda p, timeout: {"status": "clean" if p == 3333 else "dead"})
        self.assertEqual(port, 3333)
        self.assertEqual(proxy_port.parse_proxy_server("socks=127.0.0.1:3333"), 3333)

    def test_no_direct_request_on_invalid_port_or_failure(self):
        with patch.object(cli, "load_settings", return_value={"port": "0"}), \
                patch.object(cli, "find_clash_config", return_value=None), \
                patch.object(cli, "find_working_port", return_value=(None, "", None)), \
                patch.object(cli, "_write_results"), patch.object(cli, "probe_google") as probe, \
                redirect_stdout(StringIO()):
            self.assertEqual(cli.cli_main(["--cli", "--port", "0"]), 1)
            self.assertEqual(cli.cli_main(["--cli"]), 1)
            probe.assert_not_called()
            probe.return_value = {"status": "dead"}
            self.assertEqual(cli.cli_main(["--cli", "--port", "1080"]), 1)
            probe.assert_called_once_with(1080, timeout=12.0)

    def test_nested_runtime_groups_and_cycle(self):
        ctrl = LiveController()
        proxies = {"GLOBAL": {"now": "group"}, "group": {"now": "auto"}, "auto": {"now": "乙"}}
        with patch.object(ctrl, "_get", return_value={"proxies": proxies}):
            self.assertEqual(ctrl.current_node(), "乙")
            proxies["auto"]["now"] = "group"
            self.assertEqual(ctrl.current_node(), "")

    def test_selector_name_is_one_path_component(self):
        ctrl = LiveController()
        with patch.object(ctrl, "_init_backend", return_value=True), \
                patch.object(ctrl, "mode", return_value="rule"), patch.object(ctrl, "_put") as put, \
                patch.object(ctrl, "_get", return_value={"proxies": {
                    "x/y #": {"type": "Selector", "all": ["B"]}}}):
            ctrl.switch("B")
            put.assert_called_with("/proxies/x%2Fy%20%23", {"name": "B"})


class DesktopSwitch(LocalFiles):
    def test_main_scan_button_reloads_without_restart(self):
        self.config.write_text(subscription("A"), encoding="utf-8")
        prefs = dict(settings.DEFAULT_SETTINGS, core_path=__file__)
        selected = []

        def click(app, expected):
            app.btn_scan.invoke()
            deadline = time.monotonic() + 5
            while app.scanning and time.monotonic() < deadline:
                app.update()
                time.sleep(.01)
            self.assertFalse(app.scanning)
            self.assertEqual(set(app.results), {DIRECT_NODE, expected})
            self.assertEqual(selected[-1], expected)

        def exercise(app):
            try:
                app.withdraw()
                click(app, "A")
                stamp = self.config.stat().st_mtime_ns
                self.config.write_text(subscription("B"), encoding="utf-8")
                os.utime(self.config, ns=(stamp, stamp))
                self.assertFalse(app._snapshot_current())
                app.auto_var.set(True)
                app._maybe_autoswitch()
                self.assertIn("取消", app.status_var.get())
                app.auto_var.set(False)
                click(app, "B")
                self.assertEqual(selected, ["A", "B"])
                self.config.write_text("proxy-providers:\n  p: {type: file, path: cache.yaml}",
                                       encoding="utf-8")
                app._check_config_change()
                self.assertFalse(app.results)
                self.assertIn("缓存", app.status_var.get())
                self.cache.write_text(subscription("C"), encoding="utf-8")
                app._check_config_change()
                self.assertEqual(app.cfg.nodes, ["C"])
                click(app, "C")
            finally:
                for timer in app.tk.call("after", "info"):
                    app.after_cancel(timer)
                app._on_close()

        with ExitStack() as stack:
            for obj, key, value in [
                (sys, "argv", ["run.py"]), (ui.App, "mainloop", exercise),
                (ui.App, "_attach_win_tray", lambda app: None),
                (ui, "load_settings", lambda: prefs), (ui, "save_settings", lambda _: True),
                (clash, "_config_candidates", lambda: [self.config]),
                (engine, "probe_google", lambda port: dict(status="clean", ms=5, code=200)),
            ]:
                stack.enter_context(patch.object(obj, key, value))
            side = stack.enter_context(patch.object(engine, "Sidecar")).return_value
            side.start.return_value = True
            side.mixed_port = 4321
            side.select.side_effect = selected.append
            request = stack.enter_context(patch("requests.Session.request", side_effect=AssertionError))
            try:
                run.main()
            except tk.TclError as e:
                if "display" in str(e).lower():
                    self.skipTest("needs a desktop")
                raise
            request.assert_not_called()
