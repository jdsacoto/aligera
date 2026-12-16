#!/bin/zsh
# Instala el Vigilante de RAM y su app Aligera en esta Mac. Se puede repetir sin problema.
# Antes: clonar el repositorio en ~/.claude/vigilante-ram y tener Xcode (o sus herramientas de línea de comandos).
set -e
setopt pipefail
AQUI="${0:A:h}"
DESTINO="$HOME/.claude/vigilante-ram"
if [[ "$AQUI" != "$DESTINO" ]]; then
  echo "Este repositorio debe estar en $DESTINO. Clónalo ahí y vuelve a correr instalar.sh."
  exit 1
fi

echo "1/5  Entorno de Python, con el SDK de Claude para comparar las reglas"
[[ -x "$DESTINO/venv/bin/python" ]] || python3 -m venv "$DESTINO/venv"
"$DESTINO/venv/bin/python" -c "import anthropic" 2>/dev/null || "$DESTINO/venv/bin/pip" install --quiet anthropic

echo "2/5  Comando vigilante-ram"
mkdir -p "$HOME/.local/bin" "$HOME/Library/LaunchAgents" "$HOME/Applications"
ln -sf "$DESTINO/instalacion/vigilante-ram" "$HOME/.local/bin/vigilante-ram"

echo "3/5  App Aligera"
"$DESTINO/icono/compilar.sh"

echo "4/5  Pruebas"
if ! "$DESTINO/venv/bin/python" "$DESTINO/pruebas.py" 2>&1 | tail -3; then
  echo "Las pruebas fallaron. No se instaló el arranque automático." >&2
  exit 1
fi

echo "5/5  Arranque automático"
for nombre in local.vigilante-ram local.vigilante-ram-icono; do
  sed -e "s#__CARPETA__#$DESTINO#g" -e "s#__APP__#$HOME/Applications/Aligera.app#g" -e "s#__HOME__#$HOME#g" \
    "$DESTINO/instalacion/$nombre.plist" > "$HOME/Library/LaunchAgents/$nombre.plist"
  launchctl bootout "gui/$(id -u)/$nombre" 2>/dev/null && sleep 2 || true
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$nombre.plist"
done

echo "Listo. Abre Aligera desde el chip de la barra de menús. No necesita ninguna clave."
