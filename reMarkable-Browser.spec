# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['remarkable_browser.py'],
    pathex=[],
    binaries=[('/Users/simongutscher1/Downloads/remarkable browser mit rmapi/build/rmapi/rmapi', '.')],
    datas=[('/Users/simongutscher1/Downloads/remarkable browser mit rmapi/build/rmapi/rmapi-LIZENZ.txt', '.')],
    hiddenimports=['color_setting'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='reMarkable-Browser',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='reMarkable-Browser',
)
app = BUNDLE(
    coll,
    name='reMarkable-Browser.app',
    icon=None,
    bundle_identifier=None,
)
