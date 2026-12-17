"""Shared desktop design system. Light/dark pairs are ordered as in CTk.

No Tcl interpreter or image is constructed on import. Call font() and icon()
from the GUI thread once the root exists, and restyle ttk on theme/DPI changes.
"""
from __future__ import annotations

import math
import sys
from tkinter import ttk

import customtkinter as ctk
from PIL import Image, ImageDraw

IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
FONT = "PingFang SC" if IS_MAC else "Microsoft YaHei UI" if IS_WIN else "Noto Sans CJK SC"
TECH_FONT = "Menlo" if IS_MAC else "Consolas" if IS_WIN else "DejaVu Sans Mono"
THEME_TO_MODE = {"system": "system", "light": "light", "dark": "dark"}
THEME_LABEL = {"system": "跟随系统", "light": "浅色", "dark": "深色"}
LABEL_TO_THEME = {v: k for k, v in THEME_LABEL.items()}

# Signal Console uses cool neutral instruments and square-edged panels.
# Blue is the only interactive accent. Amber, red and green are status-only.
C_BG = ("#EDF0F3", "#10141A")
C_CARD = ("#FAFBFC", "#191F27")
C_HEADER = ("#E7ECF1", "#232B35")
C_STRIPE = ("#F3F6F8", "#1D242D")
C_BORDER = ("#C9D2DC", "#384451")
C_DIVIDER = ("#D7DFE7", "#323D49")
C_TEXT = ("#18222F", "#EDF2F8")
C_MUTED = ("#505F70", "#BDC9D8")
C_INPUT = ("#FFFFFF", "#1E2731")
C_INPUT_BORDER = ("#657486", "#899DB3")
C_GHOST = ("#E3E9EF", "#293441")
C_GHOST_HOVER = ("#D6DFE8", "#354456")

# The primary fill inverts in dark mode. Always pair with C_ON_ACCENT.
C_PRIMARY = ("#1C55BC", "#91B5FF")
C_ACCENT = C_PRIMARY
C_ACCENT_HOVER = ("#16448F", "#B3CCFF")
C_ON_ACCENT = ("#FFFFFF", "#142548")
C_TONAL = ("#DFE8F8", "#273B59")
C_TONAL_HOVER = ("#D0DDF4", "#354D71")
C_ON_TONAL = ("#173968", "#DBE7FF")
C_FOCUS = C_PRIMARY
C_SELECTION = ("#DBE7FE", "#324B73")
C_SELECTION_TEXT = ("#13294C", "#F0F5FF")
C_DANGER = ("#AD302A", "#FFAFA9")

# A contrasting instrument header, unlike the chrome used for form inputs.
C_TABLE_HEADER = ("#344458", "#293849")
C_TABLE_HEADER_HOVER = ("#405672", "#354965")
C_TABLE_HEADER_TEXT = ("#F4F7FB", "#DAE6F4")
R_PANEL, R_FIELD, R_TAG = 8, 6, 4

# Status colors are paired with explicit labels, never the sole indicator.
STATUS_BG = {
    "clean": ("#E0F3E7", "#183A2B"),
    "cn": ("#FFF0CF", "#483820"),
    "captcha": ("#F8E7E7", "#49272A"),
    "dead": ("#E7ECF1", "#323C48"),
    "other": C_TONAL,
}
STATUS_FG = {
    "clean": ("#19623B", "#95DBA9"),
    "cn": ("#775015", "#F9D18B"),
    "captcha": ("#9F302A", "#FFB3AB"),
    "dead": ("#445467", "#CFD9E4"),
    "other": C_ON_TONAL,
}
# Neutral surface first: labels carry the result, washes are subtle.
STATUS_ROW_BG = {
    "clean": ("#F6FAF7", "#1D2823"),
    "cn": ("#FAF8F3", "#2A261F"),
    "captcha": ("#FAF5F5", "#2C2326"),
    "dead": C_STRIPE,
    "other": C_CARD,
}
STATUS_ROW_FG = {
    "clean": ("#23583D", "#A6DFB6"),
    "cn": ("#6F4D20", "#EDCC97"),
    "captcha": ("#8E342E", "#FAC1BB"),
    "dead": C_MUTED,
    "other": C_ON_TONAL,
}


def pick(color):
    """Resolve a CTk color pair only where native Tk needs a single string."""
    if isinstance(color, (tuple, list)):
        return color[1 if ctk.get_appearance_mode().lower() == "dark" else 0]
    return color


_TYPE = {
    "headline": (25, "bold"),
    "title": (22, "bold"),
    "section": (16, "bold"),
    "value": (18, "bold"),
    "metric": (26, "bold"),
    "body": (13, "normal"),
    "label": (13, "bold"),
    "caption": (12, "normal"),
    "small": (11, "normal"),
}


def font(role="body"):
    size, weight = _TYPE[role]
    return ctk.CTkFont(family=TECH_FONT if role == "metric" else FONT, size=size, weight=weight)


