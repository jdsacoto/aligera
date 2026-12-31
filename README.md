# Aligera · Vigilante de RAM

**Español** · [English](README.en.md)

Un vigilante para macOS que libera memoria de lo que ya no se usa. Decide con reglas fijas, en tu Mac: no necesita cuenta, clave ni internet. Se maneja desde **Aligera**, una app pequeña en la barra de menús.

![Logo de Aligera](icono/logo.png)

## Qué hace

macOS ejecuta `vigilante.py tick` cada minuto, con el panel abierto o cerrado.

1. **Sin presión de memoria** anota qué app está al frente, para saber cuánto lleva cada una sin usarse, y cuándo se usó cada simulador de iOS. **Apaga los simuladores que llevan 30 minutos sin uso**, sin pruebas, casi sin actividad y sin mirarlos en el Simulador. Cierra los emuladores de Android tras **60 minutos observados sin uso** y los ayudantes de Codex tras **30 minutos**. Estas reglas se pueden apagar en «Más detalle → Automático».
2. **Con presión, reglas fijas:**
   - detiene los ayudantes de Gradle y Kotlin sin compilación reciente;
   - apaga los simuladores de iOS sin pruebas recientes y casi sin actividad;
   - cierra los emuladores de Android tras **30 minutos observados sin uso** y los ayudantes de Codex tras **10 minutos**. «Liberar ahora» usa también estos límites, salvo durante una pausa.
3. **Si sigue la presión, las reglas de apps:** cierra la app más grande que llevas una hora en la Mac sin abrir y avisa de lo que no debe cerrar sola (ver «Apps y procesos de fondo»).

Aparte de la memoria, **limpia el disco de los simuladores apagados**. El sistema de cada simulador de iOS acumula fondos de pantalla (`PRBPosterExtensionDataStore`) y registros (`diagnostics`) que pueden sumar decenas de GB, y que él mismo vuelve a crear al encender. Cada 6 horas Aligera mide esas dos carpetas en los simuladores que llevan 30 minutos o más apagados y las borra donde pasan de 1 GB. Las apps instaladas y sus datos quedan igual. Se puede apagar en «Más detalle → Automático».

### Emuladores de Android

El panel muestra una fila por emulador con el nombre del dispositivo virtual y su actividad. Si Android dejó de responder, también lo indica. Abre «Más detalle» para ver cuándo se cerrará. Para cerrarlo tú, pulsa «Cerrar» en su fila y confirma en el panel. Se puede perder lo que estuviera haciendo dentro del emulador. Claude y tus proyectos siguen abiertos. El cierre manual también funciona durante una pausa o con los ajustes dañados.

Cada minuto Aligera observa los toques y teclas dentro de Android, los bytes que pasan por su conexión ADB y la CPU media del emulador. Un Android en reposo no mueve ni un byte por ADB; una captura o una instalación sí, y Aligera descuenta los de su propia consulta. Hay dos clases de señales:

- **Firmes**, que ponen a cero el tiempo sin uso: verlo por primera vez, un toque o una tecla dentro de Android, y tener delante su ventana o Android Studio con alguien usando la Mac.
- **Débiles**, que pueden venir de algo que quedó abierto: el tráfico de ADB, un cliente de ADB o de Gradle, y una CPU media superior al 40 % de un núcleo (un Android quieto suele consumir entre el 10 y el 20 %). Protegen hasta tres horas después de la última señal firme. Un trabajo más largo sin ningún toque deja de protegerlo.

Si Android dejó de responder, ni su ventana ni las órdenes atascadas ni la CPU lo protegen. Los intervalos de más de cinco minutos entre muestras, por ejemplo durante el reposo de la Mac, quedan fuera del tiempo sin uso. Aligera consulta el servidor ADB local solo si ya está en marcha, en el puerto 5037. Para otro puerto, añade `ANDROID_ADB_SERVER_PORT` en `EnvironmentVariables` de `~/Library/LaunchAgents/local.vigilante-ram.plist` y reinicia el servicio: exportarla en la terminal no basta. Si el servidor no está disponible, sigue usando las otras señales. Si no puede saber en qué puerto está el emulador, no lo cierra solo; queda el botón «Cerrar».

