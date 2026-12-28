@echo off
setlocal
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
    echo First run: creating virtual environment...
    python -m venv venv || goto :fail
)
venv\Scripts\python -c "import psutil, pynvml, PySide6, pyqtgraph" >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies...
    venv\Scripts\python -m pip install -r requirements.txt || goto :fail
)
set "PYTHONPATH=%~dp0src"
venv\Scripts\python -m sysmonitor %*
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo SysMonitor could not start. See the messages above.
pause
exit /b 1
