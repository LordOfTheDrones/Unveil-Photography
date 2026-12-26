@echo off
setlocal EnableExtensions
title Unveil setup
cd /d "%~dp0"
rem  Install_Unveil.bat        = the setup window
rem  Install_Unveil.bat /yes   = no questions: take the default answers (for unattended setup)
rem  Install_Unveil.bat /text  = the same questions as text, in this window
set "UNVEIL_SETUP=1"
if /i "%~1"=="/yes" set "UNVEIL_YES=1"
set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "setup\installer.ps1" goto :not_unpacked
if not exist "Unveil.pyw" goto :not_unpacked
if defined UNVEIL_YES goto :text
if /i "%~1"=="/text" goto :text
echo Opening Unveil setup...
"%PS%" -NoProfile -Sta -ExecutionPolicy Bypass -File "setup\installer.ps1" -Open
if not errorlevel 1 exit /b 0
echo The setup window can't open on this computer, so setup goes on here.
echo.

:text
echo ===============================================================
echo  Unveil setup
echo  Installs what Unveil needs. Safe to run again at any time.
echo  Your photos and settings are not touched.
echo ===============================================================
echo.

set "PY="
rem --- 1. a Python that is new enough (3.10 or later) ------------------
call :try_python py -3
if not defined PY call :try_python python
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if not defined PY call :try_python "%%~D\python.exe"
if defined PY goto :have_python

echo Python 3.10 or newer wasn't found.
where winget >nul 2>&1
if errorlevel 1 (
    echo winget isn't available to install it automatically.
    echo Please install Python 3.13 from https://www.python.org/downloads/
    echo ^(tick "Add python.exe to PATH"^), then run Install_Unveil.bat again.
    goto :end
)
if defined UNVEIL_YES goto :install_python
choice /c YN /m "Install Python 3.13 now (with winget, for your user only)"
if errorlevel 2 goto :end
:install_python
winget install -e --id Python.Python.3.13 --source winget --scope user --silent --accept-package-agreements --accept-source-agreements
rem the new Python isn't on this window's PATH yet: look where it was installed
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if not defined PY call :try_python "%%~D\python.exe"
if not defined PY call :try_python py -3
if not defined PY (
    echo Python was installed, but this window can't see it yet.
    echo Close this window and double-click Install_Unveil.bat again.
    goto :end
)

:have_python
echo Using Python: %PY%
echo.
%PY% -u setup\install_unveil.py
if errorlevel 1 (
    echo.
    echo Setup didn't finish - see the messages above.
)

:end
echo.
if not defined UNVEIL_YES pause
exit /b

:not_unpacked
rem started from inside the zip: Windows unpacks only this file then
echo Unveil's other files aren't here. Unpack the whole zip first: right-click it, choose
echo "Extract All...", open the new folder and double-click Install_Unveil.bat there.
if defined UNVEIL_YES exit /b 1
"%PS%" -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; [void][Windows.MessageBox]::Show('Unpack the whole zip first: right-click it, choose Extract All, open the new folder and double-click Install_Unveil.bat there.', 'Unveil setup')" >nul 2>&1
if errorlevel 1 pause
exit /b 1

:try_python
rem %* = how to start this Python. Sets PY when it runs and is 3.10 or newer.
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=%*"
exit /b
