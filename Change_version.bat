@echo off
rem Choose another version of Unveil (stable, preview, a feature) without starting Unveil.
rem The same is in Unveil itself: Settings, Updates.
cd /d "%~dp0"
set "PYW="
if exist "setup\python_path.txt" (
    for /f "usebackq skip=1 delims=" %%P in ("setup\python_path.txt") do if not defined PYW set "PYW=%%P"
)
if defined PYW if exist "%PYW%" (start "" "%PYW%" "%~dp0updater\change_version.py" & exit /b)
where pyw >nul 2>&1 && (start "" pyw -3 "%~dp0updater\change_version.py" & exit /b)
where pythonw >nul 2>&1 && (start "" pythonw "%~dp0updater\change_version.py" & exit /b)
echo Python wasn't found - double-click Install_Unveil.bat first.
pause
