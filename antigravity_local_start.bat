@echo off
setlocal
cd /d "%~dp0"

set "URL=http://127.0.0.1:8765"
echo Starting Antigravity Local at %URL% ...

:: Open the browser after a short delay so the server is listening
start "" /b cmd /c "timeout /t 2 /nobreak >nul & start "" "%URL%""

:: Launch the server in this window (Ctrl+C to stop)
where uv >nul 2>&1
if %errorlevel%==0 (
    uv run antigravity-local
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m antigravity_local
) else (
    python -m antigravity_local
)

endlocal
