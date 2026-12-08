# Sentinel AI - Local Synchronization & Build Verification Script
# Run this script in PowerShell to verify your updated files, run unit tests, and compile the standalone executable.

param(
    [switch]$BuildStandalone,
    [switch]$RunTests,
    [switch]$LaunchApp,
    [switch]$Elevated
)

$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot

Write-Host "=====================================================================" -ForegroundColor Cyan
Write-Host "             Sentinel AI - Local Update & Build Manager              " -ForegroundColor Cyan
Write-Host "=====================================================================" -ForegroundColor Cyan
Write-Host "Project Directory: $ProjectRoot" -ForegroundColor Gray

# 1. Detect supported Virtual Environment (.venv313, .venv, pyside6_env)
$VenvPython = $null
foreach ($Candidate in @(
    (Join-Path $ProjectRoot ".venv313\Scripts\python.exe"),
    (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
    (Join-Path $ProjectRoot "pyside6_env\Scripts\python.exe")
)) {
    if (Test-Path $Candidate) {
        $VenvPython = $Candidate
        break
    }
}

if (-not $VenvPython) {
    Write-Host "[!] Local virtual environment not found in .venv313, .venv, or pyside6_env." -ForegroundColor Yellow
    Write-Host "[*] Checking system Python..." -ForegroundColor Gray
    $VenvPython = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $VenvPython) {
        Write-Host "[ERROR] Python interpreter not detected in PATH or virtual environments!" -ForegroundColor Red
        exit 1
    }
}

$PyVer = & $VenvPython -c "import sys; print(f'Python {sys.version.split()[0]}')"
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Failed to query Python version from $VenvPython" -ForegroundColor Red
    exit $LASTEXITCODE
}
Write-Host "[OK] Using Python: $VenvPython ($PyVer)" -ForegroundColor Green

# 2. Verify Key Project Files
$RequiredFiles = @(
    "app.py",
    "config.py",
    "sentinel.spec",
    "build_exe.py",
    "build_windows_exe.bat",
    "core\compute.py",
    "core\settings.py",
    "sensors\cpu.py",
    "ui\dashboard.py",
    "tests\test_sensors.py"
)

Write-Host "`n[*] Verifying project files..." -ForegroundColor Cyan
$Missing = @()
foreach ($File in $RequiredFiles) {
    $FullPath = Join-Path $ProjectRoot $File
    if (Test-Path $FullPath) {
        $Item = Get-Item $FullPath
        Write-Host "  [+] $File (Modified: $($Item.LastWriteTime))" -ForegroundColor DarkGreen
    } else {
        Write-Host "  [-] Missing: $File" -ForegroundColor Red
        $Missing += $File
    }
}

if ($Missing.Count -gt 0) {
    Write-Host "`n[ERROR] Missing required project files: $($Missing -join ', ')" -ForegroundColor Red
    Write-Host "Please ensure the workspace has finished syncing before building or testing." -ForegroundColor Yellow
    exit 1
}

# 3. Optional Unit Test Suite
if ($RunTests) {
    Write-Host "`n[*] Running pytest suite..." -ForegroundColor Cyan
    & $VenvPython -m pytest
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] pytest failed with exit code $LASTEXITCODE." -ForegroundColor Red
        exit $LASTEXITCODE
    }
    Write-Host "[OK] All pytest checks passed successfully!" -ForegroundColor Green
}

# 4. Optional Build Standalone Executable
if ($BuildStandalone) {
    Write-Host "`n[*] Starting Standalone PyInstaller Compilation..." -ForegroundColor Cyan
    $BuildScript = Join-Path $ProjectRoot "build_windows_exe.bat"
    if (Test-Path $BuildScript) {
        & $BuildScript --no-pause
    } else {
        & $VenvPython (Join-Path $ProjectRoot "build_exe.py")
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Standalone build failed with exit code $LASTEXITCODE." -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

# 5. Optional Launch Application
if ($LaunchApp) {
    Write-Host "`n[*] Launching Sentinel AI..." -ForegroundColor Cyan
    $AppScript = Join-Path $ProjectRoot "app.py"
    if ($Elevated) {
        Start-Process $VenvPython -ArgumentList "`"$AppScript`"" -WorkingDirectory $ProjectRoot -Verb RunAs
    } else {
        Start-Process $VenvPython -ArgumentList "`"$AppScript`"" -WorkingDirectory $ProjectRoot
    }
}

Write-Host "`n=====================================================================" -ForegroundColor Cyan
Write-Host "[SUCCESS] Sentinel AI verification complete!" -ForegroundColor Green
Write-Host "=====================================================================" -ForegroundColor Cyan
