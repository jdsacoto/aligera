# Aligera · RAM watcher

[Español](README.md) · **English**

A macOS watcher that frees memory from things you no longer use. It decides with fixed rules, on your Mac: no account, key or internet needed. You control it from **Aligera**, a small menu bar app.

The app's interface is in Spanish.

![Aligera logo](icono/logo.png)

## What it does

macOS runs `vigilante.py tick` every minute, whether the panel is open or not.

1. **Without memory pressure**, Aligera notes which app is in front to track how long each one has gone unused, and when each iOS simulator was last used. **It shuts down simulators after 30 minutes without use**, with no tests, almost no activity and no one looking at them in Simulator. It closes Android emulators after **60 observed minutes without use** and Codex helpers after **30 minutes**. You can turn these rules off under «Más detalle → Automático».
2. **Memory pressure, fixed rules:**
   - stops Gradle and Kotlin daemons with no recent build;
   - shuts down iOS simulators with no recent tests and almost no activity;
   - closes Android emulators after **30 observed minutes without use** and Codex helpers after **10 minutes**. «Liberar ahora» (Free up now) uses the same limits, except while paused.
3. **Still under pressure, the app rules:** it closes the largest app you have spent an hour at the Mac without opening, and warns about what it should not close on its own (see “Apps and background processes”).

Separately from memory, **it cleans the disk of shut-down simulators**. The system inside each iOS simulator piles up wallpaper data (`PRBPosterExtensionDataStore`) and logs (`diagnostics`) that can add up to tens of GB, and that it recreates by itself on the next boot. Every 6 hours Aligera measures those two folders in simulators that have been shut down for 30 minutes or more, and deletes them where they exceed 1 GB. Installed apps and their data are left as they are. You can turn this off under «Más detalle → Automático».

### Android emulators

The panel shows one row per emulator with the virtual device name and its activity. It also tells you if Android has stopped responding. Open «Más detalle» to see when it will close. To close it yourself, click «Cerrar» in its row and confirm in the panel. You may lose work in progress inside that emulator. Claude and your projects stay open. Manual closing also works while the watcher is paused or its settings are damaged.

Every minute Aligera checks for taps and keystrokes inside Android, the bytes that go through its ADB connection, and the emulator’s average CPU usage. An idle Android device moves no bytes over ADB at all; a screenshot or an install does, and Aligera subtracts those of its own query. There are two kinds of signals:

- **Strong** ones, which reset the idle time: seeing it for the first time, a tap or keystroke inside Android, and having its window or Android Studio in front while someone is using the Mac.
- **Weak** ones, which may come from something left open: ADB traffic, an ADB or Gradle client, and an average CPU above 40% of one core (an idle Android device typically consumes 10–20%). They protect it for up to three hours after the last strong signal. A longer job without a single tap stops protecting it.

If Android has stopped responding, neither its window, nor stuck commands, nor the CPU protect it. Gaps longer than five minutes between samples, for example while the Mac sleeps, are excluded from idle time. Aligera queries the local ADB server only when it is already running, on port 5037. For a different port, add `ANDROID_ADB_SERVER_PORT` to `EnvironmentVariables` in `~/Library/LaunchAgents/local.vigilante-ram.plist` and restart the service: exporting it in the terminal is not enough. If the server is unavailable, the other signals still count. If Aligera cannot tell which port the emulator uses, it does not close it on its own; the «Cerrar» button remains.

The panel shows «no responde» (not responding) when ADB reports `device offline` or the five-second deadline expires after connecting. If the server does not recognize the device or requires authorization, Android’s status remains unknown. The «Ver antes» preview and the `estado` and `revisar` commands use the last saved sample. You can repeat them while waiting for memory without generating activity inside Android.

