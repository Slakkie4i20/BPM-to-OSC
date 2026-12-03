#!/bin/sh
# Builds the app icon from assets/icon-source.png:
#   assets/AppIcon.icon      Icon Composer icon (one full-bleed layer), compiled into the
#                            app's Assets.car by build_mac.sh: the icon macOS 26+ shows
#   assets/BPMSync-1024.png  1024x1024 icon (cut-out artwork, margin, shadow; tools/prep_icon.py)
#   assets/BPMSync.icns      all standard sizes, 16 to 512 @1x and @2x: the DMG and disk icon,
#                            and the app icon on older macOS or when built without Xcode
# Needs the .venv from the README section "macOS". Run it again after changing the source.
set -eu
cd "$(dirname "$0")"
PY=.venv/bin/python
SRC=assets/icon-source.png
PNG=assets/BPMSync-1024.png
ICNS=assets/BPMSync.icns
ICON=assets/AppIcon.icon

if [ ! -x "$PY" ]; then
    echo "No .venv found in $(pwd), see the README section \"macOS\" for setup." >&2
    exit 1
fi

echo "==> $PNG"
"$PY" tools/prep_icon.py "$SRC" "$PNG"

echo "==> $ICON"
rm -rf "$ICON"
mkdir -p "$ICON/Assets"
"$PY" tools/prep_icon.py --layer "$SRC" "$ICON/Assets/art.png"
# dark fill behind the layer; macOS adds the rounded shape, edge highlight and shadow
cat > "$ICON/icon.json" <<'EOF'
{
  "fill" : {
    "solid" : "srgb:0.04000,0.04000,0.05000,1.00000"
  },
  "groups" : [
    {
      "layers" : [
        {
          "image-name" : "art.png",
          "name" : "art"
        }
      ]
    }
  ],
  "supported-platforms" : {
    "squares" : [
      "macOS"
    ]
  }
}
EOF

echo "==> $ICNS"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
iconset="$work/BPMSync.iconset"
mkdir "$iconset"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$PNG" --out "$iconset/icon_${size}x${size}.png" > /dev/null
    double=$((size * 2))
    if [ "$double" -eq 1024 ]; then
        cp "$PNG" "$iconset/icon_${size}x${size}@2x.png"
    else
        sips -z "$double" "$double" "$PNG" --out "$iconset/icon_${size}x${size}@2x.png" > /dev/null
    fi
done
iconutil -c icns "$iconset" -o "$ICNS"

echo "==> Done: $ICNS ($(du -h "$ICNS" | cut -f1)), $(ls "$iconset" | wc -l | tr -d ' ') sizes"
