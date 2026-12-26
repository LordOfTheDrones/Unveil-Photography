@echo off
cd /d "%~dp0.."
echo Light check: reads a sample of your RAW photos (read only). Results in tests\light_probe.
set "PY="
if exist "setup\python_path.txt" for /f "usebackq delims=" %%P in ("setup\python_path.txt") do if not defined PY set "PY="%%P""
if not defined PY set "PY=py -3"
%PY% tests\light_probe.py
echo.
pause
