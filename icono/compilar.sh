#!/bin/zsh
# Compila Aligera (el icono y panel del Vigilante de RAM) y arma la app con su logo
# y con una copia del vigilante dentro (Contents/Resources/motor), para instalarlo desde la app.
#   compilar.sh            -> ~/Applications/Aligera.app
#   compilar.sh <ruta.app> -> otra ruta (la usa hacer-dmg.sh)
set -e
AQUI="${0:A:h}"
RAIZ="${AQUI:h}"
APP="${1:-$HOME/Applications/Aligera.app}"
VERSION="$(cat "$RAIZ/VERSION")"
TMP="$(mktemp -d)"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# Universal (Apple Silicon e Intel), para macOS 14 o más nuevo.
for arq in arm64 x86_64; do
  xcrun swiftc -O -target "$arq-apple-macos14.0" -o "$TMP/Aligera-$arq" "$AQUI/main.swift" "$AQUI/disco.swift" "$AQUI/medidores.swift" \
    -framework AppKit -framework SwiftUI -framework IOKit
done
lipo -create "$TMP/Aligera-arm64" "$TMP/Aligera-x86_64" -output "$APP/Contents/MacOS/Aligera"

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

# El vigilante que la app instala.
MOTOR="$APP/Contents/Resources/motor"
rm -rf "$MOTOR"
mkdir -p "$MOTOR/instalacion"
cp "$RAIZ/vigilante.py" "$RAIZ/reglas.py" "$RAIZ/disco.py" "$RAIZ/pruebas.py" "$RAIZ/VERSION" "$MOTOR/"
if [[ -e "$RAIZ/.git" ]]; then
  # La app lleva los ajustes de fábrica, aunque aquí se usen otros.
  git -C "$RAIZ" show HEAD:config.json > "$MOTOR/config.json"
else
  cp "$RAIZ/config.json" "$MOTOR/config.json"
fi
cp "$RAIZ/instalacion/vigilante-ram" "$RAIZ/instalacion/instalar-motor.sh" \
   "$RAIZ/instalacion/local.vigilante-ram.plist" "$RAIZ/instalacion/local.vigilante-ram-icono.plist" "$MOTOR/instalacion/"
chmod +x "$MOTOR/instalacion/vigilante-ram" "$MOTOR/instalacion/instalar-motor.sh"

cat > "$APP/Contents/Info.plist" <<PLIST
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
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHumanReadableCopyright</key><string>© 2026 jdsacoto · Licencia MIT</string>
</dict>
</plist>
PLIST
codesign --force --deep --sign - "$APP" >/dev/null 2>&1
touch "$APP"
echo "Compilado: $APP ($VERSION)"
