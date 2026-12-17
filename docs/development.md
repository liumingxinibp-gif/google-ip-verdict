# 开发与测试

- 入口：`run.py`。界面和主题：`google_node_scanner/ui.py`、`google_node_scanner/design_tokens.py`。
- Windows 托盘：`google_node_scanner/tray.py`，使用 Win32 通知区域。
- 搜索、筛选、CSV：`google_node_scanner/results.py`。连接配置和偏好分别由客户端适配模块及 `settings.py` 处理。

## Windows 离线验证

```powershell
python -B -m unittest discover -s tests -v
python -B run.py --smoke-test
python -B tests/smoke_windows_tray.py
python -B tests/smoke_windows_tray.py --fallback
```

窗口和托盘测试需要可用的桌面会话。托盘测试使用 Windows 通知区域，但不使用真实节点、控制密钥或本机代理。界面预览使用 `--demo` 示例。

Windows 偏好保存在 `%APPDATA%\GoogleIPVerdict\settings-v0.5.json`，不读取旧项目的设置。控制密钥和自动切换只在当前进程生效。运行结果可能含节点名称与本地路径；不要提交配置、导出的结果或日志。

### 重建 EXE

```powershell
python -m venv .venv
$env:GNS_PYTHON = "$PWD\.venv\Scripts\python.exe"
& $env:GNS_PYTHON -m pip install -r requirements.txt "pyinstaller>=6,<7"
.\build.bat
```

可用 `GNS_PYTHON` 指定 Python。Windows 打包完成后验证版本号和离线窗口，再将文件放入 `dist/`。如需执行第二次打包，请先关闭占用产物的旧实例。

## macOS

使用带 Tk 的 Python 3.10+，在目标架构上构建：

```bash
python3 -m venv .venv
source .venv/bin/activate
bash build_macos.sh
open -n "dist/google-ip-verdict.app" --args --demo
```

Windows 托盘不适用于 macOS。
