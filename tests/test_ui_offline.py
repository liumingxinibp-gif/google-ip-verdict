"""Isolated desktop acceptance tests; run from source with Python -B.

The fixtures contain no subscription, executable or real node. Block live I/O
even if an offline guard is accidentally removed. Run on a desktop / Xvfb.
"""
from contextlib import ExitStack, contextmanager
from io import StringIO
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from google_node_scanner import APP_NAME, __version__, settings, ui

ROWS = [
    dict(node="华东 · 样例甲", ms=100, status="clean", code=200),
    dict(node="北部 乙", ms=9, status="cn", code=302),
    dict(node="南部【丙】", ms=21, status="captcha", code=429),
    dict(node="西部 / 丁", ms=0, status="dead", code=0, err="Timeout"),
    dict(node="其他 " + "长" * 100, ms=14, status="other", code=503),
]


@contextmanager
def no_io():
    """Use strict mocks: even a *caught* attempt counts as a failure."""
    attempts = []

    def block(name):
        def forbidden(*args, **kwargs):
            attempts.append(name)
            raise AssertionError("unexpected effect: " + name)
        return forbidden

    with ExitStack() as stack:
        for obj, names in (
            (socket, ["getaddrinfo", "create_connection"]),
            (socket.socket, ["connect", "connect_ex", "sendto", "bind"]),
            (subprocess, ["Popen"]),
            (settings, ["load_settings", "save_settings"]),
            (ui, ["find_clash_config", "find_core", "quick_port", "port_open",
                  "find_working_port", "probe_google", "probe_login", "probe_api",
                  "LiveController", "ScanEngine", "save_settings", "load_settings"]),
        ):
            for name in names:
                if hasattr(obj, name):
                    stack.enter_context(patch.object(obj, name, block(name)))
        yield
        if attempts:
            raise AssertionError("Blocked effects: " + ", ".join(attempts))


def render(app):
    app.update_idletasks()
    app.update()


def invisibly(app):
    if sys.platform == "win32":
        app.attributes("-alpha", 0.0)
    app.geometry("+5000+5000")
    render(app)


class Entrypoint(unittest.TestCase):
    def test_version(self):
        with patch.object(sys, "argv", ["run.py", "--version"]), \
                patch.object(sys, "stdout", new_callable=StringIO) as output:
            runpy.run_path(str(SOURCE / "run.py"), run_name="__main__")
        self.assertEqual(output.getvalue().strip(), __version__)

    def test_release_smoke_version(self):
        # This staged release must not silently ship the previous app version.
        self.assertEqual(__version__, "0.5.1")

    def test_default_settings_no_implicit_switch(self):
        self.assertIs(settings.DEFAULT_SETTINGS["auto_switch"], False)
        self.assertIs(settings.DEFAULT_SETTINGS["check_api"], False)

    def test_demo_dispatch(self):
        with no_io(), patch.object(sys, "argv", ["run.py", "--demo"]), \
                patch.object(ui, "run_gui") as launch:
            runpy.run_path(str(SOURCE / "run.py"), run_name="__main__")
        launch.assert_called_once_with(preview=True)


class DesktopCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        stack.enter_context(no_io())
        cls.callback_errors = []
        try:
            cls.app = ui.App(offline=True)
        except tk.TclError as e:
            if "display" in str(e).lower():
                raise unittest.SkipTest("Needs a desktop or Xvfb") from e
            raise
        stack.callback(cls.app.destroy)
        cls.app.report_callback_exception = lambda typ, exc, tb: cls.callback_errors.append(str(exc))
        invisibly(cls.app)
        cls.initial = (cls.app.scanning, bool(cls.app.auto_var.get()),
                       len(cls.app.tree.get_children()), cls.app.title())

    def setUp(self):
        app = self.app
        app.search_var.set("")
        app.filter_var.set("全部")
        app.auto_var.set(False)
        app.port_only = False
        app._refresh_table()
        render(app)

    def tearDown(self):
        if self.app.scanning:
            self.app._stop_scan()
            self.app._handle(("done", [], self.app._scan_id))
        render(self.app)
        self.assertEqual(self.callback_errors, [])

    def begin(self, rows=ROWS):
        self.app._begin_scan([r["node"] for r in rows])
        return self.app._scan_id

    def complete(self, rows=ROWS):
        current = self.begin(rows)
        for r in rows:
            self.app._handle(("result", r.copy(), current))
        self.app._handle(("done", [], current))
        render(self.app)

    def test_initial_state_and_title(self):
        scanning, automatic, count, title = self.initial
        self.assertFalse(scanning)
        self.assertFalse(automatic)
        self.assertEqual(count, 0)
        self.assertIn(APP_NAME, title)
        self.assertIn(__version__, title)

    def test_all_statuses_search_filter_reset(self):
        app = self.app
        self.complete()
        self.assertEqual(app.done_count, 5)
        self.assertEqual(len(app.tree.get_children()), 5)
        self.assertIn("HTTP 503", ui.result_detail(ROWS[-1]))
        self.assertNotIn("HTTP 429", ui.result_detail(dict(ROWS[2], code=200)))
        for label, row in zip(("可用", "送中", "限流", "不通", "其他"), ROWS):
            app.filter_var.set(label)
            app._refresh_table()
            visible = app._visible_results()
            self.assertEqual([r["node"] for r in visible], [row["node"]])
            self.assertEqual(len(app.tree.get_children()), 1)
        app.search_var.set("华东")
        app._refresh_table()
        self.assertEqual(len(app.tree.get_children()), 0)
        app.filter_var.set("全部")
        app._refresh_table()
        self.assertEqual(len(app.tree.get_children()), 1)
        app.search_var.set("")
        app._refresh_table()
        self.assertEqual(len(app.tree.get_children()), 5)
        self.assertEqual(set(app.results), {r["node"] for r in ROWS})

    def test_large_snapshot_and_emoji_names(self):
        app = self.app
        sample = [dict(ROWS[i % 5], node="测试 ✨ [%03d] 甲乙 %s" % (i, "🚀" if i % 2 else "本地"))
                  for i in range(240)]
        self.complete(sample)
        self.assertEqual(len(app.tree.get_children()), len(sample))
        self.assertEqual(app.done_count, len(sample))
        app.search_var.set("本地")
        app.filter_var.set("可用")
        app._refresh_table()
        render(app)
        self.assertEqual(len(app.tree.get_children()), 24)
        self.assertEqual(set(app.results), {r["node"] for r in sample})

    def test_sort_duration_is_numeric(self):
        app = self.app
        self.complete(ROWS[:3])
        app._sort_by("ms")
        first = [r["ms"] for r in app._visible_results()]
        app._sort_by("ms")
        second = [r["ms"] for r in app._visible_results()]
        self.assertIn(first, ([9, 21, 100], [100, 21, 9]))
        self.assertEqual(first, second[::-1])

    def test_stop_does_not_trigger_automatic_switch(self):
        app = self.app
        app.auto_var.set(True)
        with patch.object(app, "_maybe_autoswitch") as switch, patch.object(app, "offline", False):
            current = self.begin()
            app._handle(("result", ROWS[0].copy(), current))
            app._stop_scan()
            app._handle(("done", [], current))
            render(app)
            switch.assert_not_called()
        self.assertFalse(app.scanning)
        self.assertEqual((app.done_count, app.total, len(app.results)), (1, 5, 1))
        self.assertLess(app.progress.get(), 1.0)
        self.assertIn("停", app.prog_lbl.cget("text") + app.status_var.get())
        self.assertEqual(app.btn_scan.cget("state"), "normal")
        self.assertEqual(app.btn_stop.cget("state"), "disabled")

    def test_stale_completion_and_unrequested_result(self):
        app = self.app
        old = self.begin()
        app._stop_scan()
        app._handle(("done", [], old))
        current = self.begin(ROWS[:2])
        self.assertNotEqual(current, old)
        app._handle(("result", ROWS[0].copy(), old))
        app._handle(("done", [], old))
        app._handle(("result", ROWS[-1].copy(), current))
        self.assertTrue(app.scanning)
        self.assertEqual((app.done_count, len(app.results)), (0, 0))
        app._handle(("result", ROWS[1].copy(), current))
        app._handle(("result", ROWS[1].copy(), current))
        self.assertEqual((app.done_count, len(app.results)), (1, 1))
        app._stop_scan()
        app._handle(("done", [], current))

    def test_partial_failure_is_not_a_success(self):
        app = self.app
        app.auto_var.set(True)
        with patch.object(app, "_maybe_autoswitch") as switch, patch.object(app, "offline", False):
            current = self.begin()
            app._handle(("result", ROWS[0].copy(), current))
            app._handle(("done", ["synthetic error"], current))
            switch.assert_not_called()
        self.assertFalse(app.scanning)
        self.assertEqual(len(app.results), 1)
        self.assertLess(app.progress.get(), 1.0)

    def test_key_bindings(self):
        widget = self.app
        mod = "Command" if sys.platform == "darwin" else "Control"
        for key in (f"<{mod}-f>", f"<{mod}-e>", "<Escape>"):
            self.assertTrue(widget.bind(key) or widget.bind_all(key), key)

        with patch.object(widget.search_entry, "focus_set") as focus:
            widget._focus_search()
            focus.assert_called_once()
        widget.search_var.set("北")
        widget.filter_var.set("其他")
        widget._clear_filters()
        self.assertEqual((widget.search_var.get(), widget.filter_var.get()), ("", "全部"))

    def test_offline_substitutes_prove_positive_control(self):
        app = self.app
        app.auto_var.set(True)
        with patch.object(app, "_maybe_autoswitch") as switch, patch.object(app, "offline", False):
            current = self.begin(ROWS[:1])
            app._handle(("result", ROWS[0].copy(), current))
            app._handle(("done", [], current))
            app._handle(("done", [], current))
            switch.assert_called_once()
        self.assertEqual(app.progress.get(), 1.0)

    def test_optional_checks_are_not_sent_by_default(self):
        import queue
        app = self.app
        with patch.object(app, "_resolve_port", return_value=(1234, "示例", None)), \
                patch.object(app, "q", queue.Queue()), \
                patch.object(ui, "probe_google", side_effect=lambda *a, **k: ROWS[0].copy()) as primary, \
                patch.object(ui, "probe_api") as api, patch.object(ui, "probe_login") as login:
            app._current_thread(1, False)
            self.assertEqual(primary.call_count, 2)
            api.assert_not_called()
            login.assert_not_called()

    def test_invalid_port_rejected_and_secret_masked(self):
        with patch.object(ui.SettingsDialog, "_grab", return_value=None):
            dlg = ui.SettingsDialog(self.app)
            try:
                invisibly(dlg)
                self.assertTrue(dlg.secret_entry.cget("show"))
                for bad in ("0", "65536", "-1", "1.2", "abc"):
                    dlg.port_var.set(bad)
                    dlg._save()
                    self.assertTrue(dlg.winfo_exists())
                    self.assertTrue(dlg.err_lbl.cget("text"))
            finally:
                dlg.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