def button_style(kind="primary"):
    """Placement, label and dimensions belong to the calling layout."""
    fill, hover, ink = {
        "primary": (C_ACCENT, C_ACCENT_HOVER, C_ON_ACCENT),
        "tonal": (C_TONAL, C_TONAL_HOVER, C_ON_TONAL),
        "ghost": (C_GHOST, C_GHOST_HOVER, C_TEXT),
        "danger": (STATUS_BG["captcha"], ("#F4D8D7", "#5C383D"), STATUS_FG["captcha"]),
        "text": ("transparent", C_GHOST, C_PRIMARY),
        "outlined": ("transparent", C_GHOST, C_TEXT),
    }[kind]
    return dict(fg_color=fill, hover_color=hover, text_color=ink,
                text_color_disabled=("#D5E3FD", "#30436E") if kind == "primary" else C_MUTED,
                border_color=C_INPUT_BORDER, border_width=1 if kind == "outlined" else 0,
                corner_radius=R_FIELD)


def segment_style():
    # CTkSegmentedButton shares one text color between all segments.
    return dict(fg_color=C_GHOST, selected_color=C_SELECTION,
                selected_hover_color=C_TONAL_HOVER, unselected_color=C_GHOST,
                unselected_hover_color=C_GHOST_HOVER, text_color=C_TEXT,
                text_color_disabled=C_MUTED, border_width=2, corner_radius=R_FIELD)


def _tree_scale(tree):
    # CTk windows track window scaling, not widget scaling. A CTkFrame
    # has the corresponding widget-specific state even on the first draw.
    # When the view is directly attached to a window, ask the tracker.
    getters = (
        lambda: tree.master._get_widget_scaling(),
        lambda: ctk.ScalingTracker.get_widget_scaling(tree),
        lambda: tree.winfo_toplevel()._get_window_scaling(),
    )
    for get in getters:
        try:
            value = float(get())
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if math.isfinite(value) and value > 0:
            return value
    return 1.0


def style_tree(tree, *, compact=False):
    """Style only the results Treeview; preserve content and current selection."""
    style = ttk.Style(master=tree)
    if style.theme_use() != "clam" and "clam" in style.theme_names():
        style.theme_use("clam")
    scale = _tree_scale(tree)

    def px(n):
        return max(1, round(n * scale))

    name = "Results.Treeview"
    bg, ink, head = pick(C_CARD), pick(C_TEXT), pick(C_TABLE_HEADER)
    style.layout(name, [("Treeview.treearea", {"sticky": "nswe"})])
    style.configure(name, background=bg, fieldbackground=bg, foreground=ink,
                    borderwidth=0, relief="flat", rowheight=px(32 if compact else 39),
                    font=(FONT, -px(13)))
    style.map(name, background=[("selected", pick(C_SELECTION))],
              foreground=[("selected", pick(C_SELECTION_TEXT))])
    style.configure(name + ".Heading", background=head, foreground=pick(C_TABLE_HEADER_TEXT),
                    lightcolor=head, darkcolor=head, bordercolor=head, borderwidth=0,
                    font=(FONT, -px(12), "bold"), relief="flat", padding=(px(7), px(9)))
    style.map(name + ".Heading", background=[("active", pick(C_TABLE_HEADER_HOVER))],
              foreground=[("active", pick(C_TABLE_HEADER_TEXT))], relief=[("pressed", "flat")])
    tree.configure(style=name)
    for status, fill in STATUS_ROW_BG.items():
        tree.tag_configure(status, background=pick(fill), foreground=pick(STATUS_ROW_FG[status]))
    for tag, fill in (("even", C_CARD), ("odd", C_STRIPE)):
        tree.tag_configure(tag, background=pick(fill), foreground=ink)
    for orientation in ("Vertical", "Horizontal"):
        bar = orientation + ".TScrollbar"
        thumb = pick(("#9AAABC", "#74869B"))
        style.configure(bar, background=thumb, troughcolor=bg, bordercolor=bg,
                        lightcolor=thumb, darkcolor=thumb, arrowcolor=ink,
                        relief="flat", borderwidth=0, arrowsize=px(12))
        style.map(bar, background=[("active", pick(C_INPUT_BORDER))])