Under «Automático», «Cerrar emuladores de Android sin uso» controls the rule. In `config.json`, `reglas.emulador` enables tracking and automatic closure, and `emulador_sin_presion` also allows closure when memory is plentiful. Use `emulador_max_cpu` to set the CPU threshold (40% of one core) and `emulador_horas_sin_toques` for the limit of the weak signals (3 hours). Use `emulador_min_minutos` (30) and `emulador_minutos_sin_uso` (60) to set the time limits. Before closing an emulator, Aligera checks its activity and identity again. First it asks the emulator to quit and waits up to 30 seconds so it can save its snapshot. If it is still running, Aligera sends SIGTERM and waits 10 seconds. Finally it sends SIGKILL and waits 5 seconds. If the emulator survives, Aligera logs the reason and waits 30 minutes before retrying.

### Codex helpers

The Codex plugin for Claude Code leaves a helper running for each folder it works in. The panel shows their memory use separately from ChatGPT’s. If you need a helper again, the plugin starts it automatically. Your conversations stay on disk.

Aligera closes helpers after **30 observed minutes without use**, or **10** when memory is low or you click «Liberar ahora». While paused, it tracks activity but leaves helpers open. Gaps over five minutes do not add to idle time.

A helper stays open if a client is connected, the task that started it is still its parent, total CPU use exceeds 5% or it has work running, **including a custom MCP server**. Accumulated CPU time reveals tasks between checks. Aligera rechecks identity and activity before closing a helper. If it cannot verify connections, it leaves the helper open.

«Automático → Cerrar ayudantes de Codex sin uso» controls `reglas.codex` in `config.json`. Both this setting and `codex_sin_presion` default to on. Set the latter to `false` to close helpers only when memory is low or you click «Liberar ahora». Set time limits with `codex_minutos_sin_uso` (30) and `codex_min_minutos` (10), and the CPU percentage with `codex_max_cpu` (5.0).

### Gauges

The «Tu Mac ahora» (Your Mac now) card shows the **processor**, **graphics**, **RAM** and **temperature**, each with a line covering the last 10 minutes. Hover over a line and the number shows the value at that moment. «Más detalle» adds the performance and efficiency cores, the hottest spot of the processor, the fans, power draw in watts, the battery, the disk temperature, and disk and network speed.

It updates every 2 seconds while the panel is open and every 15 while it is closed. Everything is read on your Mac, without a password, and none of it is saved: the lines start empty when Aligera opens. The gauges only look; they do not change fan speed or close anything.

### Disk analysis

The «Disco» (Disk) card in the panel shows free space, has an «Analizar» (Analyze) button and opens the «Disco» window, where everything else is done with buttons. The analysis only looks (it takes a few minutes) and tells you **what is using the disk and what each thing is**: Xcode builds and device symbols, simulators, projects and their build folders, saved Claude Code chats, downloads, apps and caches. It then sorts what it found into four groups:

| Group | What goes in | What Aligera does |
|---|---|---|
| **Aligera can clean it by itself** | Things that are recreated automatically: Xcode builds unused for 14 days or belonging to projects no longer on disk, and device symbols from earlier versions (the newest one of each device is kept) | Deletes them with the «Limpiar lo seguro» (Clean the safe ones) button |
| **I recommend deleting it; you decide** | Old projects that are complete in their online repository, old worktrees with no changes, `build`, `node_modules` and similar folders of idle projects, chats older than 30 days, large unopened downloads, unused simulators, large caches, symbols of a device that has since been updated to a newer version, and large apps with no signs of use | Asks for a yes for each one. Anything that is not recreated goes to the Trash |
| **It takes space, but do not delete it yet** | Old projects with unpushed commits, uncommitted or stashed changes, or no complete copy online. Also projects with submodules or Git LFS files, or whose status git could not read | Explains why you should keep them |
| **In use** | Anything touched recently | Only shows it |

For a project to count as «complete online», its repository must have an internet address (`https://`, `ssh://`, `git://` or `user@host:path`). A folder on the same disk does not count.

Aligera checks that repository with `git ls-remote` and verifies that it has the commits from every local branch. If needed, it downloads just the commits, without the project files, into a temporary folder that it then deletes. When offline, it does not recommend deleting the project. It always checks the repository again before deleting the project.

