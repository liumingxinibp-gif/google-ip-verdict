#!/usr/bin/env bash
# macOS 打包脚本：在 macOS 上生成 dist/google-ip-verdict.app
# 用法： bash build_macos.sh        （或 chmod +x build_macos.sh && ./build_macos.sh）
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "未找到 Python 3，请先安装 Python 3.10+（https://www.python.org/downloads/）" >&2
  exit 1
fi
if ! "$PY" -c "import tkinter" >/dev/null 2>&1; then
  echo "当前 Python 缺少 tkinter（macOS 上用 python.org 安装包，或 brew install python-tk）" >&2
  exit 1
fi
"$PY" -m pip install -r requirements.txt "pyinstaller>=6.0,<7"
mkdir -p build/macos
ARGS=(
  --noconfirm --clean --onedir --windowed
  --name "google-ip-verdict"
  --osx-bundle-identifier "local.google-ip-verdict.app"
  --add-data "$PWD/assets/icon.png:assets"
  --add-data "$PWD/assets/icon.ico:assets"
  --collect-all customtkinter
  --exclude-module pytest --exclude-module numpy --exclude-module pandas
  --distpath dist --workpath build/macos --specpath build/macos
)
for name in donate_wechat.png donate_alipay.png; do
  if [ -f "assets/$name" ]; then
    ARGS+=(--add-data "$PWD/assets/$name:assets")
  fi
done
if [ -f assets/icon.icns ]; then
  ARGS+=(--icon "$PWD/assets/icon.icns")
fi
"$PY" -m PyInstaller "${ARGS[@]}" run.py
echo "打包完成: $PWD/dist/google-ip-verdict.app"
