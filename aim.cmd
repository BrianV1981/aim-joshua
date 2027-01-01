@echo off
setlocal
set "_AIM_PREV_NODE=%NODE_OPTIONS%"
set "_AIM_PREV_UTF8=%PYTHONUTF8%"
set "_AIM_PREV_IOENC=%PYTHONIOENCODING%"
chcp 65001 >nul
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not defined NODE_OPTIONS set "NODE_OPTIONS=--max-old-space-size=8192"

set "VENV_PY=%ROOT%\joshua_os\venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    if exist "%ROOT%\..\..\joshua_os\venv\Scripts\python.exe" (
        set "VENV_PY=%ROOT%\..\..\joshua_os\venv\Scripts\python.exe"
    ) else (
        set "VENV_PY=python"
    )
)

(goto) 2>nul & set "NODE_OPTIONS=%NODE_OPTIONS%" & set "PYTHONUTF8=1" & set "PYTHONIOENCODING=utf-8" & "%VENV_PY%" "%ROOT%\joshua_os\.aim_core\aim_cli.py" %* & call set "_AIM_RC=%%ERRORLEVEL%%" & set "NODE_OPTIONS=%_AIM_PREV_NODE%" & set "PYTHONUTF8=%_AIM_PREV_UTF8%" & set "PYTHONIOENCODING=%_AIM_PREV_IOENC%" & call cmd /d /c "exit /b %%_AIM_RC%%"
