#!/bin/zsh
# Arma dist/Aligera-<versión>.dmg: la app (universal, con el vigilante dentro),
# un acceso a Aplicaciones para arrastrarla y la licencia.
set -e
setopt pipefail
RAIZ="${0:A:h:h}"
VERSION="$(cat "$RAIZ/VERSION")"
if [[ ! -e "$RAIZ/.git" ]]; then
  echo "Para crear el .dmg hace falta el repositorio de git con los ajustes de fábrica." >&2
  exit 1
fi
if ! git -C "$RAIZ" show HEAD:config.json | cmp -s - "$RAIZ/config.json"; then
  echo "No se creó el .dmg. Comprueba que config.json coincide con los ajustes de fábrica de HEAD." >&2
  exit 1
fi
ETIQUETA="refs/tags/v$VERSION"
if git -C "$RAIZ" show-ref --verify --quiet "$ETIQUETA"; then
  if [[ "$(git -C "$RAIZ" rev-parse "$ETIQUETA^{}")" != "$(git -C "$RAIZ" rev-parse HEAD)" ]]; then
    echo "No se creó el .dmg. La etiqueta v$VERSION ya corresponde a otra revisión. Actualiza VERSION." >&2
    exit 1
  fi
fi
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
