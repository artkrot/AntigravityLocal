@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "ROOT_DIR=%~dp0"
set "PORTABLE_DIR=%ROOT_DIR%.portable"
set "UV_BIN_DIR=%PORTABLE_DIR%\bin"
set "UV_CACHE_DIR=%PORTABLE_DIR%\uv-cache"
set "UV_PYTHON_INSTALL_DIR=%PORTABLE_DIR%\python"
set "UV_LINK_MODE=copy"

if not defined ANTIGRAVITY_LOCAL_CONFIG_DIR (
    set "ANTIGRAVITY_LOCAL_CONFIG_DIR=%PORTABLE_DIR%\config"
)

set "UV_EXE="
if exist "%UV_BIN_DIR%\uv.exe" (
    set "UV_EXE=%UV_BIN_DIR%\uv.exe"
) else (
    for /f "delims=" %%I in ('where uv 2^>nul') do (
        if not defined UV_EXE set "UV_EXE=%%I"
    )
)

if not defined UV_EXE (
    echo [Antigravity Local] Downloading portable uv into "%UV_BIN_DIR%"...
    if not exist "%UV_BIN_DIR%" mkdir "%UV_BIN_DIR%"
    if not exist "%PORTABLE_DIR%\tmp" mkdir "%PORTABLE_DIR%\tmp"
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
        "$ProgressPreference='SilentlyContinue'; " ^
        "$zip = '%PORTABLE_DIR%\tmp\uv.zip'; " ^
        "Invoke-WebRequest -Uri 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $zip; " ^
        "Expand-Archive -Path $zip -DestinationPath '%PORTABLE_DIR%\tmp\uv' -Force; " ^
        "$found = Get-ChildItem -Path '%PORTABLE_DIR%\tmp\uv' -Filter 'uv.exe' -Recurse | Select-Object -First 1; " ^
        "if (-not $found) { throw 'uv.exe not found in downloaded archive.' }; " ^
        "Copy-Item $found.FullName '%UV_BIN_DIR%\uv.exe' -Force; " ^
        "Remove-Item '%PORTABLE_DIR%\tmp' -Recurse -Force"
    if errorlevel 1 (
        echo [Antigravity Local] Failed to download uv.exe. Check your internet connection.
        pause
        exit /b 1
    )
    set "UV_EXE=%UV_BIN_DIR%\uv.exe"
)

set "NEED_SYNC=0"
if not exist "%ROOT_DIR%.venv\Scripts\python.exe" set "NEED_SYNC=1"
if /i "%~1"=="--reinstall" set "NEED_SYNC=1"

if "%NEED_SYNC%"=="1" (
    echo [Antigravity Local] Installing Python and dependencies into local .venv...
    "%UV_EXE%" sync --no-dev
    if errorlevel 1 (
        echo [Antigravity Local] Dependency installation failed.
        pause
        exit /b 1
    )
)

set "URL=http://127.0.0.1:8765"
echo [Antigravity Local] Starting server at %URL% ...
set "PYTHONPATH=%ROOT_DIR%src;%PYTHONPATH%"

start "" /b cmd /c "timeout /t 2 /nobreak >nul & start "" "%URL%""
"%UV_EXE%" run --no-sync antigravity-local

endlocal
