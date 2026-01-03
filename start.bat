@echo off
setlocal
set "DIR=%~dp0"
cd /d "%DIR%"
if exist "%DIR%.venv\Scripts\python.exe" (
  "%DIR%.venv\Scripts\python.exe" "%DIR%run_app.py"
) else (
  python "%DIR%run_app.py"
)
endlocal
