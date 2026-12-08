@echo off
setlocal enabledelayedexpansion
title Sentinel AI - Windows Executable Builder

echo =====================================================================
echo           Sentinel AI - Standalone Windows Packaging Pipeline
echo =====================================================================
echo.

:: 1. Navigate to Project Root
cd /d "%~dp0"

:: Parse arguments (--no-pause, --onefile) while forwarding build flags
set "NO_PAUSE="
if defined CI set "NO_PAUSE=1"
if defined SENTINEL_NO_PAUSE set "NO_PAUSE=1"
set "IS_ONEFILE="
set "BUILD_ARGS="

:parse_args
if "%~1"=="" goto args_done
if /i "%~1"=="--no-pause" (
    set "NO_PAUSE=1"
) else (
    if /i "%~1"=="--onefile" set "IS_ONEFILE=1"
    set "BUILD_ARGS=!BUILD_ARGS! %1"
)
shift
goto parse_args
:args_done

:: 2. Check for Virtual Environment (Prioritize .venv313)
if exist ".venv313\Scripts\activate.bat" (
    echo [*] Activating local virtual environment ^(.venv313^)...
    call .venv313\Scripts\activate.bat
) else if exist ".venv\Scripts\activate.bat" (
    echo [*] Activating local virtual environment ^(.venv^)...
    call .venv\Scripts\activate.bat
) else if exist "pyside6_env\Scripts\activate.bat" (
    echo [*] Activating local virtual environment ^(pyside6_env^)...
    call pyside6_env\Scripts\activate.bat
) else (
    echo [^^!] No virtual environment folder detected. Using system Python...
)

:: 3. Check Python availability and supported version (3.11 - 3.13) BEFORE installing packages
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH!
    echo Please install Python 3.11 - 3.13 and ensure 'Add Python to PATH' is checked.
    if not defined NO_PAUSE pause
    exit /b 1
)

python -c "import sys; v = sys.version_info[:2]; raise SystemExit(0 if (3, 11) <= v < (3, 14) else 1)" >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Unsupported Python version detected:
    python --version
    echo Sentinel AI requires Python 3.11 - 3.13 ^(PySide6 crashes on Python 3.14+ on Windows^).
    if not defined NO_PAUSE pause
    exit /b 1
)

:: 4. Verify / Install PyInstaller and Pillow
echo [*] Checking PyInstaller and Pillow...
python -c "import PyInstaller, PIL" >nul 2>&1
if %errorlevel% neq 0 (
    echo [*] Installing PyInstaller and Pillow...
    python -m pip install "pyinstaller>=6.4.0" "Pillow>=10.0"
    if !errorlevel! neq 0 (
        echo [FAILED] Failed to install build dependencies.
        if not defined NO_PAUSE pause
        exit /b !errorlevel!
    )
)

:: 5. Execute Build Script
echo [*] Launching automated build pipeline...
python build_exe.py%BUILD_ARGS%
set "BUILD_EXIT=%errorlevel%"

if %BUILD_EXIT% neq 0 (
    echo.
    echo [FAILED] Build process encountered an error. See output above.
    if not defined NO_PAUSE pause
    exit /b %BUILD_EXIT%
)

if defined IS_ONEFILE (
    set "OUTPUT_EXE=dist\SentinelAI.exe"
) else (
    set "OUTPUT_EXE=dist\SentinelAI\SentinelAI.exe"
)

echo.
echo =====================================================================
echo [SUCCESS] Sentinel AI executable build completed!
echo Executable is located at: %OUTPUT_EXE%
echo =====================================================================
echo.
if not defined NO_PAUSE pause
exit /b 0