To know whether an iPhone or iPad has been updated, it asks Xcode which devices it knows and which version they run (`devicectl`). If it cannot tell, it leaves the symbols as they were.

A large app with no signs of use can be moved to the Trash from Aligera, with your yes; its data and settings stay on the Mac. It only does this with a single app sitting directly in Applications. Never with Aligera itself, the apps on your protected list, an open app or a folder holding several apps: those are only pointed out. If macOS asks for your password to move it, Aligera says so and you drag it yourself from Finder.

#### The «Disco» window

It opens with «Abrir la ventana de Disco» (Open the Disk window), in the «Disco» card of the panel. It has:

- **At the top**, free space, a bar with what each area takes and the «Analizar de nuevo» (Analyze again) button.
- **Resumen** (Summary): the four groups, with the total of each, and the disk areas from largest to smallest.
- **One list per group and one per area** (Projects, Apps, Simulators, Xcode, Claude, Downloads, Caches). Each item says what it is, how much it takes, the recommendation and where it is, with «Mostrar en el Finder» (Show in Finder) and, when it can be deleted, «Borrar…» (Delete…) or «A la Papelera…» (To the Trash…). The checkboxes let you pick several and delete them together, and long lists have a search box.
- **Before deleting**, a dialog that separates what is deleted for good from what goes to the Trash and asks for your yes. Afterwards it says what it did with each item, what it left alone and why.
- **Lo que se ha hecho** (What has been done): the analyses and deletions, taken from the log.
- **Ajustes** (Settings): the days of each rule, the minimum size, whether it checks each project's online repository and the folders where it looks for projects (only inside your home folder: outside it Aligera deletes nothing), with «Volver a los de fábrica» (Back to defaults).

The thresholds (days and sizes) and the folders where it looks for projects are changed there or with `vigilante-ram disco ajuste` and `disco carpeta`. They are kept in `config.json`, under `"disco"`; a value equal to the default is not stored. The defaults are at the top of `disco.py`.

### Apps and background processes

When memory is low and the steps above are not enough, Aligera looks at what uses the most. It **closes an app on its own** only if all of this is true:

- you have spent **60 minutes at the Mac without opening it**. Time when nobody touches the keyboard or mouse does not count: if you go to sleep, everything is still open in the morning;
- it has used almost no CPU for 30 minutes, helpers included;
- it has no window in view on any screen, even on another monitor or in Split View. A window counts if at least a quarter of it shows, and time in view counts as use;
- it is not keeping the Mac awake, as apps do while playing, recording, calling or downloading;
- it uses 500 MB or more;
- it has not opened other programs that would be cut off with it, such as a shell or a server;
- it is not a browser or mail app (recognized by the links they open), nor a chat, player, game, finance app, virtual machine, terminal or development tool that is known or declares itself as such. It only warns about those, if they use 1 GB or more.

It closes one per check, the largest, and continues three minutes later if memory is still low. «Liberar ahora» (Free up now) uses the same rules with 30 minutes instead of 60 and can close several. If 35% or more of the memory is available and macOS does not report memory pressure, it closes no apps.

**It learns from you, on your Mac.** If you reopen an app within 30 minutes, it will not close it on its own for 7 days (14 the second time, and so on). If an app refused to close, for example because it asked about unsaved changes, it does not try again for a day.

It only warns, once a day, about a **background process** that has done nothing for 2 hours and uses 500 MB or more. Running tests or builds are neither touched nor reported. Warnings are not repeated within 4 hours and wait until you are at the Mac.

You can turn closing off under «Más detalle → Automático → Cerrar apps que no estás usando» (Close apps you are not using); it then only warns. The default numbers are at the top of `reglas.py`. To change one, add it to your `config.json`, for example `"apps": {"minutos_presente": 90}`. `"reglas": {"apps": false}` turns the whole section off.

To know what you use, the menu bar app records when each app was last in front (`frentes.json`, which forgets anything older than two days).

### Improving the rules

