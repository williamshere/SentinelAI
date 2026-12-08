# -*- mode: python ; coding: utf-8 -*-
"""
sentinel.spec - PyInstaller Build Specification for Sentinel AI.
Packages Sentinel AI into a standalone, production-ready Windows executable.
"""
from PyInstaller.utils.hooks import collect_all
from importlib.util import find_spec
from pathlib import Path
import os
import sys

block_cipher = None

# Base directory resolution
PROJECT_ROOT = Path(SPECPATH).resolve()

def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")

ONEFILE_MODE = _env_flag("SENTINEL_ONEFILE")
DEBUG_CONSOLE = _env_flag("SENTINEL_DEBUG_CONSOLE")

# Bundled data files (config.py is imported directly from PYZ in frozen builds)
datas = []

assets_dir = PROJECT_ROOT / 'assets'
if assets_dir.exists():
    datas.append((str(assets_dir), 'assets'))

# Hidden imports to ensure dynamic modules, Windows COM/WMI, and sensor APIs are bundled
hiddenimports = [
    # Qt6 / PySide6 Modules
    'PySide6.QtCore',
    'PySide6.QtGui',
    'PySide6.QtWidgets',
    'PySide6.QtNetwork',
    
    # Windows native & COM APIs
    'win32com',
    'win32com.client',
    'win32api',
    'win32con',
    'win32gui',
    'win32process',
    'pythoncom',
    'wmi',
    
    # Hardware sensors & diagnostics
    'pynvml',
    'gpustat',
    'psutil',
    'sqlite3',
    'json',
    
    # Internal Sentinel AI packages
    'core',
    'core.autostart',
    'core.compute',
    'core.driver_manager',
    'core.game_mode',
    'core.settings',
    'core.utilities',
    'ai',
    'ai.analyzer',
    'ai.chat_engine',
    'ai.health',
    'ai.llm',
    'ai.predictive',
    'ai.prompts',
    'ai.recommendations',
    'database',
    'database.manager',
    'sensors',
    'sensors.cpu',
    'sensors.gpu',
    'sensors.network',
    'sensors.processes',
    'sensors.ram',
    'sensors.disk',
    'sensors.storage_health',
    'ui',
    'ui.dashboard',
    'ui.alert_manager',
    'ui.chart_widget',
    'ui.preferences',
    'ui.stress_lab',
    'ui.theme',
]

compute_binaries = []
if find_spec('pyopencl'):
    for pkg in ('pyopencl', 'numpy'):
        if find_spec(pkg):
            extra_data, extra_binaries, extra_imports = collect_all(pkg)
            datas += extra_data
            compute_binaries += extra_binaries
            hiddenimports += extra_imports

a = Analysis(
    ['app.py'],
    pathex=[str(PROJECT_ROOT)],
    binaries=compute_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'scipy',
        'numpy.distutils',
        'unittest',
        'test',
        'tests',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher,
)

# Icon path resolution
icon_file = PROJECT_ROOT / 'assets' / 'sentinel.ico'
icon_path = str(icon_file) if icon_file.exists() else None

# Standalone Executable (console=False unless SENTINEL_DEBUG_CONSOLE=1)
exe_inputs = [pyz, a.scripts]
if ONEFILE_MODE:
    exe_inputs.extend([a.binaries, a.zipfiles, a.datas, []])
else:
    exe_inputs.append([])

exe = EXE(
    *exe_inputs,
    exclude_binaries=not ONEFILE_MODE,
    name='SentinelAI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=DEBUG_CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)

if not ONEFILE_MODE:
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name='SentinelAI',
    )
