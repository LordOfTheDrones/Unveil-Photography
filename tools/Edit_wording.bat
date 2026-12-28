@echo off
rem  A page in your browser for changing the wording of Unveil, with pictures of its windows.
title Unveil wording editor
cd /d "%~dp0.."
call :find_python
%PY% tools\wording\edit_wording.py %*
if errorlevel 1 pause
exit /b

:find_python
set "PY="
if exist "setup\python_path.txt" (
    for /f "usebackq delims=" %%P in ("setup\python_path.txt") do if not defined PY set "PY="%%P""
)
if not defined PY set "PY=py -3"
exit /b
