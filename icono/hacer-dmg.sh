#!/bin/zsh
# Arma dist/Aligera-<versión>.dmg: la app (universal, con el vigilante dentro),
# un acceso a Aplicaciones para arrastrarla y la licencia.
set -e
RAIZ="${0:A:h:h}"
VERSION="$(cat "$RAIZ/VERSION")"
TMP="$(mktemp -d)"
"$RAIZ/icono/compilar.sh" "$TMP/Aligera/Aligera.app"
ln -s /Applications "$TMP/Aligera/Aplicaciones"
cp "$RAIZ/LICENSE" "$TMP/Aligera/LICENSE.txt"
mkdir -p "$RAIZ/dist"
DMG="$RAIZ/dist/Aligera-$VERSION.dmg"
rm -f "$DMG"
hdiutil create -quiet -volname "Aligera $VERSION" -srcfolder "$TMP/Aligera" -fs HFS+ -format UDZO -ov "$DMG"
rm -rf "$TMP"
shasum -a 256 "$DMG"
