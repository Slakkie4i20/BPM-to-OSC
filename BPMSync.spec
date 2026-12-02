# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the macOS app bundle, used by build_mac.sh

a = Analysis(
    ['main_gui.py'],
    pathex=[],
    binaries=[],
    datas=[],
    # keystroke.py: pyobjc loads framework wrappers lazily, make sure they are bundled
    hiddenimports=['Quartz', 'Quartz.CoreGraphics', 'HIServices'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BPMSync',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # --windowed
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
    upx=False,
    upx_exclude=[],
    name='BPMSync',
)
app = BUNDLE(
    coll,
    name='BPM Sync.app',
    icon='assets/BPMSync.icns',  # make_icon.sh
    bundle_identifier='io.github.slakkie4i20.bpmsync',
    info_plist={
        'CFBundleName': 'BPM Sync',
        'CFBundleDisplayName': 'BPM Sync',
        'NSMicrophoneUsageDescription': 'BPM Sync listens to your audio input to detect the tempo.',
        'NSHighResolutionCapable': True,
        # Homebrew's Python and the compiled PyAudio / aubio modules require macOS 27
        'LSMinimumSystemVersion': '27.0',
    },
)
