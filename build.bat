@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined GNS_PYTHON set "GNS_PYTHON=python"
"%GNS_PYTHON%" -B build_windows.py %*
exit /b %errorlevel%
