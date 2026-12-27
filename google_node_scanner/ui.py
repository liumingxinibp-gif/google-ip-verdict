"""CustomTkinter 图形界面。"""
from datetime import datetime
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk

from . import APP_NAME, __version__
from .clash import Config, config_signature, find_clash_config, find_core
from .controller import LiveController
from .engine import ScanEngine
from .probe import DIRECT_NODE, ERROR_LABELS, RES_LABEL, probe_api, probe_google, probe_login
from .proxy_port import find_working_port
from .settings import DEFAULT_SETTINGS, load_settings, save_settings

from .design_tokens import (
    C_ACCENT, C_ACCENT_HOVER, C_BG, C_BORDER, C_CARD, C_DANGER, C_DIVIDER, C_FOCUS,
    C_GHOST, C_GHOST_HOVER, C_HEADER, C_INPUT, C_INPUT_BORDER, C_MUTED,
    C_ON_ACCENT, C_ON_TONAL, C_PRIMARY, C_TEXT, C_TONAL, IS_MAC,
    IS_WIN, LABEL_TO_THEME, STATUS_BG, STATUS_FG, THEME_LABEL, THEME_TO_MODE,
    button_style, font, icon, segment_style, style_tree,
)
from .results import export_csv, summarize_results, visible_results


FILTERS = ("全部", "可用", "送中", "限流", "不通", "其他")
HEADINGS = {"node": "节点名称", "verdict": "Google 判定", "ms": "耗时",
            "detail": "响应说明", "api": "Gemini HTTP"}
MOD = "Command" if IS_MAC else "Control"


def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def apply_window_icon(win):
    """设置窗口 / Dock 图标：Windows 用 .ico，macOS 用 .png（iconbitmap 在 macOS 上不可靠）。"""
    if IS_MAC:
        p = resource_path("assets", "icon.png")
        if os.path.isfile(p):
            try:
                img = tk.PhotoImage(file=p)
                win.iconphoto(True, img)
                win._icon_photo_ref = img
            except Exception:
                pass
        return
    try:
        win.iconbitmap(resource_path("assets", "icon.ico"))
    except Exception:
        pass