El panel indica «no responde» cuando ADB informa que el dispositivo está desconectado (`device offline`) o se agota el plazo de cinco segundos con la conexión ya establecida. Si el servidor desconoce el dispositivo o pide autorización, el estado de Android queda sin determinar. Los simulacros de «Ver antes», `estado` y `revisar` consultan la última muestra guardada. Puedes repetirlos mientras esperas memoria sin generar actividad dentro de Android.

En «Automático», «Cerrar emuladores de Android sin uso» controla la regla. En `config.json`, `reglas.emulador` activa el seguimiento y el cierre, y `emulador_sin_presion` permite cerrar también cuando sobra memoria. El umbral de CPU se ajusta con `emulador_max_cpu` (40 % de un núcleo) y el límite de las señales débiles con `emulador_horas_sin_toques` (3 horas). Los tiempos de cierre se ajustan con `emulador_min_minutos` (30) y `emulador_minutos_sin_uso` (60). Antes de cerrar, Aligera comprueba de nuevo el uso y la identidad. Primero pide al emulador que salga y espera hasta 30 segundos para que pueda guardar su instantánea. Si sigue vivo, envía SIGTERM y espera 10 segundos. Por último envía SIGKILL y espera 5 segundos. Si sobrevive, Aligera deja el motivo en el registro y espera 30 minutos antes de volver a intentarlo.

### Ayudantes de Codex

El complemento de Codex para Claude Code deja un ayudante abierto por cada carpeta donde trabaja. El panel muestra la memoria de estos ayudantes aparte de la de ChatGPT. Si vuelves a necesitar uno, el complemento lo abre solo. Las conversaciones siguen en disco.

Aligera los cierra tras **30 minutos observados sin uso**, o **10** con poca memoria o con «Liberar ahora». En pausa sigue observando sin cerrar. Los intervalos de más de cinco minutos no suman tiempo sin uso.

Un ayudante sigue abierto si tiene un cliente conectado, aún depende de la tarea que lo abrió, supera el 5 % de CPU en conjunto o tiene trabajo en marcha, **incluido un servidor MCP propio**. La CPU acumulada revela tareas entre revisiones. Antes de cerrar, Aligera vuelve a comprobar la identidad y el uso. Si no puede verificar las conexiones, lo deja abierto.

«Automático → Cerrar ayudantes de Codex sin uso» controla `reglas.codex` en `config.json`. Este ajuste y `codex_sin_presion` vienen activados. Con el segundo en `false`, solo se cierran con poca memoria o con «Liberar ahora». Ajusta los plazos con `codex_minutos_sin_uso` (30) y `codex_min_minutos` (10), y el porcentaje de CPU con `codex_max_cpu` (5.0).

### Medidores

La tarjeta «Tu Mac ahora» muestra el **procesador**, la **gráfica**, la **RAM** y la **temperatura**, cada uno con una línea de los últimos 10 minutos. Al pasar el ratón por la línea, la cifra dice lo que había en ese momento. Con «Más detalle» aparecen además los núcleos rápidos y los de bajo consumo, el punto más caliente del procesador, los ventiladores, el consumo en vatios, la batería, la temperatura del disco y la velocidad del disco y de la red.

Se actualiza cada 2 segundos con el panel abierto y cada 15 con el panel cerrado. Todo se lee en tu Mac, sin contraseña, y nada de esto se guarda: las líneas empiezan de cero al abrir Aligera. Los medidores solo miran; no cambian la velocidad de los ventiladores ni cierran nada.

### Análisis del disco

La tarjeta «Disco» del panel muestra el espacio libre, tiene el botón «Analizar» y abre la ventana «Disco», donde se hace todo lo demás con botones. El análisis solo mira (tarda unos minutos) y dice **qué ocupa el disco y qué es cada cosa**: compilaciones y símbolos de Xcode, simuladores, proyectos y sus carpetas de compilación, chats guardados de Claude Code, descargas, apps y cachés. Después reparte lo que encontró en cuatro grupos:

