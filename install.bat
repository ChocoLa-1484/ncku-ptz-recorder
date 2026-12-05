@echo off
REM Keep this file ASCII-only: cmd can mis-parse UTF-8 lines and run fragments.
REM One-step setup. Safe to run again: only missing or outdated parts are done.
REM   1. .venv with Python 3.14: uv (downloads Python itself) -> py -3.14 -> installs uv
REM   2. tools\setup_env.py: packages from requirements.txt (re-installed only when it changes),
REM      ffmpeg.exe / ffprobe.exe / go2rtc.exe (pinned versions, SHA-256 checked),
REM      config.ini from config.example.ini
REM start.bat runs this automatically as "install.bat /auto" (no pause on success).
setlocal
cd /d "%~dp0"
set "AUTO="
if /i "%~1"=="/auto" set "AUTO=1"
set "VPY=.venv\Scripts\python.exe"

if exist "%VPY%" goto :venv_ready

echo [setup] Creating .venv with Python 3.14 - first run only ...
if exist .venv (
    echo [setup] Removing broken .venv - it has no Scripts\python.exe
    rmdir /s /q .venv
)
call :find_uv
if defined UV goto :venv_uv
py -3.14 -c "import sys" >nul 2>nul
if not errorlevel 1 goto :venv_py
call :install_uv
if errorlevel 1 goto :fail

:venv_uv
"%UV%" venv --python 3.14 .venv
if errorlevel 1 goto :fail
goto :venv_ready

:venv_py
py -3.14 -m venv .venv
if errorlevel 1 goto :fail

:venv_ready
"%VPY%" tools\setup_env.py
if errorlevel 1 goto :fail

if defined AUTO exit /b 0
echo.
echo Done. Run start.bat, or press F5 in VS Code.
pause
exit /b 0

:fail
echo.
echo [setup] Setup failed. See messages above.
if not defined AUTO pause
exit /b 1

:find_uv
set "UV="
for /f "delims=" %%i in ('where uv 2^>nul') do if not defined UV set "UV=%%i"
if not defined UV if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV=%USERPROFILE%\.local\bin\uv.exe"
if not defined UV if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "UV=%USERPROFILE%\.cargo\bin\uv.exe"
exit /b 0

:install_uv
echo [setup] Neither uv nor Python 3.14 found. Installing uv - https://docs.astral.sh/uv/ ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
call :find_uv
if defined UV exit /b 0
echo [ERROR] Could not install uv. Install uv or Python 3.14 by hand - see README 2-2.
exit /b 1
