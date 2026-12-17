"""Build the Windows x64 artifact. Only publish it after packaged checks pass."""
import argparse
import hashlib
import os
import platform
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

from google_node_scanner import APP_NAME, __version__


ROOT = Path(__file__).resolve().parent
NAME = "google-ip-verdict"
ASSETS = ("icon.ico", "icon.png")


def version_info() -> str:
    parts = tuple(map(int, __version__.split("."))) + (0,)
    if len(parts) != 4 or any(not 0 <= n <= 65535 for n in parts):
        raise ValueError("Expected numeric major.minor.patch version")
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={parts}, prodvers={parts}, mask=0x3F,
      flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
      StringStruct('FileDescription', '{APP_NAME}'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', 'GoogleIPVerdict'),
      StringStruct('OriginalFilename', '{NAME}.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{__version__}'),
    ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ])
"""


def verify(executable: Path) -> None:
    for flag, expected in [("--version", __version__), ("--smoke-test", f"smoke ok {__version__} ")]:
        process = subprocess.run(
            [str(executable), flag], stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        out = process.stdout.strip()
        ok = out == expected if flag == "--version" else out.startswith(expected)
        if process.returncode or not ok:
            raise RuntimeError(f"{flag} failed ({process.returncode}): {out}\n{process.stderr}")
        print(f"{flag}: {out}", flush=True)


def build(release: bool) -> None:
    if (sys.platform != "win32" or struct.calcsize("P") != 8
            or platform.machine().upper() not in {"AMD64", "X86_64"}):
        raise SystemExit("Use Windows with x64 Python for the Windows x64 release.")
    destination = (ROOT / "dist" / f"{NAME}-v{__version__}-windows-x64.exe"
                   if release else ROOT / "dist" / f"{NAME}.exe")
    for name in ASSETS:
        if not (ROOT / "assets" / name).is_file():
            raise FileNotFoundError(name)
    destination.parent.mkdir(exist_ok=True)
    # Build on the destination volume so an interrupted build never leaves a
    # half-written executable, and do not ship work files or a local settings file.
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".gns-build-") as folder:
        temp = Path(folder)
        version = temp / "version.txt"
        version.write_text(version_info(), encoding="utf-8")
        args = [
            sys.executable, "-B", "-m", "PyInstaller", "--onefile", "--noupx",
            "--console", "--hide-console", "hide-early", "--name", NAME,
            "--icon", str(ROOT / "assets" / "icon.ico"), "--version-file", str(version),
            "--collect-all", "customtkinter", "--log-level", "WARN",
            "--exclude-module", "pytest", "--exclude-module", "numpy", "--exclude-module", "pandas",
            "--specpath", str(temp), "--workpath", str(temp / "work"), "--distpath", str(temp / "dist"),
        ]
        for name in ASSETS + tuple(n for n in ("donate_wechat.png", "donate_alipay.png") if (ROOT / "assets" / n).is_file()):
            args.extend(["--add-data", f"{ROOT / 'assets' / name};assets"])
        args.append(str(ROOT / "run.py"))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYINSTALLER_CONFIG_DIR=str(temp / "cache"))
        subprocess.run(args, cwd=ROOT, env=env, check=True)
        exe = temp / "dist" / f"{NAME}.exe"
        verify(exe)
        digest = hashlib.sha256(exe.read_bytes()).hexdigest()
        if release:
            manifest = temp / "checksums.txt"
            manifest.write_text(f"{digest}  {destination.name}\n", encoding="utf-8", newline="\n")
            archive = temp / destination.with_suffix(".zip").name
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
                zf.write(exe, destination.name)
                zf.write(ROOT / "README.md", "README.md")
                zf.write(manifest, "checksums.txt")
                zf.write(ROOT / "LICENSE", "LICENSE")
            with zipfile.ZipFile(archive) as zf:
                if zf.testzip() is not None or hashlib.sha256(zf.read(destination.name)).hexdigest() != digest:
                    raise RuntimeError("Windows ZIP failed integrity check.")
            exe.replace(destination)
            manifest.replace(destination.parent / "checksums.txt")
            archive.replace(destination.parent / archive.name)
            print(f"ZIP: {destination.parent / archive.name}")
        else:
            exe.replace(destination)
        print(f"Built {destination}\nSHA256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", action="store_true",
                        help="Build the versioned EXE, checksum and Windows ZIP under dist/.")
    build(parser.parse_args().release)
