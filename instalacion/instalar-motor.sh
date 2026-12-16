#!/bin/zsh
# Instala o actualiza el vigilante de Aligera desde la copia que viene dentro de la app.
# Lo ejecuta Aligera.app al pulsar «Instalar» (y en silencio al actualizarse).
#
#   instalar-motor.sh <carpeta-destino> <ruta-de-Aligera.app> [--sin-arranque]
#
# --sin-arranque: no toca launchd (para pruebas).
# Códigos de salida: 0 bien · 3 falta Python de Apple · 4 la app no está en una carpeta fija · 1 otro error.
set -eu
MOTOR="${0:A:h:h}"          # Aligera.app/Contents/Resources/motor
DESTINO="${1:?falta la carpeta de destino}"
APP="${2:?falta la ruta de la app}"
ARRANQUE=1
[[ "${3:-}" == "--sin-arranque" ]] && ARRANQUE=0
# Seguro para pruebas: con ALIGERA_SIN_ARRANQUE en el entorno tampoco se toca launchd.
[[ -n "${ALIGERA_SIN_ARRANQUE:-}" ]] && ARRANQUE=0

case "$APP" in
  */AppTranslocation/*|/Volumes/*) echo "Mueve Aligera a Aplicaciones y ábrela desde ahí."; exit 4 ;;
esac

# Nunca pisar una copia de desarrollo (un repositorio git).
if [[ -d "$DESTINO/.git" ]]; then
  echo "En $DESTINO hay un repositorio de desarrollo: no lo actualizo desde la app."
  exit 0
fi

echo "1/4  Archivos del vigilante"
mkdir -p "$DESTINO/instalacion" || exit 1
# reglas.py va primero: el vigilante lo necesita, y macOS puede ejecutarlo en medio de la copia.
cp -f "$MOTOR/reglas.py" "$DESTINO/" || exit 1
cp -f "$MOTOR/vigilante.py" "$MOTOR/disco.py" "$MOTOR/pruebas.py" "$DESTINO/" || exit 1
cp -f "$MOTOR/instalacion/"* "$DESTINO/instalacion/" || exit 1
chmod +x "$DESTINO/instalacion/vigilante-ram" "$DESTINO/instalacion/instalar-motor.sh"
# Los ajustes del usuario no se pisan nunca.
[[ -f "$DESTINO/config.json" ]] || cp "$MOTOR/config.json" "$DESTINO/config.json"

echo "2/4  Python"
if [[ ! -x "$DESTINO/venv/bin/python" ]]; then
  # Python de Apple: viene con las herramientas de línea de comandos (xcode-select --install).
  if ! xcode-select -p >/dev/null 2>&1 || ! /usr/bin/python3 -c "import venv" >/dev/null 2>&1; then
    echo "Falta Python de Apple: instala las herramientas de línea de comandos."
    exit 3
  fi
  /usr/bin/python3 -m venv "$DESTINO/venv" || exit 1
fi
# Aligera decide con sus reglas y no necesita nada más. El SDK de Claude solo sirve para comparar
# las reglas con Claude, a quien ya había guardado su clave de la API.
if [[ -s "$DESTINO/clave-api" ]]; then
  "$DESTINO/venv/bin/python" -c "import anthropic" 2>/dev/null \
    || "$DESTINO/venv/bin/pip" install --quiet --disable-pip-version-check anthropic \
    || echo "Aviso: no pude instalar el SDK de Claude; las reglas funcionan igual. Se reintenta en la próxima actualización."
fi

echo "3/4  Comando vigilante-ram"
mkdir -p "$HOME/.local/bin"
ln -sf "$DESTINO/instalacion/vigilante-ram" "$HOME/.local/bin/vigilante-ram"

echo "4/4  Arranque automático"
AGENTES="$HOME/Library/LaunchAgents"
mkdir -p "$AGENTES" "$HOME/Library/Logs"
for nombre in local.vigilante-ram local.vigilante-ram-icono; do
  sed -e "s#__CARPETA__#$DESTINO#g" -e "s#__APP__#$APP#g" -e "s#__HOME__#$HOME#g" \
    "$DESTINO/instalacion/$nombre.plist" > "$AGENTES/$nombre.plist" || exit 1
done
if (( ARRANQUE )); then
  # El vigilante arranca ya; la app ya está abierta, así que su arranque queda para el próximo inicio de sesión.
  launchctl bootout "gui/$(id -u)/local.vigilante-ram" 2>/dev/null && sleep 1
  launchctl bootstrap "gui/$(id -u)" "$AGENTES/local.vigilante-ram.plist" || exit 1
fi
cp -f "$MOTOR/VERSION" "$DESTINO/VERSION" || exit 1
echo "Listo."