# Local, font-independent symbols. Draw in a 24 dp coordinate system at 4x;
# CTk handles per-monitor scaling and changing the appearance mode at runtime.
def _art(name, size, ink, mode):
    side = max(96, size * 4)
    image = Image.new("RGBA", (side, side))
    pen = ImageDraw.Draw(image)
    unit = side / 24

    def pts(*vals):
        return tuple(round(v * unit) for v in vals)

    def circle(x, y, r, fill=None, outline=None, w=1.9):
        pen.ellipse(pts(x-r, y-r, x+r, y+r), fill=fill, outline=outline, width=round(w*unit))

    def path(*coords, w=1.9, color=ink):
        pen.line(pts(*coords), fill=color, width=round(w*unit), joint="curve")
        for j in (0, len(coords)-2):
            circle(coords[j], coords[j+1], w/2, color)

    def box(x1, y1, x2, y2, r=2, fill=None, outline=None, w=1.9):
        pen.rounded_rectangle(pts(x1, y1, x2, y2), radius=round(r*unit),
                              fill=fill, outline=outline, width=round(w*unit))

    if name == "search":
        circle(10.3, 10.3, 7.5, outline=ink)
        path(15, 15, 21, 21, w=2.2)
    elif name == "settings":
        circle(12, 12, 8.2, outline=ink)
        circle(12, 12, 3.8, outline=ink)
        for n in range(8):
            a = n * math.pi / 4
            x, y = math.cos(a), math.sin(a)
            path(12+7.5*x, 12+7.5*y, 12+9.6*x, 12+9.6*y, w=2.9)
    elif name == "theme":
        circle(12, 12, 9.6, outline=ink)
        pen.pieslice(pts(2.4, 2.4, 21.6, 21.6), 90, 270, fill=ink)
    elif name == "heart":
        outline = []
        for n in range(81):
            a = n*math.pi/40
            outline.extend((12+9.4*math.sin(a)**3,
                            10.6-.57*(13*math.cos(a)-5*math.cos(2*a)-2*math.cos(3*a)-math.cos(4*a))))
        path(*outline)
    elif name == "activity":
        path(2,12,6.5,12,10,4,14,20,17.5,12,22,12)
    elif name == "table":
        box(2, 3.5, 22, 20.5, 2.5, outline=ink)
        path(3.5,9,20.5,9, w=1.6)
        path(3.5,14.5,20.5,14.5, w=1.6)
        path(9,9,9,19, w=1.6)
    elif name == "refresh":
        pen.arc(pts(3,3,21,21), 6, 315, fill=ink, width=round(unit*2))
        path(19.5,3,19.5,8,14.5,8)
    elif name == "check":
        path(3.5,12.5,9,18,20.5,6.5, w=2.35)
    elif name == "export":
        path(12,3,12,15, 7.5,10.5)
        path(12,15,16.5,10.5)
        path(3.5,15.5,3.5,20.5,20.5,20.5,20.5,15.5)
    elif name == "play":
        pen.polygon(pts(6.5,3.5,20.5,12,6.5,20.5),fill=ink)
    elif name == "stop":
        box(5,5,19,19,1.8,fill=ink)
    elif name == "clear":
        path(6,6,18,18)
        path(6,18,18,6)
    elif name == "copy":
        box(7,7,21,22,2.2,outline=ink)
        path(3.5,16,3.5,3,15.5,3)
    elif name == "info":
        circle(12,12,10,outline=ink)
        circle(12,7.7,1.25,fill=ink)
        path(12,11.5,12,16.5,w=2.1)
    elif name == "port":
        path(8,3,8,8)
        path(16,3,16,8)
        path(12,18,12,21)
        box(5,7.5,19,18.5,3.5,outline=ink)
    elif name == "node":
        path(10.5,7,6.5,14.5)
        path(13.5,7,17.5,14.5)
        path(8,18,16,18)
        for x,y in ((12,5),(5,18),(19,18)):
            circle(x,y,3.4,outline=ink,w=1.7)
    elif name == "clock":
        circle(12,12,10,outline=ink)
        path(12,6.5,12,12,16,14.5)
    elif name == "filter":
        path(3,6,21,6)
        path(6,12,18,12)
        path(9,18,15,18)
    elif name == "empty":
        # An idle signal monitor, drawn to match the independent pulse mark.
        edge = C_INPUT_BORDER[mode]
        pulse = C_PRIMARY[mode]
        box(1.9, 4, 22.1, 18.8, r=2.15, fill=C_HEADER[mode], outline=edge, w=.58)
        path(2.5, 7.2, 21.5, 7.2, w=.5, color=edge)
        for x in (4.3, 5.8, 7.3):
            circle(x, 5.6, .37, fill=edge)
        path(4.8, 13.1, 8.3, 13.1, 10.2, 9.5, 13.1, 16.4,
             15.1, 12.5, 19.1, 12.5, w=.95, color=pulse)
        for x, y in ((4.8, 13.1), (19.1, 12.5)):
            circle(x, y, .8, fill=pulse)
        path(10.3, 20.4, 13.7, 20.4, w=.55, color=edge)
    else:
        raise ValueError(f"Unknown icon: {name}")
    return image


def icon(name, size=18, color=C_MUTED):
    """Return a fresh CTkImage so a destroyed window never owns a reused PhotoImage."""
    light, dark = (color, color) if isinstance(color, str) else color
    return ctk.CTkImage(light_image=_art(name, size, light, 0),
                        dark_image=_art(name, size, dark, 1), size=(size, size))


__all__ = [key for key in globals() if key.isupper() and not key.startswith("_")] + [
    "button_style", "font", "icon", "pick", "segment_style", "style_tree"
]
