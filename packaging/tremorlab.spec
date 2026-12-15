# PyInstaller spec for TremorLab.app (macOS, windowed). Build with packaging/build_dmg.sh.
import os
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "tremorlab" / "__init__.py").read_text()).group(1)

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "tremorlab" / "protocols"), "tremorlab/protocols")],
    hiddenimports=collect_submodules("tremorlab")
    + ["matplotlib.backends.backend_agg", "matplotlib.backends.backend_svg"],
    excludes=[
        "tkinter", "pytest", "IPython", "PyQt5", "PyQt6", "PySide2",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQuick",
        "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtPdf",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TremorLab",
    console=False,
    target_arch=os.environ.get("TARGET_ARCH", "arm64"),
    codesign_identity=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="TremorLab")
app = BUNDLE(
    coll,
    name="TremorLab.app",
    icon=None,
    bundle_identifier="org.tremorlab.app",
    version=VERSION,
    info_plist={
        "CFBundleName": "TremorLab",
        "CFBundleDisplayName": "TremorLab",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "NSHighResolutionCapable": True,
        # numpy/scipy arm64 wheels and Qt 6.12 need macOS 14 (Sonoma) or later.
        "LSMinimumSystemVersion": "14.0",
        "LSApplicationCategoryType": "public.app-category.medical",
    },
)