Each situation goes into a diary, `aprendizaje.jsonl`: what was using memory, what each rule decided and what happened next. `vigilante-ram aprender` summarizes it. Each record says which rules and settings decided, so the summary starts over after a change; `--todo` includes the earlier ones.

Whoever develops Aligera can also compare those decisions with Claude’s. This needs both the development copy (this repository, cloned) and your own API key, entered under «Más detalle → Mejorar las reglas» (More detail → Improve the rules) and saved in `clave-api`, readable only by your user. **Claude does not close or warn about anything**: its answer is recorded next to the rules’ to see where they differ. It is asked only about unclear cases, at most every 30 minutes (120 if it agreed). The default model is `claude-opus-5-5` with «low» effort.

In that case, the API receives app names and, for other processes, the executable name (for an interpreter such as Node or Python, also the script name); memory, CPU and minute figures; each app’s category, whether it has a window in view, keeps the Mac awake or has opened other programs; the time, the app in front, the minutes without keyboard or mouse, whether Xcode tests are running, and how many Claude Code chats are open and how much they use. No paths, arguments or identifiers are sent.

### Safeguards

These override every rule:

- If `config.json` has an error, the panel tells you. Aligera keeps the file without overwriting it and pauses all automatic actions until you fix it.
- It never touches the apps in `nunca_tocar` (Claude, Finder, Terminal, Energiza, Activity Monitor, System Settings).
- It only closes windowed apps that have gone unused for 30 minutes or more, and with the normal macOS quit: an app with unsaved changes asks first.
- It only warns about, and never closes, Xcode, Android Studio, Simulator, whatever you add to `solo_avisar`, and background processes. Android emulators and Codex helpers have their own rules.
- It does not touch a simulator while it has tests running, or right after; if some tests don't say which simulator they run on, it touches none. It also leaves Gradle daemons alone during a build and right after.
- Disk cleaning only goes into shut-down simulators, never a booted one or one Xcode is about to boot, and it checks again right before deleting. It only deletes those two folders: it does not follow links or leave the simulator's folder.
- The disk analysis deletes nothing. If the analysis has changed since you saw it, Aligera cancels the deletion. It also checks each item again just before deleting it. If the item has changed, it leaves it in place.
- It never touches the chats' `memory` folder, a project with anything unpushed, a build while another build is running, an open or protected app, or anything outside the places the analysis itself reviews. It does not follow links.
- For CocoaPods, Aligera only offers to delete the public index (`trunk` and `master`). It leaves private spec repositories alone.

### What leaves your Mac

Nothing about what you use. The rules decide on your Mac, and what they record (`estado.json`, `frentes.json` and the diary `aprendizaje.jsonl`) stays in the watcher’s folder.

The exception is the Mac of whoever improves the rules, with their own key (see “Improving the rules”).

Once a month, Aligera asks GitHub for the latest published version (you can turn this off; see below). That request carries no data about you.

The disk report stays in `disco.json`, in the watcher’s folder. It is never sent to any service. To check old projects, Aligera connects only to their online repositories with your existing git credentials.

## Install

Requirements: macOS 14 (Sonoma) or newer, on Apple Silicon or Intel, and Apple's Python (it comes with the Command Line Tools; if they are missing, Aligera offers to install them).

1. Download `Aligera-<version>.dmg` from the [releases](../../releases/latest) page.
2. Open it and drag **Aligera** to **Applications**.
3. Open Aligera from Applications. The app is not signed by Apple, so macOS blocks it the first time:
   go to **System Settings → Privacy & Security**, scroll to the Aligera notice and click **Open Anyway**.
4. The memory chip appears in the menu bar and the panel opens. Click **Instalar** (Install).
   Aligera installs its watcher in `~/Library/Application Support/Aligera`, creates its Python environment and adds two launch agents in `~/Library/LaunchAgents`. It does not ask for a password.

### New versions

Once a month, Aligera checks GitHub for a new version. If there is one, the panel tells you, with a button to download it, and the menu bar chip shows an arrow (↑). Aligera never downloads or installs anything on its own.

