@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "launch_offline.py"
) else (
    py -3 "launch_offline.py"
)

echo.
echo You may close this launcher window after the browser opens.
echo Keep the separate CodeGuard server window open during your demo.
pause

