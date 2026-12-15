#!/usr/bin/env bash
# Build TremorLab.app (PyInstaller, windowed) and wrap it in an unsigned .dmg.
#   packaging/build_dmg.sh            # uses python3 on PATH to make .venv-build
#   PYTHON=python3.13 packaging/build_dmg.sh
# Output: dist/TremorLab-<version>-arm64.dmg
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
VENV=.venv-build
ARCH="${TARGET_ARCH:-arm64}"
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' tremorlab/__init__.py)

if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --quiet --upgrade pip
# Only the Qt modules the app uses (Essentials), not WebEngine/Addons, to keep the app small.
"$VENV/bin/python" -m pip install --quiet \
  "numpy>=1.26" "scipy>=1.11" "pandas>=2.1" "pyarrow>=14" "pyserial>=3.5" "PyYAML>=6.0" \
  "PySide6-Essentials>=6.6" "pyqtgraph>=0.13.3" "jinja2>=3.1" "matplotlib>=3.8" \
  "pyinstaller>=6.16"

rm -rf build/TremorLab dist/TremorLab dist/TremorLab.app
TARGET_ARCH="$ARCH" "$VENV/bin/pyinstaller" --noconfirm --clean \
  --distpath dist --workpath build packaging/tremorlab.spec

# Ad-hoc signature so Apple Silicon will run it (not a Developer ID; Gatekeeper still warns).
codesign --force --deep --sign - dist/TremorLab.app

DMG="dist/TremorLab-${VERSION}-${ARCH}.dmg"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
cp -R dist/TremorLab.app "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -volname "TremorLab ${VERSION}" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null

MINOS=$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' dist/TremorLab.app/Contents/Info.plist 2>/dev/null || echo "?")
echo "Built $DMG ($(du -h "$DMG" | cut -f1)), LSMinimumSystemVersion=$MINOS"