In the panel's «…» menu you can check right away («Buscar versiones nuevas ahora») or turn off the monthly check.

When you install a new version of the app, the watcher updates itself the next time you open it. Your settings (`config.json`) are left alone.

### From source

For development: clone the repository into `~/.claude/vigilante-ram` and run `instalar.sh`. It needs Xcode or its Command Line Tools. If that folder exists, Aligera uses that copy and never updates it from the app.

```bash
git clone https://github.com/jdsacoto/aligera.git ~/.claude/vigilante-ram
```

```bash
~/.claude/vigilante-ram/instalar.sh
```

To build the .dmg: `icono/hacer-dmg.sh` (creates `dist/Aligera-<version>.dmg`). The version lives in `VERSION`.

## Use

In Aligera you can use «Liberar ahora» (Free up now), «Ver antes» (dry run), «Pausar» (Pause), the «Disco» card («Analizar», «Limpiar lo seguro» and one button per recommendation), its «Disco» window (lists, deletion with confirmation, history and settings) and the «Automático» switches (close unused apps, Android emulators and Codex helpers, shut down unused iOS simulators and clean their disk).

From the terminal:

| Command | What it does |
|---|---|
| `vigilante-ram estado` | Current memory and whether the service is running |
| `vigilante-ram cerrar emulador [--id <identity>] [--json]` | Closes the specified emulator. Without an identity, it closes the only emulator running or lists the names and identities if several are running |
| `vigilante-ram revisar` | Dry run: what it would close now and which rule decides on each item, without closing anything |
| `vigilante-ram aprender [--todo] [--json]` | Summary of the diary: what each rule decided, what happened next and where Claude disagrees |
| `vigilante-ram revisar --consultar` | Dry run that compares the rules with Claude (to improve them; needs your key) |
| `vigilante-ram disco --simular` | Dry run: which shut-down simulators it would clean and how much disk that would free |
| `vigilante-ram disco` | Cleans the disk of shut-down simulators now, without waiting for the 6 hours |
| `vigilante-ram disco analizar` | Analyzes the disk (it only looks) and saves the report |
| `vigilante-ram disco informe [--todo]` | Shows the latest report; with `--todo`, also what is in use and each item's id |
| `vigilante-ram disco aplicar seguro` | Deletes what Aligera can clean by itself |
| `vigilante-ram disco aplicar <id>…` | Deletes or moves to the Trash the given items, after checking them again |
| `vigilante-ram disco ajustes` | Shows the analysis settings and which ones you changed |
| `vigilante-ram disco ajuste <key> <value>\|fabrica` | Changes a threshold (for example `dias_proyecto 60`) or puts it back to the default; `disco ajuste fabrica` resets them all |
| `vigilante-ram disco carpeta agregar\|quitar <folder>` | Adds or removes a folder where it looks for projects |
| `vigilante-ram pausar [min]` / `reanudar` | Pause (120 minutes by default) / resume |
| `vigilante-ram registro [lines]` | What it did last |
| `vigilante-ram interruptor claude\|cierre\|avisos\|simuladores\|emulador\|codex\|disco [si\|no]` | View or change the settings for comparing rules with Claude, closing unused apps, notifications, shutting down unused simulators even with memory to spare, closing unused Android emulators or Codex helpers and cleaning the disk of shut-down simulators |
| `vigilante-ram ajustes` | Opens `config.json` (thresholds, protected apps, model) |
| `vigilante-ram iniciar` / `parar` | Turns the service on or off |
| `vigilante-ram icono abrir\|quitar` | The menu bar app |
| `vigilante-ram pruebas` | Runs the tests |

## Files

