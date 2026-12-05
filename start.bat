@echo off
REM Keep this file ASCII-only: cmd can mis-parse UTF-8 lines and run fragments.
REM One-click start. The first run sets everything up automatically (install.bat):
REM   Python 3.14 .venv, packages, ffmpeg.exe / ffprobe.exe / go2rtc.exe, config.ini.
REM Later runs only do a quick check (no network needed) and then start the app.
REM Always runs from the project root: ui\icons\, wsdl\, ffmpeg.exe are found relative to it.
cd /d "%~dp0"
call install.bat /auto
if errorlevel 1 (
    pause
    exit /b 1
)
.venv\Scripts\python.exe main.py
REM Keep the window open if the app crashed, so the error message can be read.
if errorlevel 1 pause
