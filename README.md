# Aligera · Vigilante de RAM

**Español** · [English](README.en.md)

Un vigilante para macOS que libera memoria de lo que ya no se usa. Tiene reglas fijas para lo que es seguro cerrar y consulta a Claude (API) en los casos dudosos. Se maneja desde **Aligera**, una app pequeña en la barra de menús.

![Logo de Aligera](icono/logo.png)

## Qué hace

macOS ejecuta `vigilante.py tick` cada minuto, con el panel abierto o cerrado.

1. **Sin presión de memoria** anota qué app está al frente, para saber cuánto lleva cada una sin usarse, y cuándo se usó cada simulador de iOS. **Apaga los simuladores que llevan 30 minutos sin uso**: sin pruebas, casi sin actividad y sin mirarlos en el Simulador. Se puede apagar en «Más detalle → Automático».
2. **Con presión, reglas fijas:**
   - detiene los ayudantes de Gradle y Kotlin sin compilación reciente;
   - apaga los simuladores de iOS sin pruebas recientes y casi sin actividad.
3. **Si sigue la presión, consulta a Claude:** le manda la lista de lo que más ocupa y Claude decide para cada cosa: cerrar, avisar o dejar. Como mucho una consulta cada 30 minutos (120 si no hubo nada que hacer).

Aparte de la memoria, **limpia el disco de los simuladores apagados**. El sistema de cada simulador de iOS acumula fondos de pantalla (`PRBPosterExtensionDataStore`) y registros (`diagnostics`) que pueden sumar decenas de GB, y que él mismo vuelve a crear al encender. Cada 6 horas Aligera mide esas dos carpetas en los simuladores que llevan 30 minutos o más apagados y las borra donde pasan de 1 GB. Las apps instaladas y sus datos quedan igual. Se puede apagar en «Más detalle → Automático».

### Protecciones

Mandan sobre lo que diga Claude:

- Nunca toca las apps de `nunca_tocar` (Claude, Finder, Terminal, Energiza, Monitor de Actividad, Ajustes del Sistema).
- Solo cierra apps con ventana que llevan 30 minutos o más sin usarse, y con el cierre normal de macOS: una app con cambios sin guardar pregunta antes.
- De Xcode, Android Studio, el Simulador y los procesos de fondo (por ejemplo, el emulador de Android) solo avisa.
- No toca un simulador mientras tenga pruebas, ni justo después; si unas pruebas no dicen en qué simulador corren, no toca ninguno. Tampoco detiene los ayudantes de Gradle durante una compilación ni justo después.
- La limpieza de disco solo entra en simuladores apagados, nunca en uno encendido ni en uno que Xcode esté por encender, y vuelve a comprobarlo justo antes de borrar. Solo borra esas dos carpetas: no sigue enlaces ni sale de la carpeta del simulador.

### Qué sale de la Mac

A la API de Claude solo van nombres de apps y procesos, y números: memoria, CPU, minutos sin usar y minutos abierta. No van rutas, argumentos ni identificadores.

Una vez al mes, Aligera pregunta a GitHub cuál es la última versión publicada (se puede apagar; ver abajo). Esa consulta no lleva ningún dato tuyo.

## Instalar

Requisitos: macOS 14 (Sonoma) o más nuevo, en Apple Silicon o Intel, y Python de Apple (viene con las herramientas de línea de comandos; si faltan, Aligera ofrece instalarlas).

1. Descarga `Aligera-<versión>.dmg` de la página de [versiones](../../releases/latest).
2. Ábrelo y arrastra **Aligera** a **Aplicaciones**.
3. Abre Aligera desde Aplicaciones. La app no está firmada por Apple, así que la primera vez macOS la bloquea:
   ve a **Ajustes del Sistema → Privacidad y seguridad**, baja hasta el aviso de Aligera y pulsa **Abrir igualmente**.
4. Aparece el chip de memoria en la barra de menús y se abre el panel. Pulsa **Instalar**.
   Aligera instala su vigilante en `~/Library/Application Support/Aligera`, crea el entorno de Python con el SDK `anthropic` y deja dos arranques automáticos en `~/Library/LaunchAgents`. No pide contraseña.
5. Opcional: en «Más detalle → Claude», pon tu clave de API de Claude para que opine en los casos dudosos. Sin clave, Aligera funciona igual con sus reglas.

La clave se guarda en `clave-api`, con permisos solo para tu usuario, y **nunca va al repositorio** (está en `.gitignore`).

### Versiones nuevas

Una vez al mes, Aligera mira en GitHub si hay una versión nueva. Si la hay, el panel lo avisa con un botón para descargarla y el chip de la barra muestra una flecha (↑). Aligera no descarga ni instala nada por su cuenta.

En el menú «…» del panel puedes buscar en el momento («Buscar versiones nuevas ahora») o apagar la búsqueda mensual.

Cuando instalas una versión nueva de la app, el vigilante se actualiza solo al abrirla. Tus ajustes (`config.json`) no se tocan.

### Desde el código

