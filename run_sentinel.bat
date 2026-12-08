@echo off
setlocal
cd /d "%~dp0"

set "NO_PAUSE="
if defined CI set "NO_PAUSE=1"
if defined SENTINEL_NO_PAUSE set "NO_PAUSE=1"

set "PYTHON_EXE="
if exist ".venv313\Scripts\python.exe" (
    set "PYTHON_EXE=.venv313\Scripts\python.exe"
) else if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else if exist "pyside6_env\Scripts\python.exe" (
    set "PYTHON_EXE=pyside6_env\Scripts\python.exe"
)

if not defined PYTHON_EXE (
    echo SentinelAI needs a supported Python 3.11 - 3.13 virtual environment ^(.venv313, .venv, or pyside6_env^).
    echo Run the setup commands in README.md first.
    if not defined NO_PAUSE pause
    exit /b 1
)

"%PYTHON_EXE%" app.py %*
set "EXIT_CODE=%errorlevel%"
if %EXIT_CODE% neq 0 (
    echo.
    echo SentinelAI exited with error code %EXIT_CODE%.
    if not defined NO_PAUSE pause
)
exit /b %EXIT_CODE%