| Grupo | Qué entra | Qué hace Aligera |
|---|---|---|
| **Aligera puede limpiarlo sola** | Lo que se vuelve a crear solo: compilaciones de Xcode sin uso hace 14 días o de proyectos que ya no están en el disco, y símbolos de dispositivos de versiones anteriores (de cada dispositivo se queda la más nueva) | Lo borra con el botón «Limpiar lo seguro» |
| **Te recomiendo borrarlo; decides tú** | Proyectos viejos que están completos en su repositorio en internet, carpetas de trabajo (worktrees) viejas y sin cambios, carpetas `build`, `node_modules` y parecidas de proyectos quietos, chats de hace más de 30 días, descargas grandes sin abrir, simuladores sin uso, cachés grandes, símbolos de un dispositivo que ya se actualizó a una versión más nueva y apps grandes sin señales de uso | Pide un sí por cada cosa. Lo que no se vuelve a crear va a la Papelera |
| **Ocupa, pero no lo borres todavía** | Proyectos viejos con commits sin subir, cambios sin guardar o apartados con «stash», o sin una copia completa en internet. También los que tienen submódulos o archivos Git LFS, o cuyo estado no se pudo leer con git | Explica por qué conviene conservarlos |
| **En uso** | Lo que se tocó hace poco | Solo lo muestra |

Para decir que un proyecto «está completo en internet», solo cuenta un repositorio con una dirección de internet (`https://`, `ssh://`, `git://` o `usuario@host:ruta`). Una carpeta del mismo disco no cuenta.

Aligera consulta ese repositorio con `git ls-remote` y comprueba que tiene los commits de todas las ramas locales. Si hace falta, descarga solo los commits, sin los archivos del proyecto, a una carpeta temporal que luego borra. Sin conexión no recomienda borrar el proyecto. Antes de borrarlo, siempre vuelve a preguntar al repositorio.

Para saber si un iPhone o iPad ya se actualizó, le pregunta a Xcode qué dispositivos conoce y en qué versión están (`devicectl`). Si no puede saberlo, deja los símbolos como estaban.

Una app grande sin señales de uso se puede llevar a la Papelera desde Aligera, con tu sí; sus datos y ajustes se quedan en la Mac. Solo lo hace con una app suelta dentro de Aplicaciones. Nunca con la propia Aligera, con las apps de tu lista de protegidas, con una app abierta ni con una carpeta que tiene varias apps: esas solo las señala. Si macOS pide tu contraseña para moverla, te lo dice y la arrastras tú desde el Finder.

#### La ventana «Disco»

Se abre con «Abrir la ventana de Disco», en la tarjeta «Disco» del panel. Tiene:

- **Arriba**, el espacio libre, una barra con lo que ocupa cada zona y el botón «Analizar de nuevo».
- **Resumen**: los cuatro grupos, con cuánto suma cada uno, y las zonas del disco de mayor a menor.
- **Una lista por grupo y otra por zona** (Proyectos, Apps, Simuladores, Xcode, Claude, Descargas, Cachés). Cada cosa dice qué es, cuánto ocupa, la recomendación y dónde está, con «Mostrar en el Finder» y, si se puede borrar, «Borrar…» o «A la Papelera…». Las casillas sirven para elegir varias y borrarlas juntas, y hay un buscador en las listas largas.
- **Antes de borrar**, un cuadro que separa lo que se borra del todo de lo que va a la Papelera y pide el sí. Después dice qué hizo con cada cosa y qué dejó sin tocar, y por qué.
- **Lo que se ha hecho**: los análisis y los borrados, sacados del registro.
- **Ajustes**: los días de cada regla, el tamaño mínimo, si pregunta al repositorio en internet por cada proyecto y las carpetas donde busca proyectos (solo dentro de tu carpeta personal: fuera de ella Aligera no borra nada), con «Volver a los de fábrica».

