@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PATH=%SystemRoot%\System32;%PATH%"

set "INTERVIEW_DOCKER=%ProgramFiles%\Docker\Docker\resources\bin\docker.exe"
if not exist "%INTERVIEW_DOCKER%" (
    set "INTERVIEW_DOCKER="
    for /f "delims=" %%A in ('%SystemRoot%\System32\where.exe docker.exe 2^>nul') do (
        if not defined INTERVIEW_DOCKER set "INTERVIEW_DOCKER=%%A"
    )
)
if not defined INTERVIEW_DOCKER (
    echo Docker was not found. Install Docker Desktop first.
    goto failed
)
set "INTERVIEW_ENGINE="
for /f "delims=" %%A in ('""%INTERVIEW_DOCKER%" info --format "{{.OSType}}""') do set "INTERVIEW_ENGINE=%%A"
if /i not "%INTERVIEW_ENGINE%"=="linux" (
    echo Start Docker Desktop and wait for its Linux engine to be ready, then try again.
    goto failed
)

if not exist ".env" (
    copy ".env.example" ".env" >nul
    if errorlevel 1 goto failed
    echo Created .env. Add your DASHSCOPE_API_KEY before starting a voice interview.
)

"%INTERVIEW_DOCKER%" compose up -d --build --wait --wait-timeout 90
if errorlevel 1 goto failed

set "INTERVIEW_ADDRESS="
for /f "delims=" %%A in ('""%INTERVIEW_DOCKER%" compose port app 3001"') do set "INTERVIEW_ADDRESS=%%A"
if not defined INTERVIEW_ADDRESS goto failed
echo PerfectInterview: http://%INTERVIEW_ADDRESS%/web/
if /i not "%~1"=="--no-browser" start "" "http://%INTERVIEW_ADDRESS%/web/"
exit /b 0

:failed
echo PerfectInterview could not start. Check the message above.
if /i not "%~1"=="--no-browser" pause
exit /b 1