def truncate(text, n=32):
    text = " ".join(str(text or "").replace("\x00", "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _code(value):
    code = str(value or "")
    return code if code.isascii() and code.isdigit() and len(code) == 3 and 100 <= int(code) < 600 else ""


def _latency(row):
    ms = row.get("ms")
    if isinstance(ms, int) and not isinstance(ms, bool) and ms >= 0:
        return f"{ms:,} ms"
    return "—"


def result_detail(row):
    """Don't display exception bodies, credentials, redirect queries or tracking URLs."""
    state, code = row.get("status"), _code(row.get("code"))
    if state == "clean":
        return "HTTP 200  ·  www.google.com"
    if state == "cn":
        return "重定向至 google.com.hk"
    if state == "captcha":
        return "HTTP 429  ·  请求受限" if code == "429" else "需要验证码"
    if state == "dead":
        err = str(row.get("err") or "")
        if "切换失败" in err:
            return "临时节点切换失败"
        return ERROR_LABELS.get(err, "连接失败")
    return f"HTTP {code}  ·  未识别响应" if code else "未识别响应"


def _label(parent, text="", role="body", color=C_TEXT, **options):
    options.setdefault("height", 22)
    options.setdefault("anchor", "w")
    return ctk.CTkLabel(parent, text=text, font=font(role), text_color=color, **options)


def _button(parent, text, command, glyph=None, kind="ghost", width=90, height=36, **options):
    style = button_style(kind)
    if glyph:
        options["image"] = icon(glyph, 17, style["text_color"])
    style["corner_radius"] = height // 2
    return ctk.CTkButton(parent, text=text, command=command, width=width, height=height,
                         font=font("label" if kind == "primary" else "body"), **style, **options)


def _checkbox(parent, text, variable, command=None):
    return ctk.CTkCheckBox(
        parent, text=text, variable=variable, command=command, font=font("body"),
        text_color=C_TEXT, text_color_disabled=C_MUTED, checkbox_width=18,
        checkbox_height=18, corner_radius=5, border_width=2, fg_color=C_ACCENT,
        checkmark_color=C_ON_ACCENT, hover_color=C_ACCENT_HOVER, border_color=C_INPUT_BORDER,
    )


def _size_to_screen(window, width, height, minimum):
    scale = window._get_window_scaling()
    w = max(1, int(window.winfo_screenwidth() / scale) - 34)
    h = max(1, int(window.winfo_screenheight() / scale) - 96)
    window.minsize(min(w, minimum[0]), min(h, minimum[1]))
    window.geometry(f"{min(width, w)}x{min(height, h)}")


def _demo_rows():
    examples = [
        ("东京 · 01", "clean", 68, 200), ("新加坡 · 01", "clean", 87, 200),
        ("首尔 · 02", "cn", 96, 200), ("洛杉矶 · 03", "captcha", 165, 429),
        ("法兰克福 · 01", "clean", 212, 200), ("伦敦 · 02", "dead", 3000, 0),
        ("悉尼 · 04", "other", 154, 503), ("大阪 · 02", "clean", 71, 200),
        ("西雅图 · 01", "clean", 136, 200), ("新加坡 · 03", "cn", 88, 200),
        ("多伦多 · 02", "clean", 174, 200), ("阿姆斯特丹 · 01", "clean", 206, 200),
    ]
    return [dict(node=node, status=state, ms=ms, code=code, err="Timeout" if not code else "")
            for node, state, ms, code in examples]


class App(ctk.CTk):
    """All GUI writes happen on the main thread. Workers enqueue versioned observations."""

    def __init__(self, *, offline=False, preview=False):
        super().__init__()
        self.preview = bool(preview)
        self.offline = bool(offline or preview)
        self.settings = dict(DEFAULT_SETTINGS) if self.offline else load_settings()
        ctk.set_appearance_mode(THEME_TO_MODE.get(self.settings.get("theme"), "system"))
        self.title(f"{APP_NAME} {__version__}" + (" · 离线演示" if preview else ""))
        _size_to_screen(self, 1100, 790, (822, 608))
        self.configure(fg_color=C_BG)
        apply_window_icon(self)
        self.q = queue.Queue()
        self.results = {}
        self.order = []
        self._sort_key = None
        self._descending = False
        self._scan_id = self._refresh_id = 0
        self._expected = set()
        self._closing = self._stopped = self.scanning = self._refreshing = self._switching = False
        self._cancel = threading.Event()
        self._closed = threading.Event()
        self._pending_search = None
        self._tray = None
        self._run_status = ""
        self._config_issue = ""
        self._config_epoch = 0
        self._results_epoch = -1
        self._watch_tick = self.total = self.done_count = 0
        self.engine = self.cfg = self.core = self.ctrl = None
        self.config_path = self._cfg_sig = self.port = None
        self.port_only = False
        self.filter_var = tk.StringVar(self, "全部")
        self.search_var = tk.StringVar(self, "")
        self.status_var = tk.StringVar(self, "就绪")
        self.auto_var = tk.BooleanVar(self, bool(self.settings.get("auto_switch", False)))
        self.api_var = tk.BooleanVar(self, bool(self.settings.get("check_api", False)))
        self._build()
        self.apply_settings(first=True)
        self._bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)
        if IS_WIN and (not self.offline or self.preview):
            self.after_idle(self._attach_win_tray)
        if self.preview:
            self._demo_load()

    def _build(self):
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=22, pady=(16, 14))
        try:
            from PIL import Image
            with Image.open(resource_path("assets", "icon.png")) as source:
                self._icon_ref = ctk.CTkImage(light_image=source.convert("RGBA"), size=(38, 38))
        except OSError:
            self._icon_ref = icon("node", 36, C_ACCENT)
        _label(header, image=self._icon_ref).pack(side="left", padx=(0, 11))
        _label(header, "节点工作台", "title").pack(side="left")
        self.mode_label = _label(header, "", "caption", C_ON_TONAL, fg_color=C_TONAL,
                                 height=26, corner_radius=6, width=92, anchor="center")
        self.mode_label.pack(side="left", padx=12)
        self.settings_btn = _button(header, "设置", self._open_settings, "settings", "tonal", 90)
        self.theme_btn = _button(header, "深色", self._toggle_theme, "theme", width=84)
        self.donate_btn = _button(header, "支持作者", self._open_donate, "heart", "text", 104)
        for btn in (self.settings_btn, self.theme_btn, self.donate_btn):
            btn.pack(side="right", padx=(6, 0))

        self._build_overview()
        self._build_controls()
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=24, pady=(5, 9))
        _label(footer, f"v{__version__}", "small", C_MUTED).pack(side="right")
        _label(footer, "", "caption", C_MUTED, width=1, textvariable=self.status_var).pack(
            side="left", fill="x", expand=True, padx=(0, 12))
        self._build_results()

    def _build_overview(self):
        panel = ctk.CTkFrame(self, fg_color=C_CARD, corner_radius=8, border_width=1, border_color=C_BORDER)
        panel.pack(fill="x", padx=20)
        for col, weight in enumerate((25, 33, 42)):
            panel.grid_columnconfigure(col*2, weight=weight, uniform="col")
        for j in (1, 3):
            ctk.CTkFrame(panel, width=1, height=1, corner_radius=0, fg_color=C_DIVIDER).grid(
                row=0, column=j, sticky="ns", pady=20)
        parts = []
        for n, (name, glyph) in enumerate((("本地端口", "port"), ("当前节点", "node"),
                                           ("Google 响应", "activity"))):
            box = ctk.CTkFrame(panel, fg_color="transparent")
            box.grid(row=0, column=n*2, sticky="nsew", padx=18, pady=(14, 15))
            line = ctk.CTkFrame(box, fg_color="transparent", height=28)
            line.pack(fill="x")
            _label(line, "  " + name, "label", C_MUTED, image=icon(glyph, 17, C_PRIMARY),
                   compound="left", height=28).pack(side="left")
            parts.append(box)
        port, node, verdict = parts
        self.refresh_btn = _button(line, "检测出口", self._refresh_current_async,
                                   "refresh", "text", 94, 28)
        self.refresh_btn.pack(side="right")
        self.port_lbl = _label(port, "自动", "value", height=36, width=1)
        self.node_lbl = _label(node, "尚未检测", "value", height=36, width=1)
        for lbl in (self.port_lbl, self.node_lbl):
            lbl.pack(fill="x", pady=(3, 2))
        self.port_sub = _label(port, "", "caption", C_MUTED, width=1)
        self.node_sub = _label(node, "", "caption", C_MUTED, width=1)
        self.port_sub.pack(fill="x")
        self.node_sub.pack(fill="x")
        row = ctk.CTkFrame(verdict, fg_color="transparent")
        row.pack(fill="x", pady=(6, 5))
        self.badge = _label(row, "待检测", "label", C_MUTED, fg_color=C_GHOST, corner_radius=6,
                            width=78, height=30, anchor="center")
        self.badge.pack(side="left")
        self.cur_ms = _label(row, "", "label")
        self.cur_ms.pack(side="left", padx=(10, 6))
        self.cur_sub = _label(row, "", "caption", C_MUTED, width=1)
        self.cur_sub.pack(side="left", fill="x", expand=True)
        self.direct_sub = _label(verdict, "", "caption", C_MUTED, width=1)
        self.direct_sub.pack(fill="x")

    def _build_controls(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=22, pady=(14, 11))
        self.btn_scan = _button(bar, "开始扫描", self._start_scan, "play", "primary", 132, 42)
        self.btn_scan.pack(side="left")
        self.btn_stop = _button(bar, "停止", self._stop_scan, "stop", "danger", 86, 42,
                                state="disabled")
        self.auto_cb = _checkbox(bar, "必要时自动切换", self.auto_var, self._options_changed)
        self.api_cb = _checkbox(bar, "检测 Gemini 连通性", self.api_var, self._options_changed)
        self.auto_cb.pack(side="left", padx=(20, 12))
        self.api_cb.pack(side="left")
        self.prog_lbl = _label(bar, "准备就绪", "caption", C_MUTED, anchor="e", width=1)
        self.prog_lbl.pack(side="right", padx=(10, 2), fill="x", expand=True)
        self.progress = ctk.CTkProgressBar(self, height=4, corner_radius=2,
                                           progress_color=C_ACCENT, fg_color=C_DIVIDER)
        self.progress.pack(fill="x", padx=23, pady=(0, 11))
        self.progress.set(0)

    def _build_results(self):
        panel = ctk.CTkFrame(self, fg_color=C_CARD, corner_radius=8, border_width=1, border_color=C_BORDER)
        panel.pack(fill="both", expand=True, padx=20)
        tools = ctk.CTkFrame(panel, fg_color="transparent")
        tools.pack(fill="x", padx=17, pady=(14, 10))
        _label(tools, "扫描结果", "section").pack(side="left")
        self.summary_lbl = _label(tools, "", "caption", C_MUTED, width=1)
        self.btn_export = _button(tools, "导出 CSV", self._export_csv, "export", "tonal", 112,
                                  state="disabled")
        self.btn_export.pack(side="right")
        self.summary_lbl.pack(side="left", padx=(14, 10), fill="x", expand=True)

        filters = ctk.CTkFrame(panel, fg_color="transparent")
        filters.pack(fill="x", padx=17, pady=(0, 13))
        self.filter_seg = ctk.CTkSegmentedButton(
            filters, values=list(FILTERS), variable=self.filter_var, font=font("body"),
            command=lambda _value: self._refresh_table(), height=36, width=364,
            **segment_style())
        self.filter_seg.pack(side="left")
        search = ctk.CTkFrame(filters, width=262, height=36, fg_color=C_HEADER, corner_radius=7)
        search.pack(side="right")
        search.pack_propagate(False)
        _label(search, image=icon("search", 17, C_MUTED)).pack(side="left", padx=(13, 6))
        self.clear_btn = _button(search, "", self._clear_query, "clear", "text", 28, 28)
        self.search_entry = ctk.CTkEntry(
            search, textvariable=self.search_var, height=30, width=1, fg_color=C_HEADER,
            text_color=C_TEXT, border_width=0, corner_radius=0, font=font("body"))
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 9))
        hint = "搜索节点名称    " + ("⌘ F" if IS_MAC else "Ctrl+F")
        self._hint = _label(search, hint, "caption", C_MUTED, fg_color=C_HEADER)
        self._hint.bind("<Button-1>", lambda _e: self._focus_search())
        self._hint.place(x=39, rely=.5, anchor="w")
        self._search_focus = False
        self.search_entry.bind("<FocusIn>", lambda _e: self._focus_changed(True, search))
        self.search_entry.bind("<FocusOut>", lambda _e: self._focus_changed(False, search))
        self.search_var.trace_add("write", self._search_changed)

        actions = ctk.CTkFrame(panel, fg_color="transparent")
        actions.pack(side="bottom", fill="x", padx=16, pady=9)
        self.switch_btn = _button(actions, "切换节点", self._switch_selected, "node", "tonal",
                                  110, 34, state="disabled")
        self.copy_btn = _button(actions, "复制名称", self._copy_selected, "copy", "ghost",
                                108, 34, state="disabled")
        self.switch_btn.pack(side="right")
        self.copy_btn.pack(side="right", padx=(6, 8))
        self.count_lbl = _label(actions, "", "caption", C_MUTED, width=1)
        self.count_lbl.pack(side="left", fill="x", expand=True)
        ctk.CTkFrame(panel, height=1, fg_color=C_DIVIDER, corner_radius=0).pack(
            side="bottom", fill="x", padx=15)

        table = ctk.CTkFrame(panel, fg_color=C_CARD, corner_radius=0)
        table.pack(fill="both", expand=True, padx=13)
        self.tree = ttk.Treeview(table, columns=tuple(HEADINGS), show="headings",
                                 selectmode="browse", height=1)
        for col, (width, minimum, anchor) in zip(HEADINGS, (
            (275, 130, "w"), (114, 98, "center"), (103, 88, "center"),
            (235, 145, "w"), (115, 108, "center")
        )):
            scale = self._get_window_scaling()
            self.tree.column(col, width=int(width*scale), minwidth=int(minimum*scale),
                             anchor=anchor, stretch=col in ("node", "detail"))
            self.tree.heading(col, anchor=anchor, command=lambda c=col: self._sort_by(c))
        self._update_headings()
        vs = ctk.CTkScrollbar(table, orientation="vertical", command=self.tree.yview,
                              width=13, fg_color=C_CARD, button_color=C_INPUT_BORDER,
                              button_hover_color=C_MUTED)
        self.tree.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<<TreeviewSelect>>", self._selection_changed)
        self.tree.bind("<Return>", self._switch_selected)
        self.tree.bind(f"<{MOD}-c>", self._copy_selected)

        self.empty = ctk.CTkFrame(table, corner_radius=0, fg_color=C_CARD)
        self.empty_art = _label(self.empty, image=icon("empty", 76), height=76)
        self.empty_title = _label(self.empty, "", "section", anchor="center")
        self.empty_title.pack(pady=(2, 4))
        self.empty_lbl = _label(self.empty, "", "body", C_MUTED, anchor="center")
        self.empty_lbl.pack()
        table.bind("<Configure>", self._fit_empty)

    def _fit_empty(self, event):
        height = event.height / self._get_window_scaling()
        if height > 192 and not self.empty_art.winfo_manager():
            self.empty_art.pack(before=self.empty_title, pady=(0, 4))
        elif height <= 192:
            self.empty_art.pack_forget()

    def _bind_shortcuts(self):
        self.bind(f"<{MOD}-f>", self._focus_search)
        self.bind(f"<{MOD}-e>", self._export_csv)
        self.bind("<Escape>", self._clear_filters)
        self.bind("<F5>", lambda _e: self._refresh_current_async())

    def _focus_search(self, _event=None):
        self.search_entry.focus_set()
        self.search_entry.select_range(0, "end")
        return "break"

    def _focus_changed(self, active, frame):
        self._search_focus = active
        frame.configure(border_color=C_FOCUS, border_width=1 if active else 0)
        self._update_hint()

    def _update_hint(self):
        if self.search_var.get() or self._search_focus:
            self._hint.place_forget()
        else:
            self._hint.place(x=39, rely=.5, anchor="w")
        if self.search_var.get():
            self.clear_btn.pack(side="right", before=self.search_entry, padx=(0, 4))
        else:
            self.clear_btn.pack_forget()

    def _search_changed(self, *_args):
        self._update_hint()
        if self._pending_search is not None:
            self.after_cancel(self._pending_search)
        self._pending_search = self.after(75, self._refresh_table)

    def _clear_query(self):
        self.search_var.set("")
        self.search_entry.focus_set()

    def _clear_filters(self, _event=None):
        self.filter_var.set("全部")
        self.search_var.set("")
        self._refresh_table()
        return "break"

    # ---------- theming ----------
    def _is_dark(self):
        return ctk.get_appearance_mode().lower() == "dark"

    def _apply_titlebar(self):
        if not IS_WIN:
            return
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            val = ctypes.c_int(1 if self._is_dark() else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def _style_tree(self):
        style_tree(self.tree)
        self.theme_btn.configure(text="浅色" if self._is_dark() else "深色")
        self._style_sig = (self._is_dark(), self._get_window_scaling())
        self.after(20, self._apply_titlebar)

    def _toggle_theme(self):
        self.settings["theme"] = "light" if self._is_dark() else "dark"
        ctk.set_appearance_mode(self.settings["theme"])
        self._style_tree()
        self._save_preferences()

    def _save_preferences(self):
        self.settings.update(auto_switch=bool(self.auto_var.get()), check_api=bool(self.api_var.get()))
        if not self.offline and save_settings(self.settings) is False:
            self.status_var.set("保存设置失败。")

    def _options_changed(self):
        if self.auto_var.get() and not self.settings.get("auto_switch"):
            self.status_var.set("自动切换已开启 · 本次运行")
        elif self.api_var.get() and not self.settings.get("check_api"):
            self.status_var.set("Gemini HTTP 检测已开启")
        self._save_preferences()

    def apply_settings(self, first=False):
        if not first and not self.offline:
            self.settings = load_settings()
        self.auto_var.set(bool(self.settings.get("auto_switch", False)))
        self.api_var.set(bool(self.settings.get("check_api", False)))
        ctk.set_appearance_mode(THEME_TO_MODE.get(self.settings.get("theme"), "system"))
        self._style_tree()
        self._config_epoch += 1
        self._refresh_id += 1
        if not self.offline:
            self._reload_config(force=True)
        self._reset_overview()
        self._update_controls()
        self._refresh_table()
        if self.offline:
            self.status_var.set("离线演示 · 示例数据" if self.preview
                                else "离线测试")
        elif not first and not self._config_issue:
            self.status_var.set("已应用设置。请重新检测当前出口。")
        elif not self._config_issue:
            self.status_var.set("就绪")

    def _config_signature(self):
        manual = self.settings.get("config_path", "").strip()
        return config_signature(manual, self.cfg.dependencies if self.cfg else ())

    def _snapshot_current(self):
        # Some clients replace contents without changing file length or mtime.
        return (self._config_signature() == self._cfg_sig
                and (not self.config_path or (self.cfg and self.cfg.unchanged(self.config_path))))

    def _reload_config(self, force=False):
        """Load local metadata without contacting a controller or probing any port."""
        if self.offline:
            return False
        manual = self.settings.get("config_path", "").strip()
        core = self.settings.get("core_path", "").strip() or find_core()
        core = core if core and os.path.isfile(core) else None
        changed = core != self.core or not self._snapshot_current()
        if not force and not changed:
            return False
        self.core = core
        self.config_path = manual or find_clash_config()
        self.cfg = None
        self._config_issue = ""
        if self.config_path:
            try:
                self.cfg = Config.read(self.config_path)
                self._config_issue = self.cfg.issue
                if self.cfg.nodes and not core:
                    self._config_issue = "未找到 mihomo 内核，请在设置中指定内核。"
            except Exception:
                self._config_issue = "无法读取 Clash 配置，请检查文件或恢复自动检测。"
        self._cfg_sig = self._config_signature()
        self.ctrl = LiveController(self.cfg, self.settings.get("controller", "").strip(),
                                   self.settings.get("controller_secret", ""))
        self._config_epoch += 1
        self._refresh_id += 1
        if changed and (self.total or self.results):
            self.results.clear()
            self.order.clear()
            self.total = self.done_count = 0
            self._run_status = ""
            self._update_progress()
            self._refresh_table()
        if self._config_issue:
            self.status_var.set(self._config_issue)
        return True

    def _check_config_change(self):
        if self.offline or self._busy() or self._cfg_sig is None or self._config_signature() == self._cfg_sig:
            return
        if self._reload_config(force=True):
            self._reset_overview()
            self._update_controls()
            self._refresh_table()
            if not self._config_issue:
                self.status_var.set("配置已更新，请重新扫描。")

    def _manual_port(self):
        raw = str(self.settings.get("port") or "").strip()
        if raw.isascii() and raw.isdigit() and len(raw) <= 5 and 0 < int(raw) <= 65535:
            return int(raw)
        return None

    def _batch_available(self):
        return bool(self.preview or (self.cfg and self.cfg.nodes and self.core))

    def _reset_overview(self):
        manual = self._manual_port()
        self.port = manual or (self.cfg.port if self.cfg else None)
        batch = self._batch_available()
        self.mode_label.configure(text="离线演示" if self.preview else
                                  "多节点模式" if batch else "端口模式")
        self.port_lbl.configure(text=str(self.port or "自动识别"))
        self.port_sub.configure(text="手动设置" if manual else
                                "Clash 配置" if self.port else "检测时查找本地代理")
        self.node_lbl.configure(text="尚未检测")
        self.node_sub.configure(text=f"配置中有 {len(self.cfg.nodes)} 个节点" if batch and self.cfg
                                else "仅检测当前代理出口")
        self.badge.configure(text="待检测", fg_color=C_GHOST, text_color=C_MUTED)
        self.cur_ms.configure(text="")
        self.cur_sub.configure(text="")
        self.direct_sub.configure(text="检测出口会同时对比直连", text_color=C_MUTED)

    def _busy(self):
        return self.scanning or self._refreshing or self._switching

    def _update_controls(self):
        busy = self._busy()
        enabled = "disabled" if busy else "normal"
        self.settings_btn.configure(state=enabled)
        self.refresh_btn.configure(state=enabled)
        self.api_cb.configure(state=enabled)
        self.auto_cb.configure(state=enabled if self._batch_available() else "disabled")
        if self.scanning:
            self.btn_scan.pack_forget()
            self.btn_stop.pack(before=self.auto_cb, side="left")
            self.btn_stop.configure(state="disabled" if self._stopped else "normal",
                                    text="正在停止" if self._stopped else "停止扫描", width=132)
        else:
            self.btn_stop.pack_forget()
            self.btn_stop.configure(state="disabled")
            self.btn_scan.pack(before=self.auto_cb, side="left")
            self.btn_scan.configure(state=enabled, text="重新扫描" if self.done_count else "开始扫描")
        self._selection_changed()

    def _resolve_port(self, cancel):
        port = self._manual_port()
        if port:
            return port, "手动设置", None

        def check(p, timeout):
            if self._closed.is_set() or cancel.is_set():
                return None
            return probe_google(p, timeout=timeout)

        return find_working_port(self.cfg, probe=check)

    def _refresh_current_async(self):
        if self._busy() or self._closing:
            return
        if self.offline:
            if self.preview:
                self._demo_overview()
                self.status_var.set("离线演示 · 已刷新模拟出口，不访问真实服务。")
            return
        if self._reload_config():
            self._reset_overview()
        self._refresh_id += 1
        self._refreshing = True
        self._update_controls()
        self.badge.configure(text="检测中", fg_color=C_GHOST, text_color=C_MUTED)
        self.node_lbl.configure(text="检测中…")
        self.cur_ms.configure(text="")
        self.cur_sub.configure(text="")
        self.direct_sub.configure(text="正在对比代理和直连…", text_color=C_MUTED)
        self.status_var.set("正在检测代理出口和直连…")
        threading.Thread(target=self._current_thread,
                         args=(self._refresh_id, self.api_var.get()), daemon=True).start()

    def _current_thread(self, token, api):
        try:
            port, source, row = self._resolve_port(self._closed)
            if self._closed.is_set():
                return
            self.q.put(("port", token, port, source))
            node = backend = ""
            if self.ctrl:
                try:
                    node = self.ctrl.current_node() or ""
                    backend = self.ctrl.backend_name if self.ctrl.backend else ""
                except Exception:
                    pass
            if self._closed.is_set():
                return
            if port:
                row = row or probe_google(port, timeout=12)
                if api and not self._closed.is_set():
                    row["api"] = probe_api(port, timeout=5)
            self.q.put(("current", token, node, backend, row))
            if self._closed.is_set():
                return
            direct = probe_google(None, timeout=12)
            if api and direct.get("status") == "clean" and not self._closed.is_set():
                direct["api"] = probe_api(None, timeout=4)
                if not self._closed.is_set():
                    direct["login"] = probe_login(None, timeout=4)
            self.q.put(("direct", token, direct))
            self.q.put(("refresh_done", token, bool(port and row and row.get("status") != "dead"),
                        result_detail(row) if row and row.get("status") == "dead" else ""))
        except Exception:
            self.q.put(("refresh_done", token, None))

    def _show_port(self, port, source):
        self.port = port
        self.port_lbl.configure(text=str(port) if port else "未识别")
        self.port_sub.configure(text=truncate(source, 22) if port else "可在设置中手动填写")

    def _render_current(self, row):
        if not row:
            self.badge.configure(text="未检测", fg_color=C_GHOST, text_color=C_MUTED)
            self.cur_ms.configure(text="")
            self.cur_sub.configure(text="未找到可用端口")
            return
        state = row.get("status", "other")
        self.badge.configure(text=RES_LABEL.get(state, "其他"), fg_color=STATUS_BG.get(state, C_GHOST),
                             text_color=STATUS_FG.get(state, C_MUTED))
        self.cur_ms.configure(text=_latency(row))
        api = row.get("api")
        self.cur_sub.configure(text=("Gemini " + (_code(api) or "无响应")) if api and state != "dead" else result_detail(row))

    def _render_direct(self, row):
        st = row.get("status", "other")
        parts = ["直连：" + RES_LABEL.get(st, "其他"), _latency(row)]
        if row.get("api"):
            parts.append("Gemini " + (_code(row["api"]) or "无响应"))
        if row.get("login"):
            parts.append("登录端点" + ("有响应" if row["login"] == "ok" else "不可达"))
        self.direct_sub.configure(text=" · ".join(parts), text_color=C_MUTED)

    # A scan cannot overlap a refresh or a switch. A late worker may still finish
    # after cancellation; it belongs to an earlier ID and has no authority.
    def _start_scan(self):
        if self._busy() or self._closing:
            return
        if self.offline:
            if self.preview:
                self._demo_start()
            return
        if self._reload_config():
            self._reset_overview()
        self._save_preferences()
        self.port_only = not self._batch_available()
        if self.port_only:
            self._begin_scan(["当前代理出口"])
            self.status_var.set(self._config_issue or "端口模式 · 只检测当前代理出口，不切换节点。")
            threading.Thread(target=self._port_scan_thread, daemon=True,
                             args=(self._scan_id, self.api_var.get(), self._cancel)).start()
            return
        nodes = list(dict.fromkeys([DIRECT_NODE, *[name for name in self.cfg.nodes if name]]))
        self._begin_scan(nodes)
        self.status_var.set("正在检测节点和直连…")
        workers = int(self.settings.get("workers", 4) or 4)
        n = max(1, min(workers, len(nodes) // 8, 6))
        try:
            self.engine = ScanEngine(self.cfg, self.core, nodes, check_api=self.api_var.get(), workers=n)
            # A close signals cancellation; keep Python alive until worker cleanup returns.
            threading.Thread(target=self._scan_thread, args=(self._scan_id, self.engine), daemon=False).start()
        except Exception:
            self._handle(("done", ["init"], self._scan_id))

    def _begin_scan(self, nodes):
        self._scan_id += 1
        self._cancel = threading.Event()
        self._stopped = False
        self.engine = None
        self.scanning = True
        self._expected = set(nodes)
        self.results.clear()
        self.order.clear()
        self._results_epoch = self._config_epoch
        self.done_count = 0
        self.total = len(self._expected)
        self._run_status = "扫描中"
        self._update_controls()
        self._clear_filters()
        self._update_progress()

    def _port_scan_thread(self, scan_id, api, cancel):
        failed = []
        try:
            port, source, row = self._resolve_port(cancel)
            if cancel.is_set() or self._closed.is_set():
                return
            self.q.put(("scan_port", scan_id, port, source))
            if not port and not row:
                failed.append("port")
                return
            row = row or probe_google(port, timeout=12)
            if port and api and not cancel.is_set() and not self._closed.is_set():
                row["api"] = probe_api(port, timeout=5)
            if row.get("status") == "dead":
                failed.append("probe")
            row["node"] = "当前代理出口"
            self.q.put(("result", row, scan_id))
        except Exception:
            failed.append("probe")
        finally:
            self.q.put(("done", failed, scan_id))

    def _scan_thread(self, scan_id, engine):
        try:
            errors = engine.run(lambda row: self.q.put(("result", row, scan_id)))
        except Exception:
            errors = ["engine"]
        self.q.put(("done", errors, scan_id))

    def _stop_scan(self):
        if not self.scanning or self._stopped:
            return
        self._stopped = True
        self._cancel.set()
        if self.engine:
            self.engine.stop_event.set()
        self._run_status = "正在停止"
        self._update_progress()
        self._update_controls()
        self.status_var.set("正在停止，等待当前请求结束…")
        if self.preview:
            self._handle(("done", [], self._scan_id))

    def _poll(self):
        if self._closing:
            return
        dirty = False
        try:
            for _ in range(128):
                try:
                    message = self.q.get_nowait()
                except queue.Empty:
                    break
                dirty |= bool(self._handle(message, defer=True))
            if dirty:
                self._update_progress()
                self._refresh_table()
            self._watch_tick += 1
            if self._watch_tick % 15 == 0:
                self._check_config_change()
            if self._style_sig != (self._is_dark(), self._get_window_scaling()):
                self._style_tree()
        except Exception:
            self.status_var.set("更新界面时出错，请停止任务并重试。")
        finally:
            if not self._closing:
                self.after(90, self._poll)

    def _handle(self, msg, defer=False):
        kind = msg[0]
        if kind in ("result", "done"):
            if not self.scanning or (len(msg) > 2 and msg[2] != self._scan_id):
                return
            if kind == "done":
                self._finish_scan(msg[1] if len(msg) > 1 else [])
                return
            if self._stopped:
                return
            row = msg[1]
            node = row.get("node")
            if node not in self._expected or node in self.results:
                return
            self.results[node] = row
            self.order.append(node)
            self.done_count = len(self.order)
            if self.port_only:
                self._render_current(row)
                self.node_lbl.configure(text=f"本地端口 {self.port}" if self.port else "当前出口")
                self.direct_sub.configure(text="本次只测代理出口，未测直连")
            if not defer:
                self._update_progress()
                self._refresh_table()
            return True
        if kind == "scan_port":
            if self.scanning and msg[1] == self._scan_id and not self._stopped:
                self._show_port(*msg[2:4])
            return
        if kind == "switch_done":
            self._switching = False
            self._update_controls()
            self.status_var.set(msg[1])
            if msg[2]:
                self.node_lbl.configure(text=truncate(msg[2], 30))
                self.node_sub.configure(text="已请求切换 · 可检测出口复核")
                self.badge.configure(text="待复核", fg_color=C_GHOST, text_color=C_MUTED)
                self.cur_ms.configure(text="")
                self.cur_sub.configure(text="")
            return
        if len(msg) < 2 or msg[1] != self._refresh_id or not self._refreshing:
            return
        if kind == "current":
            _, _, node, backend, row = msg
            self.node_lbl.configure(text=truncate(node, 28) or ("当前代理出口" if self.port else "未连接"))
            self.node_sub.configure(text=("控制接口：" + truncate(backend, 26)) if backend else "未连接控制接口")
            self._render_current(row)
        elif kind == "port":
            self._show_port(*msg[2:4])
        elif kind == "direct":
            self._render_direct(msg[2])
        elif kind == "refresh_done":
            self._refreshing = False
            self._update_controls()
            if msg[2] is None:
                self._reset_overview()
                self.status_var.set("出口检测未完成，请检查代理设置。")
            elif msg[2]:
                self.status_var.set("出口检测完成。")
            elif len(msg) > 3 and msg[3]:
                self.status_var.set("代理出口检测失败 · " + msg[3])
            else:
                self.status_var.set("没有识别到可用的本地代理，请检查代理软件或填写端口。")

    def _finish_scan(self, errors):
        self.scanning = False
        self.engine = None
        complete = self.done_count == self.total and self.total > 0 and not errors
        if self._stopped:
            self._run_status = "已停止"
            status = f"已停止 · 保留 {self.done_count} 条结果"
        elif not complete:
            self._run_status = "部分完成" if self.done_count else "未完成"
            status = ("没有找到可用的本地代理，请启动代理软件或手动填写端口。" if self.port_only
                      else "扫描部分完成，已保留结果。请检查配置和内核。")
        else:
            self._run_status = "扫描完成"
            status = ("当前代理出口检测完成。" if self.port_only else
                      "扫描完成。选中节点后可复制名称或确认切换。")
        if not self.offline and not self._stopped and self._config_issue and (self.port_only or complete):
            status = self._config_issue + (" 仅测当前端口。" if self.port_only and complete else
                                           " 未找到可用代理。" if self.port_only else "")
        if self.port_only and not self._stopped and not complete and self.results:
            status = "代理出口检测失败 · " + result_detail(next(iter(self.results.values())))
        if self.preview:
            status = "离线演示 · 示例结果" if not self._stopped else status
        self.status_var.set(status)
        self._update_controls()
        self._update_progress()
        self._refresh_table()
        if complete and not self._stopped and not self.port_only and not self.offline and not self._config_issue:
            self._maybe_autoswitch()

    def _update_progress(self):
        self.progress.set(self.done_count / max(self.total, 1))
        self.prog_lbl.configure(text=f"{self._run_status}   {self.done_count} / {self.total}")

    # ---------- locally filtered, ordered and exportable view ----------
    def _visible_results(self):
        return visible_results(self.results, self.search_var.get(), self.filter_var.get(),
                               self._sort_key, self._descending, detail_key=result_detail)

    def _sort_by(self, key):
        if key == "status":
            key = "verdict"
        if key not in HEADINGS:
            return
        self._descending = not self._descending if key == self._sort_key else False
        self._sort_key = key
        self._update_headings()
        self._refresh_table()

    def _update_headings(self):
        for key, title in HEADINGS.items():
            arrow = ("  ↓" if self._descending else "  ↑") if key == self._sort_key else ""
            self.tree.heading(key, text=title + arrow)

    def _refresh_table(self):
        if self._pending_search is not None:
            self.after_cancel(self._pending_search)
            self._pending_search = None
        rows = self._visible_results()
        counts = summarize_results(self.results)
        summary = "    ".join(f"{RES_LABEL[k]} {counts[k]}" for k in RES_LABEL if counts.get(k))
        self.summary_lbl.configure(text=summary)
        self.btn_export.configure(state="normal" if rows else "disabled")
        self.count_lbl.configure(text=f"显示 {len(rows)} / {len(self.results)} 条    ·    点击表头排序" if self.results
                                 else "等候扫描")
        # Use generated item IDs rather than untrusted node names as Tcl identifiers.
        ids = {name: f"r{self._scan_id}_{i}" for i, name in enumerate(self.order)}
        self._row_nodes = {ids[row["node"]]: row["node"] for row in rows}
        old = self.tree.get_children()
        hidden = [iid for iid in old if iid not in self._row_nodes]
        if hidden:
            self.tree.delete(*hidden)
        for iid, row in zip(self._row_nodes, rows):
            if self.tree.exists(iid):
                continue
            state = row.get("status")
            if state not in RES_LABEL:
                state = "other"
            api = row.get("api")
            values = ("  " + truncate(row["node"], 160), "●  " + RES_LABEL[state],
                      _latency(row), "  " + result_detail(row),
                      "无响应" if api == "000" else (_code(api) or "—"))
            self.tree.insert("", "end", iid=iid, values=values, tags=(state,))
        if rows:
            if self.tree.get_children() != tuple(self._row_nodes):
                self.tree.set_children("", *self._row_nodes)
            self.empty.place_forget()
        else:
            if self.results:
                title, hint = "没有匹配的节点", "换个关键词，或按 Esc 清除筛选条件。"
            elif self.scanning:
                title, hint = "正在检测连接", "首条结果返回后会显示在这里。"
            elif self._stopped:
                title, hint = "扫描已停止", "停止前没有收到结果，可以重新扫描。"
            elif self._run_status == "未完成":
                title, hint = "没有收到检测结果", "请检查本地代理端口或配置文件，再重新扫描。"
            elif self._batch_available():
                title, hint = "开始扫描节点", "对比各节点的响应、耗时和直连结果。"
            else:
                title, hint = "检测当前代理出口", "启动本地代理后，点击「开始扫描」。也可在设置里填写端口。"
            self.empty_title.configure(text=title)
            self.empty_lbl.configure(text=hint)
            self.empty.place(relx=.5, rely=.57, anchor="center")
        self._selection_changed()

    def _selected(self):
        selection = self.tree.selection()
        return self._row_nodes.get(selection[0]) if selection else None

    def _selection_changed(self, _event=None):
        node = self._selected()
        self.copy_btn.configure(state="normal" if node else "disabled")
        enabled = (node and node != DIRECT_NODE and not self._busy() and not self.port_only
                   and self._results_epoch == self._config_epoch and self._batch_available())
        self.switch_btn.configure(state="normal" if enabled else "disabled")

    def _copy_selected(self, _event=None):
        node = self._selected()
        if node:
            try:
                self.clipboard_clear()
                self.clipboard_append(node)
                self.status_var.set("节点名称已复制。")
            except tk.TclError:
                self.status_var.set("无法访问剪贴板，请稍后重试。")
        return "break"

    def _export_csv(self, _event=None):
        rows = self._visible_results()
        if not rows:
            self.status_var.set("没有可导出的结果。")
            return "break"
        prefix = "演示数据" if self.preview else "节点检测"
        path = filedialog.asksaveasfilename(
            parent=self, title=f"导出当前显示的 {len(rows)} 条记录（含节点名称）",
            initialfile=f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}.csv",
            defaultextension=".csv", filetypes=[("CSV 文件", "*.csv")],
        )
        if path:
            try:
                count = export_csv(path, rows)
                self.status_var.set(f"已导出 {count} 条记录 · {truncate(os.path.basename(path), 46)}")
            except (OSError, ValueError):
                self.status_var.set("导出失败。请选用可写的 .csv 文件，或关闭正在占用文件的程序。")
        return "break"

    def _on_double_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.selection_set(iid)
            self._switch_selected()

    def _switch_selected(self, _event=None):
        node = self._selected()
        if not node or self._busy():
            return "break"
        if self.offline:
            self.status_var.set("离线演示不修改真实节点。")
        elif self.port_only or node == DIRECT_NODE:
            self.status_var.set("直连或端口检测结果不能用来切换节点。")
        elif self._results_epoch != self._config_epoch or not self._snapshot_current():
            self.status_var.set("配置已更改，请重新扫描再切换节点。")
        elif messagebox.askyesno(
                "确认切换节点", f"将 Clash 当前节点切换为「{truncate(node, 90)}」？",
                parent=self, default=messagebox.NO):
            if self._results_epoch == self._config_epoch and self._snapshot_current():
                self._request_switch(node)
            else:
                self.status_var.set("配置已更改，本次没有切换节点。")
        return "break"

    def _maybe_autoswitch(self):
        if not self.auto_var.get() or self.offline or self._stopped or self.port_only:
            return
        if not self._snapshot_current() or self._results_epoch != self._config_epoch:
            self.status_var.set("配置已更改，取消自动切换。")
            return
        choices = visible_results(self.results, status="clean", sort_by="ms")
        if not choices or choices[0]["node"] == DIRECT_NODE:
            self.status_var.set("未找到可用节点。" if not choices else "直连响应最快，保留原有代理设置。")
            return
        self._request_switch(choices[0]["node"], automatic=True)

    def _request_switch(self, node, automatic=False):
        if self._busy() or self.offline or self._closing:
            return
        self._switching = True
        self._update_controls()
        self.status_var.set("正在连接本地控制接口…")
        threading.Thread(target=self._switch_thread, args=(node, automatic), daemon=True).start()

    def _switch_thread(self, target, automatic):
        try:
            if automatic:
                current = self.ctrl.current_node()
                row = self.results.get(current)
                if not row or row.get("status") == "clean":
                    self.q.put(("switch_done", "当前节点可用或状态未知，保留原有代理设置。", ""))
                    return
            if self._closed.is_set() or not self._snapshot_current():
                self.q.put(("switch_done", "配置已更改，本次没有切换节点。", ""))
                return
            self.ctrl.switch(target)
            self.q.put(("switch_done", "已发送切换请求，请检测出口确认。", target))
        except Exception:
            self.q.put(("switch_done", "切换未确认，请检查 Clash 控制接口和当前节点。", ""))

    # ---------- offline walkthrough ----------
    def _demo_overview(self):
        self._show_port(self._manual_port() or 7897, "演示端口")
        self.node_lbl.configure(text="东京 · 01")
        self.node_sub.configure(text="示例配置 · 12 个节点")
        self._render_current(_demo_rows()[0])
        self._render_direct({"status": "clean", "ms": 126})

    def _demo_load(self):
        self._demo_overview()
        rows = _demo_rows()
        self._begin_scan(row["node"] for row in rows)
        for row in rows:
            self._handle(("result", row, self._scan_id), defer=True)
        self._handle(("done", [], self._scan_id))

    def _demo_start(self):
        rows = _demo_rows()
        self._begin_scan(row["node"] for row in rows)
        self.status_var.set("离线演示 · 正在播放示例数据。")
        for i, row in enumerate(rows, 1):
            if self.api_var.get():
                row["api"] = "000" if row["status"] == "dead" else "404"
            self.after(i * 220, self._handle, ("result", row, self._scan_id))
        self.after((len(rows) + 1) * 220, self._handle, ("done", [], self._scan_id))

    def _open_settings(self):
        if not self._busy():
            SettingsDialog(self)

    def _open_donate(self):
        if not self.offline:
            DonateDialog(self)
        else:
            self.status_var.set("离线模式不展示收款码。")

    def _attach_win_tray(self):
        if self._closing:
            return
        from .tray import WindowsTray
        self._tray = WindowsTray.attach(self, resource_path("assets", "icon.ico"), self._on_close,
                                        f"{APP_NAME} · 双击打开，右键退出")

    def _on_close(self):
        if self._closing:
            return
        self._closing = True
        self._closed.set()
        self._cancel.set()
        if self.engine:
            self.engine.stop_event.set()
        if self._tray is not None:
            self._tray.close()
        self.destroy()


class SettingsDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("设置" + (" · 离线演示" if app.offline else ""))
        _size_to_screen(self, 640, 704, (504, 410))
        self.configure(fg_color=C_BG)
        self.transient(app)
        apply_window_icon(self)
        s = app.settings
        self.port_var = tk.StringVar(self, str(s.get("port") or ""))
        self.config_var = tk.StringVar(self, s.get("config_path", ""))
        self.core_var = tk.StringVar(self, s.get("core_path", ""))
        self.ctrl_var = tk.StringVar(self, s.get("controller", ""))
        self.secret_var = tk.StringVar(self, s.get("controller_secret", ""))
        self.ctrl_var.trace_add("write", lambda *_: self.secret_var.set(""))
        self.workers_var = tk.StringVar(self, str(s.get("workers", 4)))
        self.theme_var = tk.StringVar(self, THEME_LABEL.get(s.get("theme"), "跟随系统"))
        self.auto_var = tk.BooleanVar(self, app.auto_var.get())
        self.api_var = tk.BooleanVar(self, app.api_var.get())
        self._build()
        self.after(150, self._grab)
        self.bind("<Escape>", lambda _e: self.destroy())

    def _grab(self):
        if self.winfo_exists():
            self.lift()
            self.grab_set()

    def _section(self, parent, title):
        wrap = ctk.CTkFrame(parent, fg_color=C_CARD, corner_radius=8, border_width=1, border_color=C_BORDER)
        wrap.pack(fill="x", padx=3, pady=(0, 12))
        _label(wrap, title, "section").pack(anchor="w", padx=16, pady=(12, 8))
        inner = ctk.CTkFrame(wrap, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=(0, 14))
        return inner

    def _entry(self, parent, var, **kw):
        return ctk.CTkEntry(parent, textvariable=var, height=34, corner_radius=8, border_width=1,
                            fg_color=C_INPUT, border_color=C_INPUT_BORDER, text_color=C_TEXT,
                            font=font("body"), **kw)

    def _menu(self, parent, var, choices):
        return ctk.CTkOptionMenu(
            parent, variable=var, values=choices, height=34, corner_radius=8, fg_color=C_GHOST,
            button_color=C_GHOST, button_hover_color=C_GHOST_HOVER, text_color=C_TEXT,
            dropdown_fg_color=C_CARD, dropdown_text_color=C_TEXT, font=font("body"))

    def _build(self):
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=22, pady=(16, 10))
        _label(head, "设置", "title").pack(side="left")
        hint = "演示模式，不写入本机设置" if self.app.offline else "端口、配置和内核留空时自动查找"
        _label(head, hint, "caption", C_MUTED).pack(side="left", padx=(12, 0))
        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=20, pady=(0, 16))
        _button(buttons, "恢复自动检测", self._reset, kind="text", width=112).pack(side="left")
        _button(buttons, "应用" if self.app.offline else "保存并应用", self._save, kind="primary",
                width=114).pack(side="right")
        _button(buttons, "取消", self.destroy, width=78).pack(side="right", padx=(0, 8))
        self.err_lbl = _label(self, "", "caption", C_DANGER)
        self.err_lbl.pack(side="bottom", fill="x", padx=22, pady=(0, 5))
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=(14, 10))

        sec = self._section(scroll, "连接")
        for j in range(2):
            sec.grid_columnconfigure(j, weight=1, uniform="fields")
        _label(sec, "本地 HTTP / SOCKS5 端口", "caption", C_MUTED).grid(row=0, column=0, sticky="w")
        _label(sec, "并发进程", "caption", C_MUTED).grid(row=0, column=1, sticky="w", padx=(12, 0))
        self._entry(sec, self.port_var).grid(row=1, column=0, sticky="ew", pady=(3, 8))
        self._menu(sec, self.workers_var, ["1", "2", "4", "6"]).grid(
            row=1, column=1, sticky="ew", padx=(12, 0), pady=(3, 8))
        for i, (label, var, command) in enumerate([
            ("Clash 配置文件（多节点扫描）", self.config_var, self._browse_config),
            ("mihomo 内核（多节点扫描）", self.core_var, self._browse_core),
        ]):
            _label(sec, label, "caption", C_MUTED).grid(
                row=2 + i*2, column=0, columnspan=2, sticky="w")
            row = ctk.CTkFrame(sec, fg_color="transparent")
            row.grid(row=3 + i*2, column=0, columnspan=2, sticky="ew", pady=(3, 8))
            self._entry(row, var).pack(side="left", fill="x", expand=True)
            _button(row, "浏览", command, width=66, height=34).pack(side="right", padx=(8, 0))
        _label(sec, "控制接口 · 127.0.0.1:9090 或 HTTPS 地址", "caption", C_MUTED).grid(
            row=6, column=0, columnspan=2, sticky="w")
        self._entry(sec, self.ctrl_var).grid(row=7, column=0, columnspan=2, sticky="ew", pady=(3, 8))
        _label(sec, "控制密钥 · 本次运行", "caption", C_MUTED).grid(
            row=8, column=0, columnspan=2, sticky="w")
        self.secret_entry = self._entry(sec, self.secret_var, show="*")
        self.secret_entry.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(3, 0))

        options = self._section(scroll, "扫描与外观")
        _checkbox(options, "完整扫描后，当前节点不可用时自动切换（仅本次运行）",
                  self.auto_var).pack(anchor="w", pady=(0, 6))
        _checkbox(options, "检测 Gemini HTTP 连通性",
                  self.api_var).pack(anchor="w", pady=(0, 9))
        _label(options, "外观主题", "body").pack(side="left")
        self._menu(options, self.theme_var, list(LABEL_TO_THEME)).pack(side="right")

    def _browse_config(self):
        p = filedialog.askopenfilename(parent=self, title="选择 Clash / mihomo 配置文件",
                                       filetypes=[("Clash 配置文件", "*.yaml *.yml *.json"),
                                                  ("所有文件", "*" if IS_MAC else "*.*")])
        if p:
            self.config_var.set(p)

    def _browse_core(self):
        filetypes = [("所有文件", "*")] if IS_MAC else [("可执行文件", "*.exe"), ("所有文件", "*.*")]
        p = filedialog.askopenfilename(parent=self, title="选择 mihomo 内核可执行文件",
                                       filetypes=filetypes)
        if p:
            self.core_var.set(p)

    def _reset(self):
        self.port_var.set("")
        self.config_var.set("")
        self.core_var.set("")
        self.ctrl_var.set("")
        self.secret_var.set("")
        self.workers_var.set("4")
        self.err_lbl.configure(text="")

    def _save(self):
        port = self.port_var.get().strip()
        if port and not (port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535):
            self.err_lbl.configure(text="端口必须是 1–65535 的整数，或留空自动检测。")
            return
        endpoint = self.ctrl_var.get().strip()
        secret = self.secret_var.get().strip()
        if secret and not endpoint:
            self.err_lbl.configure(text="使用手填密钥时，请同时指定控制接口。")
            return
        if endpoint:
            from .controller import _controller_base, _socket_endpoint
            if not (_controller_base(endpoint, explicit=True) or (not IS_WIN and _socket_endpoint(endpoint))):
                self.err_lbl.configure(text="控制接口无效。请使用本地地址，远程连接需要 HTTPS。")
                return
        data = dict(self.app.settings)
        data.update(port=port, config_path=self.config_var.get().strip(),
                    core_path=self.core_var.get().strip(), controller=endpoint,
                    controller_secret=secret, theme=LABEL_TO_THEME.get(self.theme_var.get(), "system"),
                    auto_switch=bool(self.auto_var.get()), check_api=bool(self.api_var.get()),
                    workers=int(self.workers_var.get()))
        if not self.app.offline and save_settings(data) is False:
            self.err_lbl.configure(text="无法保存，请确认本地设置目录可写。")
            return
        self.app.settings = data
        self.app.apply_settings()
        if self.app.preview:
            self.app._demo_overview()
        self.destroy()


class DonateDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("支持作者")
        _size_to_screen(self, 520, 420, (466, 388))
        self.configure(fg_color=C_BG)
        self.transient(app)
        apply_window_icon(self)
        card = ctk.CTkFrame(self, fg_color=C_CARD, corner_radius=8, border_width=1, border_color=C_BORDER)
        card.pack(fill="both", expand=True, padx=16, pady=16)
        _label(card, "支持作者", "title").pack(pady=(19, 8))
        _label(card, "感谢你的支持。",
               "body", C_MUTED).pack(padx=15)
        qrs = ctk.CTkFrame(card, fg_color="transparent")
        qrs.pack(pady=(13, 12))
        for j, (name, asset) in enumerate((("微信支付", "donate_wechat.png"), ("支付宝", "donate_alipay.png"))):
            box = ctk.CTkFrame(qrs, fg_color="transparent")
            box.grid(row=0, column=j, padx=12)
            try:
                from PIL import Image
                with Image.open(resource_path("assets", asset)) as src:
                    raster = src.convert("RGBA")
                img = ctk.CTkImage(light_image=raster, dark_image=raster, size=(174, 174))
                _label(box, image=img, height=174).pack()
            except OSError:
                _label(box, "二维码不可用", "caption", C_MUTED, width=174, height=174,
                       anchor="center").pack()
            _label(box, name, "label").pack(pady=(4, 0))
        _button(card, "关闭", self.destroy, kind="tonal", width=104).pack()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(150, self._grab)

    def _grab(self):
        if self.winfo_exists():
            self.lift()
            self.grab_set()


def run_gui(*, preview=False):
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    app = App(preview=preview)
    app.mainloop()