Los umbrales (días y tamaños) y las carpetas donde busca proyectos se cambian ahí o con `vigilante-ram disco ajuste` y `disco carpeta`. Quedan en `config.json`, dentro de `"disco"`; un valor igual al de fábrica no se guarda. Los de fábrica están al principio de `disco.py`.

### Apps y procesos de fondo

Cuando falta memoria y lo anterior no alcanza, Aligera mira lo que más ocupa. **Cierra una app sola** si se cumple todo esto:

- pasaste **60 minutos en la Mac sin abrirla**. El tiempo en que nadie toca el teclado ni el ratón no cuenta: si te vas a dormir, por la mañana todo sigue abierto;
- lleva 30 minutos casi sin CPU, contando sus ayudantes;
- no tiene una ventana a la vista en ninguna pantalla, aunque esté en otro monitor o en Split View. Cuenta si se ve al menos una cuarta parte, y el rato a la vista vale como uso;
- no mantiene despierta la Mac, como hace quien reproduce, graba, llama o descarga;
- ocupa 500 MB o más;
- no abrió otros programas que se cortarían con ella, como una consola o un servidor;
- no es un navegador ni un correo (los reconoce por los enlaces que abren), ni un chat, reproductor, juego, app de finanzas, máquina virtual, terminal o herramienta de desarrollo conocidos o que se declaren así. De esas solo avisa, si ocupan 1 GB o más.

Cierra una por revisión, la más grande, y sigue tres minutos después si todavía falta memoria. «Liberar ahora» usa las mismas reglas con 30 minutos en vez de 60 y puede cerrar varias. Si hay un 35 % o más de memoria disponible y macOS no marca falta de memoria, no cierra apps.

**Aprende de ti, en tu Mac.** Si vuelves a abrir una app antes de 30 minutos, no la cierra sola durante 7 días (14 la segunda vez, y así). Si una no quiso cerrarse, por ejemplo porque preguntó por cambios sin guardar, no insiste en un día.

De un **proceso de fondo** que lleva 2 horas sin hacer nada y ocupa 500 MB o más, solo avisa, una vez al día. Unas pruebas o una compilación en marcha no se tocan ni se avisan. Los avisos no se repiten antes de 4 horas y esperan a que estés delante.

El cierre se apaga en «Más detalle → Automático → Cerrar apps que no estás usando»; entonces solo avisa. Los números de fábrica están al principio de `reglas.py`. Para cambiar uno, añádelo a tu `config.json`, por ejemplo `"apps": {"minutos_presente": 90}`. Con `"reglas": {"apps": false}` se apaga todo el apartado.

Para saber qué usas, la app de la barra anota cuándo estuvo al frente cada app (`frentes.json`, que olvida lo de hace más de dos días).

### Mejorar las reglas

Cada situación queda en un diario, `aprendizaje.jsonl`: qué ocupaba la memoria, qué decidió cada regla y qué pasó después. `vigilante-ram aprender` lo resume. Cada registro dice con qué reglas y ajustes se decidió, así que tras un cambio el resumen empieza de nuevo; con `--todo` cuenta también los anteriores.

Quien desarrolla Aligera puede comparar además esas decisiones con las de Claude. Hacen falta las dos cosas: la copia de desarrollo (este repositorio clonado) y una clave propia de la API, que se pone en «Más detalle → Mejorar las reglas» y se guarda en `clave-api`, con permisos solo para tu usuario. **Claude no cierra ni avisa nada**: su respuesta se anota junto a la de las reglas para ver en qué no coinciden. Solo se le consulta en los casos dudosos, como mucho cada 30 minutos (120 si coincidió). El modelo por defecto es `claude-opus-5-5` con esfuerzo «low».

En ese caso, a la API van los nombres de las apps y, de los demás procesos, el del ejecutable (de un intérprete como Node o Python, también el nombre del guion); cifras de memoria, CPU y minutos; la categoría de cada app, si tiene una ventana a la vista, si mantiene despierta la Mac y si abrió otros programas; la hora, la app que está al frente, los minutos sin teclado ni ratón, si hay pruebas de Xcode y cuántos chats de Claude Code hay y cuánto ocupan. No van rutas, argumentos ni identificadores.

