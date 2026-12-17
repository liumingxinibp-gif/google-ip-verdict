"""Settings for v0.5. Writes are atomic; secrets and auto-switch are session-only."""

import json
import os
import sys
import tempfile
from pathlib import Path

APP_DIR_NAME = "GoogleIPVerdict"
SETTINGS_FILENAME = "settings-v0.5.json"
_SESSION = {"controller_secret": "", "auto_switch": False}
DEFAULT_SETTINGS = {
    "port": "",
    "config_path": "",
    "core_path": "",
    "controller": "",
    "controller_secret": "",
    "theme": "system",
    "auto_switch": False,
    "check_api": False,
    "workers": 4,
}


def settings_path():
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    elif sys.platform.startswith("linux"):
        base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    else:
        base = Path(os.environ.get("APPDATA") or home)
    return str(base / APP_DIR_NAME / SETTINGS_FILENAME)


def _normalize(raw):
    data = dict(DEFAULT_SETTINGS)
    for key in ("port", "config_path", "core_path", "controller", "theme"):
        if isinstance(raw.get(key), str):
            data[key] = raw[key]
    if data["theme"] not in ("system", "light", "dark"):
        data["theme"] = "system"
    if isinstance(raw.get("check_api"), bool):
        data["check_api"] = raw["check_api"]
    try:
        workers = raw.get("workers", 4)
        data["workers"] = 4 if isinstance(workers, bool) else max(1, min(8, int(workers)))
    except (ValueError, TypeError, OverflowError):
        pass
    data.update(_SESSION)
    return data


def load_settings():
    try:
        raw = json.loads(Path(settings_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    return _normalize(raw if isinstance(raw, dict) else {})


def save_settings(data):
    """Return False if disk preferences could not be saved."""
    for key, expected in (("controller_secret", str), ("auto_switch", bool)):
        if isinstance(data.get(key), expected):
            _SESSION[key] = data[key]
    saved = {k: v for k, v in _normalize(data).items() if k not in _SESSION}
    path = Path(settings_path())
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, prefix=".settings-", suffix=".tmp",
            encoding="utf-8", delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(saved, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        return True
    except OSError:
        return False
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
