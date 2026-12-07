@echo off
setlocal
cd /d "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    if exist "%SystemRoot%\py.exe" (
        "%SystemRoot%\py.exe" -3 -m venv .venv
    ) else if exist "%LocalAppData%\Programs\Python\Launcher\py.exe" (
        "%LocalAppData%\Programs\Python\Launcher\py.exe" -3 -m venv .venv
    ) else (
        where py >nul 2>&1
        if not errorlevel 1 py -3 -m venv .venv
    )
    if not exist ".venv\Scripts\python.exe" python -m venv .venv
    if not exist ".venv\Scripts\python.exe" (
        echo Could not create the Python environment. Make sure Python is installed.
        goto failed
    )
)

if not exist ".env" (
    copy ".env.example" ".env" >nul
    if errorlevel 1 goto failed
    echo Created .env. Add your DASHSCOPE_API_KEY before connecting a room.
)

".venv\Scripts\python.exe" -m pip --disable-pip-version-check --quiet install -r "apps\server\requirements.txt"
if errorlevel 1 goto failed

".venv\Scripts\python.exe" "apps\server\run_local.py" %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo PerfectInterview could not start. Check the message above.
if "%~1"=="" pause
exit /b 1