Para desarrollar: clona el repositorio en `~/.claude/vigilante-ram` y corre `instalar.sh`. Necesita Xcode o sus herramientas de línea de comandos. Si existe esa carpeta, Aligera usa esa copia y no la actualiza nunca desde la app.

```bash
git clone https://github.com/jdsacoto/aligera.git ~/.claude/vigilante-ram
```

```bash
~/.claude/vigilante-ram/instalar.sh
```

Para armar el .dmg: `icono/hacer-dmg.sh` (deja `dist/Aligera-<versión>.dmg`). La versión está en `VERSION`.

## Usar

Desde Aligera: «Liberar ahora», «Ver antes» (simulacro), «Pausar», los interruptores de «Automático» (apagar simuladores sin uso y limpiar su disco), los de Claude y el cuadro de la clave.

Desde la terminal:

| Orden | Qué hace |
|---|---|
| `vigilante-ram estado` | Memoria actual y si el servicio corre |
| `vigilante-ram revisar` | Simulacro: qué cerraría ahora, sin cerrar nada |
| `vigilante-ram revisar --consultar` | Simulacro que además pregunta a Claude |
| `vigilante-ram disco --simular` | Simulacro: qué simuladores apagados limpiaría y cuánto disco liberaría |
| `vigilante-ram disco` | Limpia ya el disco de los simuladores apagados, sin esperar las 6 horas |
| `vigilante-ram pausar [min]` / `reanudar` | Pausa (120 minutos si no se dice) |
| `vigilante-ram registro [líneas]` | Lo último que hizo |
| `vigilante-ram interruptor claude\|cierre\|avisos\|simuladores\|disco [si\|no]` | Ver o cambiar: consultar a Claude, dejarle cerrar apps, notificaciones, apagar simuladores sin uso aunque sobre memoria, limpiar el disco de los simuladores apagados |
| `vigilante-ram ajustes` | Abre `config.json` (umbrales, apps protegidas, modelo) |
| `vigilante-ram iniciar` / `parar` | Enciende o apaga el servicio |
| `vigilante-ram icono abrir\|quitar` | La app de la barra de menús |
| `vigilante-ram pruebas` | Corre las pruebas |

## Archivos

| Archivo | Para qué |
|---|---|
| `vigilante.py` | El programa: reglas, consulta a Claude, protecciones y órdenes |
| `pruebas.py` | Pruebas con dobles; no tocan la Mac ni la API (las de disco borran solo en una carpeta temporal) |
| `config.json` | Ajustes |
| `icono/main.swift` | La app Aligera (SwiftUI) |
| `icono/logo.swift` | Dibuja el logo |
| `icono/compilar.sh` | Compila la app (universal), arma su icono y le mete una copia del vigilante |
| `icono/hacer-dmg.sh` | Arma el .dmg para publicar |
| `instalacion/` | El comando `vigilante-ram`, las plantillas de arranque e `instalar-motor.sh` (lo usa la app) |
| `instalar.sh` | Instalador para desarrollo |
| `VERSION` | Versión de la app y del vigilante |

No se suben: `clave-api`, `estado.json`, `pausa.json` y `venv/`. El registro está en `~/Library/Logs/vigilante-ram.log`.

Después de cambiar `icono/main.swift`:

```bash
~/.claude/vigilante-ram/icono/compilar.sh && launchctl kickstart -k gui/$(id -u)/local.vigilante-ram-icono
```

## Límites

- El uso de cada app se mide una vez por minuto mirando cuál está al frente; un uso de pocos segundos puede no contarse.
- La memoria usada se calcula como en el Monitor de Actividad (total menos caché de archivos y menos lo libre), a partir de `vm_stat`.
- La lista «Quién carga más la memoria» va en porcentaje de lo que piden todos los programas. No va en GB porque la huella de cada proceso cuenta la memoria comprimida a tamaño completo y la suma supera la RAM.
- Cada simulador de iOS sale en su propia fila, con su modelo, el proyecto que lo usa y lo que hace (por ejemplo, «Finanzas · pruebas en curso» o «sin usar hace 12 min»). El proyecto sale de la orden de pruebas de Xcode o de la app abierta dentro del simulador. En «Más detalle» dice cuándo lo apagaría Aligera.
- La limpieza de disco no borra los recursos que cada simulador descarga (`MobileAsset`, unos 2 GB fijos por simulador): se vuelven a descargar al encender, así que borrarlos no ahorra nada. Para recuperar ese espacio hay que borrar los simuladores que ya no se usan. Un simulador limpio vuelve a acumular basura mientras está encendido, y se limpia otra vez cuando pasa de 1 GB.
- El modelo por defecto es `claude-opus-5-5` con esfuerzo «low». Cada consulta cuesta unos céntimos de API.

## Quitar

```bash
vigilante-ram parar; vigilante-ram icono quitar
```

Y borrar `~/Library/Application Support/Aligera` (o `~/.claude/vigilante-ram` si lo instalaste desde el código), la app Aligera, `~/.local/bin/vigilante-ram` y los dos archivos `local.vigilante-ram*.plist` de `~/Library/LaunchAgents`.

## Licencia

[MIT](LICENSE).
