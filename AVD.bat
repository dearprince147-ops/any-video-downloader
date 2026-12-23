@echo off
rem Any Video Downloader launcher for Windows.
rem Double-click this, or run:  AVD.bat [links...]  from cmd / PowerShell.
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py app.py %*
) else (
  python app.py %*
)
if errorlevel 1 pause
