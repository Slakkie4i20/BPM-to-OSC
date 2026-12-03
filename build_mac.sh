#!/bin/sh
# Builds "dist/BPM Sync.app" and dist/BPMSync.dmg on macOS (Apple Silicon).
# Needs the .venv from the README section "macOS".
set -eu
cd "$(dirname "$0")"
ROOT=$(pwd)
PY=.venv/bin/python
APP="dist/BPM Sync.app"
DMG=dist/BPMSync.dmg
ICNS=assets/BPMSync.icns     # disk icon and fallback app icon, made by make_icon.sh
APPICON=assets/AppIcon.icon  # app icon for macOS 26+, compiled into Assets.car with Xcode's actool

if [ ! -x "$PY" ]; then
    echo "No .venv found in $ROOT, see the README section \"macOS\" for setup." >&2
    exit 1
fi
if [ ! -f "$ICNS" ] || [ ! -f "$APPICON/icon.json" ]; then
    echo "$ICNS or $APPICON is missing, run ./make_icon.sh" >&2
    exit 1
fi

echo "==> Installing PyInstaller"
"$PY" -m pip install -q pyinstaller==6.22.3 pyinstaller-hooks-contrib==2026.9

echo "==> Building $APP"
rm -rf build dist
"$PY" -m PyInstaller --noconfirm --clean BPMSync.spec

echo "==> Checking that the bar trigger's pyobjc modules are bundled"
for mod in _CoreGraphics _HIServices; do
    if [ -z "$(find "$APP" -name "$mod.*.so" -print -quit)" ]; then
        echo "ERROR: $mod (pyobjc) is missing from the bundle, see requirements.txt" >&2
        exit 1
    fi
done

echo "==> Checking the app icon"
icon_file=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIconFile" "$APP/Contents/Info.plist")
if ! cmp -s "$ICNS" "$APP/Contents/Resources/$icon_file"; then
    echo "ERROR: the bundle's icon ($icon_file) is not $ICNS" >&2
    exit 1
fi
echo "    $icon_file"

echo "==> Checking that no binary links to Homebrew or the venv"
macho_files=$(mktemp)
bad_links=$(mktemp)
mnt=build/dmg-mount
mounted=
cleanup() {
    rm -f "$macho_files" "$bad_links"
    if [ -n "$mounted" ]; then hdiutil detach -quiet -force "$mnt" || true; fi
}
trap cleanup EXIT
find "$APP" -type f | while read -r f; do
    if file -b "$f" | grep -q Mach-O; then echo "$f"; fi
done > "$macho_files"
while read -r f; do
    # linked libraries (first line is the file itself) and rpaths
    { otool -L "$f" | tail -n +2; otool -l "$f" | awk '/LC_RPATH/ {getline; getline; print}'; } \
        | grep -E "/opt/homebrew|/usr/local/|\.venv|$ROOT" | sed "s|^|$f: |" >> "$bad_links" || true
done < "$macho_files"
if [ -s "$bad_links" ]; then
    cat "$bad_links" >&2
    echo "ERROR: the bundle still references Homebrew or the venv" >&2
    exit 1
fi
echo "    $(wc -l < "$macho_files" | tr -d ' ') Mach-O files, all self-contained"

min_macos=$(while read -r f; do otool -l "$f" | awk '/minos/ {print $2}'; done < "$macho_files" \
    | sort -t. -k1,1n -k2,2n | tail -1)
plist_min=$(/usr/libexec/PlistBuddy -c "Print :LSMinimumSystemVersion" "$APP/Contents/Info.plist")
echo "    highest minimum macOS of the bundled binaries: $min_macos (Info.plist: $plist_min)"
if [ "$min_macos" != "$plist_min" ]; then
    echo "WARNING: update LSMinimumSystemVersion in BPMSync.spec to $min_macos" >&2
fi

echo "==> Adding the macOS 26+ app icon (Assets.car)"
# macOS 26+ shows an app that only has an .icns on a grey plate at some sizes. Without
# Xcode (actool) the app keeps BPMSync.icns: a warning, not an error.
car=build/appicon
rm -rf "$car"
mkdir -p "$car"
icon_problem=
if ! xcrun --find actool > /dev/null 2>&1; then
    icon_problem="actool not found: it comes with Xcode, the Command Line Tools alone don't have it"
elif ! xcrun actool "$APPICON" --compile "$car" --platform macosx --minimum-deployment-target "$plist_min" \
        --app-icon AppIcon --output-partial-info-plist "$car/partial.plist" > "$car/actool.log" 2>&1 \
        || [ ! -f "$car/Assets.car" ] \
        || [ "$(/usr/libexec/PlistBuddy -c "Print :CFBundleIconName" "$car/partial.plist" 2>/dev/null)" != AppIcon ]; then
    icon_problem="actool could not compile $APPICON (Xcode 26 or newer needed), see $car/actool.log"
fi
if [ -z "$icon_problem" ]; then
    cp "$car/Assets.car" "$APP/Contents/Resources/Assets.car"
    /usr/libexec/PlistBuddy -c "Add :CFBundleIconName string AppIcon" "$APP/Contents/Info.plist"
    app_icon="Assets.car (AppIcon), fallback $icon_file"
else
    echo "WARNING: $icon_problem." >&2
    echo "WARNING: the app keeps only $icon_file as its icon. It builds and works normally, but on" >&2
    echo "WARNING: macOS 26+ Finder and the Dock may show the icon small on a grey plate." >&2
    app_icon="$icon_file only (no Assets.car, see the warning above)"
fi
echo "    $app_icon"

echo "==> Signing ad-hoc"
# no hardened runtime (ad-hoc builds can't be notarized), so no audio-input entitlement needed
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

echo "==> Building $DMG"
# the app next to a link to /Applications (drag to install), and the disk icon
stage=build/dmg
rw=build/BPMSync-rw.dmg
rm -rf "$stage" "$rw"
mkdir -p "$stage" "$mnt"
ditto "$APP" "$stage/BPM Sync.app"
ln -s /Applications "$stage/Applications"
cp "$ICNS" "$stage/.VolumeIcon.icns"
hdiutil create -quiet -volname "BPM Sync" -srcfolder "$stage" -ov -format UDRW "$rw"
# the volume only shows .VolumeIcon.icns with the custom icon flag on its root
hdiutil attach -quiet -readwrite -noverify -noautoopen -nobrowse -mountpoint "$mnt" "$rw"
mounted=1
SetFile -a C "$mnt"
hdiutil detach -quiet "$mnt"
mounted=
hdiutil convert -quiet "$rw" -format UDZO -ov -o "$DMG"
rm -f "$rw"
# icon of the .dmg file itself, kept in its resource fork: survives copying on a Mac,
# AirDrop and zip, but most web uploads / downloads drop it (Finder then shows the default)
"$PY" -c 'import sys, AppKit
icon = AppKit.NSImage.alloc().initWithContentsOfFile_(sys.argv[1])
sys.exit(0 if AppKit.NSWorkspace.sharedWorkspace().setIcon_forFile_options_(icon, sys.argv[2], 0) else 1)' "$ICNS" "$DMG"

echo "==> Done: $APP ($(du -sh "$APP" | cut -f1)), $DMG ($(du -h "$DMG" | cut -f1))"
echo "    app icon: $app_icon"
