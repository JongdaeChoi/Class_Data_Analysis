@echo off
setlocal
cd /d "%~dp0"
set "port=%~1"
if not defined port set "port=8504"

if exist ".venv\Scripts\python.exe" goto venv
rem Expand the user profile directly to preserve non-ASCII Windows account names.
set "runtimePython=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtimePython%" goto runtime
if not exist ".runtime\python-path.txt" goto setup
set /p "runtimePython=" < ".runtime\python-path.txt"
if not exist "%runtimePython%" goto setup

:runtime
set "PYTHONPATH=%CD%\.runtime"
set "appPython=%runtimePython%"
goto run

:setup
py -3.12 -c "pass" >nul 2>&1
if not errorlevel 1 (
    py -3.12 -m venv .venv
) else (
    python -c "import sys; raise SystemExit(not (sys.version_info >= (3, 12)))" >nul 2>&1
    if errorlevel 1 goto missing
    python -m venv .venv
)
if errorlevel 1 goto failed

:venv
set "PYTHONPATH="
set "appPython=%CD%\.venv\Scripts\python.exe"
"%appPython%" -c "from streamlit.components.v2 import component; import pandas, openpyxl, plotly, numpy" >nul 2>&1
if errorlevel 1 (
    "%appPython%" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)

:run
"%appPython%" -m streamlit run app.py --global.developmentMode false --server.headless true --server.address 127.0.0.1 --server.port "%port%" --server.maxUploadSize 40 --browser.gatherUsageStats false
if errorlevel 1 goto failed
exit /b 0

:missing
echo Python 3.12 or newer is required. Install Python and add it to PATH.
:failed
pause
exit /b 1
