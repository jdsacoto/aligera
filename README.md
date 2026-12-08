# Aligera · Vigilante de RAM

Un vigilante para macOS que libera memoria de lo que ya no se usa. Tiene reglas fijas para lo que es seguro cerrar y consulta a Claude (API) en los casos dudosos. Se maneja desde **Aligera**, una app pequeña en la barra de menús.

![Logo de Aligera](icono/logo.png)

## Qué hace

macOS ejecuta `vigilante.py tick` cada minuto, con la app de Claude abierta o cerrada.

1. **Sin presión de memoria** solo anota qué app está al frente, para saber cuánto lleva cada una sin usarse.
2. **Con presión, reglas fijas:**
   - detiene los ayudantes de Gradle y Kotlin sin compilación reciente;
   - apaga los simuladores de iOS sin pruebas recientes y casi sin actividad.
3. **Si sigue la presión, consulta a Claude:** le manda la lista de lo que más ocupa y Claude decide para cada cosa: cerrar, avisar o dejar. Como mucho una consulta cada 30 minutos (120 si no hubo nada que hacer).

### Protecciones

Mandan sobre lo que diga Claude:

- Nunca toca las apps de `nunca_tocar` (Claude, Finder, Terminal, Energiza, Monitor de Actividad, Ajustes del Sistema).
- Solo cierra apps con ventana que llevan 30 minutos o más sin usarse, y con el cierre normal de macOS: una app con cambios sin guardar pregunta antes.
- De Xcode, Android Studio, el Simulador y los procesos de fondo (por ejemplo, el emulador de Android) solo avisa.
- No toca simuladores ni ayudantes mientras haya pruebas o compilaciones, ni justo después.

### Qué sale de la Mac

A la API de Claude solo van nombres de apps y procesos, y números: memoria, CPU, minutos sin usar y minutos abierta. No van rutas, argumentos ni identificadores.

## Instalar

Requisitos: macOS, Python 3.9 o superior y Xcode (o sus herramientas de línea de comandos) para compilar la app.

```bash
git clone <este repositorio> ~/.claude/vigilante-ram
```

```bash
~/.claude/vigilante-ram/instalar.sh
```

El instalador crea el entorno de Python con el SDK `anthropic`, enlaza el comando `vigilante-ram` en `~/.local/bin`, compila `~/Applications/Aligera.app`, corre las pruebas y deja dos arranques automáticos en `~/Library/LaunchAgents`.

Después abre Aligera desde el chip de la barra de menús y pon ahí tu clave de API de Claude. La clave se guarda en `clave-api`, con permisos solo para tu usuario, y **nunca va al repositorio** (está en `.gitignore`).

## Usar

Desde Aligera: «Liberar ahora», «Ver antes» (simulacro), «Pausar», los interruptores de Claude y el cuadro de la clave.

Desde la terminal:

| Orden | Qué hace |
|---|---|
| `vigilante-ram estado` | Memoria actual y si el servicio corre |
| `vigilante-ram revisar` | Simulacro: qué cerraría ahora, sin cerrar nada |
| `vigilante-ram revisar --consultar` | Simulacro que además pregunta a Claude |
| `vigilante-ram pausar [min]` / `reanudar` | Pausa (120 minutos si no se dice) |
| `vigilante-ram registro [líneas]` | Lo último que hizo |
| `vigilante-ram interruptor claude\|cierre\|avisos [si\|no]` | Ver o cambiar: consultar a Claude, dejarle cerrar apps, notificaciones |
| `vigilante-ram ajustes` | Abre `config.json` (umbrales, apps protegidas, modelo) |
| `vigilante-ram iniciar` / `parar` | Enciende o apaga el servicio |
| `vigilante-ram icono abrir\|quitar` | La app de la barra de menús |
| `vigilante-ram pruebas` | Corre las pruebas |

## Archivos

| Archivo | Para qué |
|---|---|
| `vigilante.py` | El programa: reglas, consulta a Claude, protecciones y órdenes |
| `pruebas.py` | Pruebas con dobles; no tocan la Mac ni la API |
| `config.json` | Ajustes |
| `icono/main.swift` | La app Aligera (SwiftUI) |
| `icono/logo.swift` | Dibuja el logo |
| `icono/compilar.sh` | Compila la app y arma su icono |
| `instalacion/` | El comando `vigilante-ram` y las plantillas de arranque |
| `instalar.sh` | Instalador |

No se suben: `clave-api`, `estado.json`, `pausa.json` y `venv/`. El registro está en `~/Library/Logs/vigilante-ram.log`.

Después de cambiar `icono/main.swift`:

```bash
~/.claude/vigilante-ram/icono/compilar.sh && launchctl kickstart -k gui/$(id -u)/local.vigilante-ram-icono
```

## Límites

- El uso de cada app se mide una vez por minuto mirando cuál está al frente; un uso de pocos segundos puede no contarse.
- La memoria usada se calcula como en el Monitor de Actividad (total menos caché de archivos y menos lo libre), a partir de `vm_stat`.
- La lista «Quién carga más la memoria» va en porcentaje de lo que piden todos los programas. No va en GB porque la huella de cada proceso cuenta la memoria comprimida a tamaño completo y la suma supera la RAM.
- El modelo por defecto es `claude-opus-5-5` con esfuerzo «low». Cada consulta cuesta unos céntimos de API.

## Quitar

```bash
vigilante-ram parar; vigilante-ram icono quitar
```

Y borrar `~/.claude/vigilante-ram`, `~/Applications/Aligera.app`, `~/.local/bin/vigilante-ram` y los dos archivos `local.vigilante-ram*.plist` de `~/Library/LaunchAgents`.
