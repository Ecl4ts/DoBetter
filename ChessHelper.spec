# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for DoBetter.

Windows: one portable "DoBetter.exe".
Linux:   one "chess-helper" binary (packaged further by the release workflow).
macOS:   "DoBetter.app".
"""

import fnmatch
import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH)
APP_VERSION = re.search(
    r'^APP_VERSION\s*=\s*"([^"]+)"',
    (ROOT / "chess_helper" / "config.py").read_text(encoding="utf-8"),
    re.M,
).group(1)


def _windows_version_file() -> str:
    """Write the exe's version resource from APP_VERSION (build/ is not in git)."""
    nums = [int(n) for n in re.findall(r"\d+", APP_VERSION)][:4]
    nums += [0] * (4 - len(nums))
    dotted = ".".join(str(n) for n in nums)
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={tuple(nums)}, prodvers={tuple(nums)}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable("040904B0", [
      StringStruct("CompanyName", "DoBetter"),
      StringStruct("FileDescription", "Live chess board analysis with a green move overlay"),
      StringStruct("FileVersion", "{dotted}"),
      StringStruct("InternalName", "DoBetter"),
      StringStruct("LegalCopyright", "Copyright (c) 2026 Ecl4ts. MIT License (Non-Commercial)"),
      StringStruct("OriginalFilename", "DoBetter.exe"),
      StringStruct("ProductName", "DoBetter"),
      StringStruct("ProductVersion", "{dotted}"),
    ])]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])]),
  ],
)
"""
    path = ROOT / "build" / "version_info.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path)


# Bundled files the app never loads. Matched (case-insensitively) against the
# path inside the bundle. The app only imports QtCore/QtGui/QtWidgets, reads
# PNG/ICO images, uses cv2 for image processing only (no video), and does its
# HTTPS through requests + Python's own ssl.
DROP = [
    "cv2/opencv_videoio_ffmpeg*.dll",      # FFmpeg for cv2.VideoCapture (41 MB)
    "pyside6/opengl32sw.dll",              # software OpenGL fallback (21 MB)
    "pyside6/qt6quick*.dll",
    "pyside6/qt6qml*.dll",
    "pyside6/qt6pdf*.dll",
    "pyside6/qt6virtualkeyboard*.dll",
    "pyside6/qt6opengl*.dll",
    "pyside6/qt6network.dll",
    "pyside6/qt6svg*.dll",
    "pyside6/translations/*",              # Qt UI translations; the app is English-only
    "pyside6/plugins/platforms/qdirect2d.dll",
    "pyside6/plugins/platforms/qminimal.dll",
    "pyside6/plugins/platforminputcontexts/*",
    "pyside6/plugins/imageformats/q[!i]*.dll",  # keep qico (window icon); PNG is built in
    "pyside6/plugins/iconengines/*",
    "pyside6/plugins/tls/*",
    "pyside6/plugins/networkinformation/*",
    "pyside6/plugins/generic/*",
    "libcrypto-3-x64.dll",                 # second OpenSSL, only for Qt's TLS plugin
    "libssl-3-x64.dll",
]


def _keep(entry):
    name = entry[0].replace("\\", "/").lower()
    return not any(fnmatch.fnmatch(name, pattern) for pattern in DROP)


a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "assets"), "assets"), (str(ROOT / "ChangeLog.md"), "."), (str(ROOT / "LICENSE"), ".")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.Qt3DAnimation",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DExtras",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DRender",
        "PySide6.QtBluetooth",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtLocation",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtNfc",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtPositioning",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuick3D",
        "PySide6.QtQuickControls2",
        "PySide6.QtQuickWidgets",
        "PySide6.QtRemoteObjects",
        "PySide6.QtScxml",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtSpatialAudio",
        "PySide6.QtSql",
        "PySide6.QtStateMachine",
        "PySide6.QtTest",
        "PySide6.QtTextToSpeech",
        "PySide6.QtWebChannel",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebSockets",
        "PySide6.QtXml",
        "PySide6.QtNetwork",
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
        "PySide6.QtSvg",
        "PySide6.QtSvgWidgets",
        "PySide6.QtPrintSupport",
        "PySide6.QtConcurrent",
        "PySide6.QtDBus",
        # Optional extras that requests/urllib3 or other packages can pull in.
        "cryptography",
        "OpenSSL",
        "bcrypt",
        "yaml",
        "h2",
        "hpack",
        "hyperframe",
        "setuptools",
        "pkg_resources",
        "pydoc_data",
        "tkinter",
    ],
    noarchive=False,
    optimize=1,
)
a.binaries = [entry for entry in a.binaries if _keep(entry)]
a.datas = [entry for entry in a.datas if _keep(entry)]

pyz = PYZ(a.pure)

common = dict(
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

if sys.platform == "darwin":
    # A windowed onefile build is deprecated on macOS; build a normal .app.
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="DoBetter", **common)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="DoBetter")
    app = BUNDLE(
        coll,
        name="DoBetter.app",
        icon=str(ROOT / "assets" / "icon.png"),
        bundle_identifier="io.github.ecl4ts.chesshelper",
        version=APP_VERSION,
        info_plist={
            "CFBundleShortVersionString": APP_VERSION,
            "NSHighResolutionCapable": True,
        },
    )
else:
    windows = sys.platform == "win32"
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="DoBetter" if windows else "chess-helper",
        runtime_tmpdir=None,
        icon=str(ROOT / "assets" / "icon.ico") if windows else None,
        version=_windows_version_file() if windows else None,
        **common,
    )