### Protecciones

Mandan sobre todas las reglas:

- Si `config.json` tiene un error, el panel te avisa. Aligera conserva el archivo sin sobrescribirlo y suspende todas las acciones automáticas hasta que lo arregles.
- Nunca toca las apps de `nunca_tocar` (Claude, Finder, Terminal, Energiza, Monitor de Actividad, Ajustes del Sistema).
- Solo cierra apps con ventana que llevan 30 minutos o más sin usarse, y con el cierre normal de macOS: una app con cambios sin guardar pregunta antes.
- Solo avisa, y nunca cierra, Xcode, Android Studio, el Simulador, lo que añadas a `solo_avisar` y los procesos de fondo. Los emuladores de Android y los ayudantes de Codex tienen sus propias reglas.
- No toca un simulador mientras tenga pruebas, ni justo después; si unas pruebas no dicen en qué simulador corren, no toca ninguno. Tampoco detiene los ayudantes de Gradle durante una compilación ni justo después.
- La limpieza de disco solo entra en simuladores apagados, nunca en uno encendido ni en uno que Xcode esté por encender, y vuelve a comprobarlo justo antes de borrar. Solo borra esas dos carpetas: no sigue enlaces ni sale de la carpeta del simulador.
- El análisis del disco no borra nada. Si el análisis cambió desde que lo viste, Aligera cancela el borrado. También vuelve a comprobar cada cosa justo antes de borrarla. Si ha cambiado, la deja donde está.
- Nunca toca la carpeta `memory` de los chats, un proyecto con algo sin subir, una compilación mientras hay otra en marcha, una app abierta o protegida, ni nada fuera de los sitios que el propio análisis revisa. No sigue enlaces.
- De CocoaPods solo ofrece borrar el índice público (`trunk` y `master`). Los repositorios de especificaciones privados se conservan.

### Qué sale de la Mac

Nada de lo que usas. Las reglas deciden en tu Mac, y lo que anotan (`estado.json`, `frentes.json` y el diario `aprendizaje.jsonl`) se queda en la carpeta del vigilante.

La excepción es la Mac de quien mejora las reglas, con su propia clave (ver «Mejorar las reglas»).

Una vez al mes, Aligera pregunta a GitHub cuál es la última versión publicada (se puede apagar; ver abajo). Esa consulta no lleva ningún dato tuyo.

El informe del disco queda en `disco.json`, en la carpeta del vigilante. No se envía a ningún servicio. Para comprobar los proyectos viejos, Aligera solo se conecta a sus repositorios en internet con las credenciales de git que ya tengas.

## Instalar

Requisitos: macOS 14 (Sonoma) o más nuevo, en Apple Silicon o Intel, y Python de Apple (viene con las herramientas de línea de comandos; si faltan, Aligera ofrece instalarlas).

1. Descarga `Aligera-<versión>.dmg` de la página de [versiones](../../releases/latest).
2. Ábrelo y arrastra **Aligera** a **Aplicaciones**.
3. Abre Aligera desde Aplicaciones. La app no está firmada por Apple, así que la primera vez macOS la bloquea:
   ve a **Ajustes del Sistema → Privacidad y seguridad**, baja hasta el aviso de Aligera y pulsa **Abrir igualmente**.
4. Aparece el chip de memoria en la barra de menús y se abre el panel. Pulsa **Instalar**.
   Aligera instala su vigilante en `~/Library/Application Support/Aligera`, crea su entorno de Python y deja dos arranques automáticos en `~/Library/LaunchAgents`. No pide contraseña ni clave.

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

Desde Aligera puedes usar «Liberar ahora», «Ver antes» (simulacro), «Pausar», la tarjeta «Disco» («Analizar», «Limpiar lo seguro» y un botón por cada recomendación), su ventana «Disco» (listas, borrado con confirmación, historial y ajustes) y los interruptores de «Automático» (cerrar apps, emuladores de Android y ayudantes de Codex sin uso, apagar simuladores de iOS sin uso y limpiar su disco).