| File | Purpose |
|---|---|
| `vigilante.py` | The program: measurements, development rules, safeguards and commands |
| `reglas.py` | The rules for apps and background processes, what it learns, and the diary |
| `disco.py` | The disk analysis: what uses space, what each thing is and what can be deleted. Only loaded by the `disco analizar`, `informe`, `aplicar`, `ajustes`, `ajuste` and `carpeta` commands |
| `pruebas.py` | Tests with fakes; they touch neither the Mac nor the API (the disk ones delete only inside a temporary folder) |
| `config.json` | Settings |
| `icono/main.swift` | The Aligera app (SwiftUI) |
| `icono/disco.swift` | The app's «Disco» window |
| `icono/medidores.swift` | The gauges: processor, graphics, RAM, temperature and the rest |
| `icono/logo.swift` | Draws the logo |
| `icono/compilar.sh` | Builds the app (universal), its icon, and puts a copy of the watcher inside |
| `icono/hacer-dmg.sh` | Builds the .dmg for release |
| `instalacion/` | The `vigilante-ram` command, the launch agent templates and `instalar-motor.sh` (used by the app) |
| `instalar.sh` | Installer for development |
| `VERSION` | Version of the app and the watcher |

Not committed: `clave-api`, `estado.json`, `pausa.json`, `aprendizaje.jsonl` (the diary, with your app names), `frentes.json` (when you last used each one), `disco.json` (the disk report, with your own paths) and `venv/`. The log is in `~/Library/Logs/vigilante-ram.log`.

After changing `icono/main.swift`, `icono/disco.swift` or `icono/medidores.swift`:

```bash
~/.claude/vigilante-ram/icono/compilar.sh && launchctl kickstart -k gui/$(id -u)/local.vigilante-ram-icono
```

## Limits

- App usage is recorded as it happens while Aligera is in the menu bar. If you quit it, usage is sampled once a minute and a use of a few seconds may not count.
- Used memory is computed as in Activity Monitor (total minus file cache minus free), from `vm_stat`.
- The «Quién carga más la memoria» (What uses the most memory) list is a percentage of what all programs request. It is not in GB because each process's footprint counts compressed memory at full size, and the sum exceeds the RAM.
- Each iOS simulator gets its own row, with its model, the project using it and what it is doing (for example, «Finanzas · pruebas en curso», tests running, or «sin usar hace 12 min», unused for 12 min). The project comes from the Xcode test command or from the app open inside the simulator. «Más detalle» says when Aligera would shut it down.
- Disk cleaning does not delete the assets each simulator downloads (`MobileAsset`, a fixed 2 GB or so per simulator): they are downloaded again on boot, so deleting them saves nothing. To get that space back, delete the simulators you no longer use. A cleaned simulator piles up data again while it is booted, and is cleaned again once it exceeds 1 GB.
- The disk analysis looks for projects in `~/Developer`, `~/Documents`, `~/Desktop` and other usual folders, up to three levels deep. It does not see anything elsewhere. It does not analyze photos, music, mail or other apps' data either.
- macOS does not expose when each app was last opened. Aligera gathers hints (Spotlight, what it records itself and the dates of what the app leaves in `~/Library`), so for an app it only says «sin señales de uso» (no signs of use). It never deletes one by itself: it only moves it to the Trash if you ask. An app installed by the system or by an installer with administrator rights may refuse to move; drag that one by hand from Finder.
- What goes to the Trash does not free space until you empty it. Sizes in the analysis are shown as in Finder (1 GB = 1000 MB).
- An app with unsaved changes asks before closing, and keeps using memory until you answer. Aligera cannot tell in advance whether there are any.
- Apple does not document the temperature sensor names, and they change with every chip. The gauges were tested on an M2 Pro; the names for M3 and Intel come from public tables and are untested. On a chip Aligera does not know, the temperature reads «esta Mac no la da» (not available on this Mac). The figure is the average of the processor sensors, so it can differ by a few degrees from another app's.

## Uninstall

```bash
vigilante-ram parar; vigilante-ram icono quitar
```

Then delete `~/Library/Application Support/Aligera` (or `~/.claude/vigilante-ram` if you installed from source), the Aligera app, `~/.local/bin/vigilante-ram` and the two `local.vigilante-ram*.plist` files in `~/Library/LaunchAgents`.

## License

[MIT](LICENSE).
