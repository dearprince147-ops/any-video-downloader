@echo off
rem Any Video Downloader launcher for Windows.
rem Double-click this, or run:  AVD.bat [links...]  from cmd / PowerShell.
rem First run: if Python is missing it is installed automatically (winget).
setlocal EnableExtensions
cd /d "%~dp0"
set "APP_DIR=%~dp0"
call :install_path_entry %1

call :find_python
if not defined PY (
  echo.
  echo Python was not found - installing it now, one time only...
  echo.
  call :install_python
  call :find_python
)

if not defined PY (
  echo.
  echo Could not find or install Python automatically.
  echo Install it from https://www.python.org/downloads/windows/  ^(tick "Add python.exe to PATH"^)
  echo and run this file again.
  pause
  exit /b 1
)

if /i "%~1"=="--quiet" goto :run_quiet
%PY% app.py %*
if errorlevel 1 pause
exit /b 0

:run_quiet
%PY% app.py
exit /b 0

:find_python
rem 1. the Python launcher, installed by every python.org installer
py -3 --version >nul 2>nul && set "PY=py -3" && exit /b 0
if exist "%LocalAppData%\Programs\Python\Launcher\py.exe" (
  "%LocalAppData%\Programs\Python\Launcher\py.exe" -3 --version >nul 2>nul && set "PY="%LocalAppData%\Programs\Python\Launcher\py.exe" -3" && exit /b 0
)
rem 2. python.exe on PATH, skipping the Microsoft Store placeholder (it only opens the Store)
for /f "delims=" %%P in ('where python 2^>nul') do (
  echo "%%P" | findstr /i /c:"\WindowsApps\python.exe" >nul
  if errorlevel 1 if not defined PY set "PY="%%P""
)
if defined PY exit /b 0
rem 3. a Python installed just now, whose folder is not on this window's PATH yet
set "PF86=%ProgramFiles(x86)%"
for /d %%P in ("%LocalAppData%\Programs\Python\Python3*" "%ProgramFiles%\Python3*" "%PF86%\Python3*" "%SystemDrive%\Python3*") do (
  if not defined PY if exist "%%~P\python.exe" set "PY="%%~P\python.exe""
)
exit /b 0

:install_python
where winget >nul 2>nul
if errorlevel 1 goto :install_python_other
rem first per-user (no admin prompt), then the normal way
for %%V in (3.14 3.13 3.12 3.11) do call :winget_try %%V --scope user
if defined PY exit /b 0
for %%V in (3.14 3.13 3.12 3.11) do call :winget_try %%V
if defined PY exit /b 0
:install_python_other
where choco >nul 2>nul
if errorlevel 1 goto :install_python_web
echo Installing Python with Chocolatey...
choco install python -y
call :find_python
if defined PY exit /b 0
:install_python_web
set "PYEXE=%TEMP%\python_setup.exe"
echo Downloading the official Python installer from python.org...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile '%PYEXE%' } catch { exit 1 }"
if exist "%PYEXE%" (
  echo Installing Python, this takes a minute...
  "%PYEXE%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1
  del "%PYEXE%" >nul 2>&1
  call :find_python
  if defined PY exit /b 0
)
echo Opening the Python download page...
start "" "https://www.python.org/downloads/windows/"
exit /b 0

:winget_try
if defined PY exit /b 0
echo Installing Python %1 with winget...
winget install --id Python.Python.%1 --exact --source winget %2 --accept-package-agreements --accept-source-agreements --silent
call :find_python
exit /b 0

rem ============================================================
rem  Create an "avd" command in the per-user PATH.
rem  Uses %LOCALAPPDATA%\Microsoft\WindowsApps, which already
rem  exists on every user's PATH - so no admin, no PATH edits.
rem  Silent on every run after the first.
rem ============================================================
:install_path_entry
set "SHIM_DIR=%LOCALAPPDATA%\Microsoft\WindowsApps"
if not exist "%SHIM_DIR%" mkdir "%SHIM_DIR%" 2>nul
if not exist "%SHIM_DIR%" exit /b 0
if exist "%SHIM_DIR%\avd.cmd" (
  > "%SHIM_DIR%\avd.cmd" echo @echo off
  >>"%SHIM_DIR%\avd.cmd" echo call "%APP_DIR%AVD.bat" --quiet
  exit /b 0
)
if /i "%~1"=="--quiet" exit /b 0
> "%SHIM_DIR%\avd.cmd" echo @echo off
>>"%SHIM_DIR%\avd.cmd" echo call "%APP_DIR%AVD.bat" --quiet
if exist "%SHIM_DIR%\avd.cmd" (
  echo.
  echo Tip: type "avd" in any terminal or in Win+R to start Any Video Downloader.
)
exit /b 0