Desde la terminal:

| Orden | Qué hace |
|---|---|
| `vigilante-ram estado` | Memoria actual y si el servicio corre |
| `vigilante-ram cerrar emulador [--id <identidad>] [--json]` | Cierra el emulador indicado. Sin identidad cierra el único abierto o, si hay varios, muestra sus nombres e identidades para elegir |
| `vigilante-ram revisar` | Simulacro: qué cerraría ahora y qué regla decide sobre cada cosa, sin cerrar nada |
| `vigilante-ram aprender [--todo] [--json]` | Resumen del diario: qué decidió cada regla, qué pasó después y en qué discrepa Claude |
| `vigilante-ram revisar --consultar` | Simulacro que compara las reglas con Claude (para mejorarlas; pide tu clave) |
| `vigilante-ram disco --simular` | Simulacro: qué simuladores apagados limpiaría y cuánto disco liberaría |
| `vigilante-ram disco` | Limpia ya el disco de los simuladores apagados, sin esperar las 6 horas |
| `vigilante-ram disco analizar` | Analiza el disco (solo mira) y guarda el informe |
| `vigilante-ram disco informe [--todo]` | Muestra el último informe; con `--todo`, también lo que está en uso y el id de cada cosa |
| `vigilante-ram disco aplicar seguro` | Borra lo que Aligera puede limpiar sola |
| `vigilante-ram disco aplicar <id>…` | Borra o lleva a la Papelera lo indicado, tras volver a comprobarlo |
| `vigilante-ram disco ajustes` | Muestra los ajustes del análisis y cuáles cambiaste |
| `vigilante-ram disco ajuste <clave> <valor>\|fabrica` | Cambia un umbral (por ejemplo `dias_proyecto 60`) o lo devuelve al de fábrica; `disco ajuste fabrica` los devuelve todos |
| `vigilante-ram disco carpeta agregar\|quitar <carpeta>` | Agrega o quita una carpeta donde buscar proyectos |
| `vigilante-ram pausar [min]` / `reanudar` | Pausa (120 minutos si no se dice) |
| `vigilante-ram registro [líneas]` | Lo último que hizo |
| `vigilante-ram interruptor claude\|cierre\|avisos\|simuladores\|emulador\|codex\|disco [si\|no]` | Ver o cambiar la comparación con Claude, el cierre de apps sin uso, las notificaciones, el apagado de simuladores sin uso aunque sobre memoria, el cierre de emuladores de Android o ayudantes de Codex sin uso y la limpieza del disco de los simuladores apagados |
| `vigilante-ram ajustes` | Abre `config.json` (umbrales, apps protegidas, modelo) |
| `vigilante-ram iniciar` / `parar` | Enciende o apaga el servicio |
| `vigilante-ram icono abrir\|quitar` | La app de la barra de menús |
| `vigilante-ram pruebas` | Corre las pruebas |

## Archivos

| Archivo | Para qué |
|---|---|
| `vigilante.py` | El programa: medidas, reglas de desarrollo, protecciones y órdenes |
| `reglas.py` | Las reglas de apps y procesos de fondo, lo que aprende y el diario |
| `disco.py` | El análisis del disco: qué ocupa, qué es cada cosa y qué se puede borrar. Solo se carga con las órdenes `disco analizar`, `informe`, `aplicar`, `ajustes`, `ajuste` y `carpeta` |
| `pruebas.py` | Pruebas con dobles; no tocan la Mac ni la API (las de disco borran solo en una carpeta temporal) |
| `config.json` | Ajustes |
| `icono/main.swift` | La app Aligera (SwiftUI) |
| `icono/disco.swift` | La ventana «Disco» de la app |
| `icono/medidores.swift` | Los medidores: procesador, gráfica, RAM, temperatura y lo demás |
| `icono/logo.swift` | Dibuja el logo |
| `icono/compilar.sh` | Compila la app (universal), arma su icono y le mete una copia del vigilante |
| `icono/hacer-dmg.sh` | Arma el .dmg para publicar |
| `instalacion/` | El comando `vigilante-ram`, las plantillas de arranque e `instalar-motor.sh` (lo usa la app) |
| `instalar.sh` | Instalador para desarrollo |
| `VERSION` | Versión de la app y del vigilante |

