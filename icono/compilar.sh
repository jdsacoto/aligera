#!/bin/zsh
# Compila Aligera (el icono y panel del Vigilante de RAM) y arma la app con su logo.
set -e
AQUI="${0:A:h}"
APP="$HOME/Applications/Aligera.app"
TMP="$(mktemp -d)"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
xcrun swiftc -O -o "$APP/Contents/MacOS/Aligera" "$AQUI/main.swift" -framework AppKit -framework SwiftUI

# Logo: se dibuja con logo.swift y se convierte a los tamaños que pide macOS.
xcrun swift "$AQUI/logo.swift" "$TMP/logo.png"
mkdir "$TMP/Aligera.iconset"
for t in 16 32 128 256 512; do
  sips -z $t $t "$TMP/logo.png" --out "$TMP/Aligera.iconset/icon_${t}x${t}.png" >/dev/null
  sips -z $((t*2)) $((t*2)) "$TMP/logo.png" --out "$TMP/Aligera.iconset/icon_${t}x${t}@2x.png" >/dev/null
done
iconutil -c icns "$TMP/Aligera.iconset" -o "$APP/Contents/Resources/Aligera.icns"
cp "$TMP/logo.png" "$AQUI/logo.png"
rm -rf "$TMP"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.vigilante-ram.icono</string>
  <key>CFBundleName</key><string>Aligera</string>
  <key>CFBundleDisplayName</key><string>Aligera</string>
  <key>CFBundleExecutable</key><string>Aligera</string>
  <key>CFBundleIconFile</key><string>Aligera</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.1</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
</dict>
</plist>
PLIST
codesign --force --sign - "$APP" >/dev/null 2>&1
touch "$APP"
echo "Compilado: $APP"
