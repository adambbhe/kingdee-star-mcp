@echo off
rem ASCII-only on purpose: cmd.exe parses this file as GBK on zh-CN Windows,
rem so any non-ASCII byte here corrupts the whole script.
setlocal
cd /d "%~dp0"
set "LOG=%~dp0connection_test_result.txt"
set "PYTHONIOENCODING=utf-8"

echo ============================================================
echo  kingdee_star MCP - Kingdee connectivity test
echo  Result file: %LOG%
echo ============================================================
echo.

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY where python >nul 2>&1 && set "PY=python"
if not defined PY (
  echo [FAIL] Python not found. Install Python 3.10+ with "Add to PATH".
  echo [FAIL] Python not found > "%LOG%"
  goto :end
)

echo Interpreter: %PY%
%PY% -V
echo.

echo [1/3] Installing dependencies ...
%PY% -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo     retrying with mirror ...
  %PY% -m pip install -q -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
)
echo.

echo [2/3] Unit tests ...
%PY% -m pytest -q
echo.

echo [3/3] Kingdee connectivity test ...
%PY% test_connection.py > "%LOG%" 2>&1
type "%LOG%"

:end
echo.
echo ============================================================
echo  Done. Full output saved to:
echo  %LOG%
echo ============================================================
echo.
pause
endlocal