No se suben: `clave-api`, `estado.json`, `pausa.json`, `aprendizaje.jsonl` (el diario, con los nombres de tus apps), `frentes.json` (cuándo usaste cada una), `disco.json` (el informe del disco, con rutas tuyas) y `venv/`. El registro está en `~/Library/Logs/vigilante-ram.log`.

Después de cambiar `icono/main.swift`, `icono/disco.swift` o `icono/medidores.swift`:

```bash
~/.claude/vigilante-ram/icono/compilar.sh && launchctl kickstart -k gui/$(id -u)/local.vigilante-ram-icono
```

## Límites

- El uso de cada app se anota al momento mientras Aligera está en la barra de menús. Si la cierras, se mira una vez por minuto y un uso de pocos segundos puede no contarse.
- La memoria usada se calcula como en el Monitor de Actividad (total menos caché de archivos y menos lo libre), a partir de `vm_stat`.
- La lista «Quién carga más la memoria» va en porcentaje de lo que piden todos los programas. No va en GB porque la huella de cada proceso cuenta la memoria comprimida a tamaño completo y la suma supera la RAM.
- Cada simulador de iOS sale en su propia fila, con su modelo, el proyecto que lo usa y lo que hace (por ejemplo, «Finanzas · pruebas en curso» o «sin usar hace 12 min»). El proyecto sale de la orden de pruebas de Xcode o de la app abierta dentro del simulador. En «Más detalle» dice cuándo lo apagaría Aligera.
- La limpieza de disco no borra los recursos que cada simulador descarga (`MobileAsset`, unos 2 GB fijos por simulador): se vuelven a descargar al encender, así que borrarlos no ahorra nada. Para recuperar ese espacio hay que borrar los simuladores que ya no se usan. Un simulador limpio vuelve a acumular basura mientras está encendido, y se limpia otra vez cuando pasa de 1 GB.
- El análisis del disco busca proyectos en `~/Developer`, `~/Documents`, `~/Desktop` y otras carpetas habituales, hasta tres niveles. Lo que está en otro sitio no lo ve. Tampoco analiza fotos, música, correo ni los datos de otras apps.
- macOS no deja a la vista cuándo se abrió cada app. Aligera junta pistas (Spotlight, lo que ella misma anota y la fecha de lo que la app deja en `~/Library`), así que de una app solo dice «sin señales de uso». Nunca la borra por su cuenta: solo la lleva a la Papelera si tú lo pides. Una app que instaló el sistema o un instalador con permisos de administrador puede no dejarse mover; esa se arrastra a mano desde el Finder.
- Lo que va a la Papelera no libera espacio hasta que la vacías. Los tamaños del análisis van como en el Finder (1 GB = 1000 MB).
- Una app con cambios sin guardar pregunta antes de cerrarse, y hasta que respondas sigue ocupando memoria. Aligera no puede saber de antemano si los hay.
- Apple no publica los nombres de los sensores de temperatura, y cambian con cada chip. Los medidores se probaron en un M2 Pro; los nombres de los M3 y de Intel salen de tablas públicas y no se han probado. En un chip que Aligera no conozca, la temperatura sale como «esta Mac no la da». La cifra es la media de los sensores del procesador, así que puede diferir unos grados de la de otra app.

## Quitar

```bash
vigilante-ram parar; vigilante-ram icono quitar
```

Y borrar `~/Library/Application Support/Aligera` (o `~/.claude/vigilante-ram` si lo instalaste desde el código), la app Aligera, `~/.local/bin/vigilante-ram` y los dos archivos `local.vigilante-ram*.plist` de `~/Library/LaunchAgents`.

## Licencia

[MIT](LICENSE).
