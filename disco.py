#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Aligera · análisis del disco.

Mira qué ocupa el disco, dice qué es cada cosa y lo separa en cuatro clases:

  sola     lo que Aligera puede borrar por su cuenta: se vuelve a crear solo
           (compilaciones viejas de Xcode, símbolos de dispositivos viejos);
  contigo  lo que recomienda borrar, pero decides tú: va a la Papelera o pide tu sí
           (proyectos viejos que están completos en GitHub, chats viejos, descargas…);
  cuidado  ocupa, pero borrarlo perdería algo; dice qué falta (commits sin subir, sin copia…);
  activo   en uso: solo se informa.

Nada de esto corre en la revisión de cada minuto. Lo llama `vigilante.py disco
analizar | informe | aplicar | ajustes | ajuste | carpeta`, y la ventana «Disco» de Aligera.

El análisis solo lee. Lo único que borra es `aplicar`, y antes de tocar cada cosa
vuelve a comprobar que sigue siendo lo que el análisis dijo (un proyecto que recibió
un cambio después del análisis ya no se borra).

Para comprobar la copia en internet se usa `git ls-remote`. Si hace falta conocer
el historial del remoto, `git fetch` pide solo commits y los guarda en una carpeta
temporal que después se borra. Son consultas de lectura. Antes de llevar un proyecto
a la Papelera se consulta siempre su remoto, aunque la comprobación esté apagada en los ajustes del análisis.
Las carpetas de trabajo adicionales se comprueban contra su proyecto principal.
"""

import calendar
import ctypes
import errno
import glob
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from vigilante import avisar_config_danada, leer_ajustes_propios

DIR = Path(__file__).resolve().parent

# Ajustes del análisis. Se cambian en config.json, dentro de "disco": {...}.
CONFIG_DISCO = {
    # Dónde buscar proyectos (carpetas con git) y hasta cuántos niveles hacia dentro.
    "carpetas_proyectos": ["~/Developer", "~/Documents", "~/Desktop", "~/Projects", "~/Proyectos", "~/code", "~/src"],
    "profundidad_proyectos": 3,
    # Cuántos días sin tocarse hacen «viejo» a cada cosa.
    "dias_proyecto": 30,
    "dias_compilaciones": 14,
    "dias_compilacion_de_proyecto": 7,      # «build», «node_modules»… dentro de un proyecto
    "dias_soporte": 30,
    "dias_simulador": 30,
    "dias_chats": 30,
    "dias_descargas": 60,
    "dias_app": 90,
    "dias_carpeta_sin_git": 90,
    # Lo más chico que se lista, en MB.
    "min_mb": 200,
    "min_proyecto_viejo_mb": 1,             # un proyecto viejo se lista aunque sea chico: interesa saber si está subido
    "min_chats_mb": 50,
    "min_app_mb": 2048,
    "min_app_sin_pistas_mb": 10240,         # una app de la que no se sabe cuándo se usó solo se lista si es enorme
    "min_cache_mb": 1024,
    "min_carpeta_sin_git_mb": 1024,
    # En el análisis, consultar con git ls-remote y, si hace falta, git fetch de solo
    # commits en una carpeta temporal que se borra. Al borrar un proyecto se consulta siempre.
    "comprobar_en_linea": True,
    # Dónde están las apps. Vacío: en /Applications y en ~/Applications.
    "carpetas_apps": [],
}

# Lo que se puede cambiar desde la ventana «Disco» (orden `disco ajuste`), con su mínimo y su máximo.
AJUSTABLES = {
    "dias_proyecto": (1, 3650), "dias_compilaciones": (1, 3650), "dias_compilacion_de_proyecto": (1, 3650),
    "dias_soporte": (1, 3650), "dias_simulador": (1, 3650), "dias_chats": (1, 3650), "dias_descargas": (1, 3650),
    "dias_app": (1, 3650), "min_mb": (1, 100000),
}
IDENTIDAD_PROPIA = "local.vigilante-ram.icono"      # la app Aligera: nunca se propone a sí misma

# Carpetas que un proyecto vuelve a crear solo, y qué son. Solo cuentan si git las ignora.
REGENERABLES = {
    "node_modules": "Librerías que bajó npm. Vuelven con «npm install».",
    "Pods": "Librerías que bajó CocoaPods. Vuelven con «pod install».",
    "build": "Resultado de compilar y probar el proyecto. Se vuelve a crear al compilar.",
    ".build": "Resultado de compilar paquetes de Swift. Se vuelve a crear al compilar.",
    "DerivedData": "Compilación de Xcode guardada dentro del proyecto. Se vuelve a crear al compilar.",
    ".gradle": "Caché de Gradle del proyecto. Se vuelve a crear al compilar.",
    "target": "Resultado de compilar (Rust o Java). Se vuelve a crear al compilar.",
    ".next": "Compilación de Next.js. Se vuelve a crear al compilar.",
    ".dart_tool": "Caché de Dart y Flutter. Se vuelve a crear sola.",
    "__pycache__": "Caché de Python. Se vuelve a crear sola.",
    ".pytest_cache": "Caché de las pruebas de Python. Se vuelve a crear sola.",
    "venv": "Entorno de Python del proyecto. Se vuelve a crear con «python -m venv» y «pip install».",
    ".venv": "Entorno de Python del proyecto. Se vuelve a crear con «python -m venv» y «pip install».",
}
# Dentro de estas puede haber notas o capturas que alguien dejó: se mira antes de recomendar.
PUEDEN_TENER_NOTAS = ("build", ".build", "DerivedData")
EXTENSIONES_DE_NOTAS = (".md", ".txt", ".png", ".jpg", ".jpeg", ".mp4", ".mov", ".pdf")
# …pero no dentro de las apps compiladas ni de las librerías bajadas: eso no lo dejó nadie a mano.
SIN_NOTAS = ("*.app", "*.xcresult", "*.framework", "*.bundle", "*.xcarchive", "*.dSYM", "*.xcassets",
             "checkouts", "repositories", "artifacts", "SourcePackages", "node_modules")
# Archivos ignorados por git que no vale la pena mencionar como «locales».
IGNORADOS_SIN_VALOR = set(REGENERABLES) | {
    ".DS_Store", "xcuserdata", ".idea", ".vscode", ".swiftpm", "dist", "out", "coverage",
    ".claude", ".codex", ".cache", ".turbo", ".parcel-cache", "Thumbs.db",
}

# Cachés de herramientas fuera de ~/Library/Caches: ruta dentro de la carpeta personal, nombre, qué es y cómo se
# quita. «.cache» junta cosas de muchas herramientas, así que va a la Papelera en vez de borrarse del todo.
CACHES_CONOCIDAS = (
    (".gradle/caches", "Caché de Gradle", "Librerías y compilaciones que Gradle guarda para todos los proyectos de Android. Se vuelven a bajar.", "borrar"),
    (".npm", "Caché de npm", "Copias de los paquetes que npm ya bajó. Se vuelven a bajar.", "borrar"),
    (".cache", "Caché de herramientas", "Copias temporales de varias herramientas de línea de comandos (modelos y paquetes bajados, por ejemplo). Se vuelven a bajar o a crear.", "papelera"),
    (".cocoapods/repos/trunk", "Índice público de CocoaPods (trunk)", "La lista pública de librerías que CocoaPods obtiene de su servidor. Se vuelve a bajar.", "borrar"),
    (".cocoapods/repos/master", "Índice público de CocoaPods (master)", "La copia del índice público de librerías que CocoaPods obtiene con git. Se vuelve a bajar.", "borrar"),
    ("Library/Developer/CoreSimulator/Caches", "Caché de los simuladores", "Datos temporales que comparten los simuladores de iOS. Se vuelven a crear.", "borrar"),
)

UUID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
DIA = 86400.0


# ------------------------------------------------------------------ palabras

def tam(mb):
    """Tamaño en disco como lo muestra el Finder (unidades decimales). `mb` viene de `du`, en MiB:
    954 -> '1,0 GB', 100 -> '105 MB'."""
    megas = mb * 1.048576
    return ("%.1f GB" % (megas / 1000)).replace(".", ",") if megas >= 1000 else "%d MB" % round(megas)


def hace(dias):
    if dias < 1:
        return "hoy"
    if dias < 2:
        return "ayer"
    if dias < 60:
        return "hace %d días" % dias
    if dias < 730:
        return "hace %d meses" % round(dias / 30)
    return "hace %d años" % round(dias / 365)


def quieto(dias, hecho, sin):
    """«tocado hoy», «tocado ayer» o «sin tocar hace 16 días»."""
    return "%s %s" % (hecho if dias < 2 else sin, hace(dias))


def varios(n, uno, muchos):
    return "%d %s" % (n, uno if n == 1 else muchos)


def remoto_legible(url):
    """«github.com/dueño/repo» a partir de la URL del remoto, sin usuario ni clave."""
    url = (url or "").strip()
    m = re.match(r"^[\w.+-]+://(?:[^@/]*@)?([^/:@]+)(?::\d+)?/(.+?)(?:\.git)?/?$", url)       # https://… ssh://…
    if not m:
        m = re.match(r"^(?:[^@/:]+@)?([^:/@]+\.[^:/@]+):(.+?)(?:\.git)?/?$", url)             # git@github.com:dueño/repo.git
    return "%s/%s" % (m.group(1), m.group(2)) if m else ""


def ajustes(cfg):
    """Los ajustes del análisis: los de fábrica con lo de config.json («disco») encima."""
    cfg = cfg or {}
    a = dict(CONFIG_DISCO, **(cfg.get("disco") or {}))
    # Las apps que el usuario dijo que no se tocan (las de la memoria) tampoco se llevan a la Papelera.
    a["apps_protegidas"] = sorted({IDENTIDAD_PROPIA} | set(cfg.get("nunca_tocar") or []) | set(cfg.get("solo_avisar") or []))
    return a


# ------------------------------------------------------------- lo que toca la Mac

class Disco:
    """Todo lo que lee o cambia el disco de verdad. Las pruebas lo usan sobre una carpeta temporal."""

    def __init__(self, casa=None, carpeta=None):
        self.casa = Path(casa) if casa else Path.home()
        self.carpeta = Path(carpeta) if carpeta else DIR     # donde se guarda el informe
        self.ruta_informe = self.carpeta / "disco.json"
        self.ruta_progreso = self.carpeta / "disco-progreso.json"

    # --- lectura

    def ahora(self):
        return time.time()

    def correr(self, args, timeout=60, entorno=None):
        ambiente = dict(os.environ, **(entorno or {}))
        if os.path.basename(args[0]) == "git":
            # Git debe leer la copia indicada con -C, aunque Aligera se abra desde otro repositorio.
            for clave in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                          "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES"):
                ambiente.pop(clave, None)
        try:
            p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
                               env=ambiente)
            return p.returncode, p.stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            return -1, ""

    def git(self, ruta, *args, timeout=30, entorno=None):
        """git sobre un proyecto, sin tomar candados ni preguntar claves: solo lee."""
        base = {"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        base.update(entorno or {})
        return self.correr(["/usr/bin/git", "-C", str(ruta)] + list(args), timeout=timeout, entorno=base)

    def du(self, ruta, niveles=0, timeout=900):
        """{ruta: MB} de una carpeta y de sus subcarpetas hasta `niveles` por debajo. Vacío si no se pudo."""
        _, salida = self.correr(["/usr/bin/du", "-k", "-x", "-d", str(niveles), str(ruta)], timeout=timeout)
        medidas = {}
        for linea in salida.splitlines():
            kb, _, donde = linea.partition("\t")
            if kb.strip().isdigit() and donde:
                medidas[donde] = int(kb) / 1024
        return medidas

    def tam_mb(self, ruta, timeout=900):
        return self.du(ruta, 0, timeout).get(str(ruta), 0.0)

    def tam_archivo_mb(self, ruta):
        try:
            return os.lstat(ruta).st_blocks * 512 / 1048576
        except OSError:
            return 0.0

    def mtime(self, ruta):
        try:
            return os.lstat(ruta).st_mtime
        except OSError:
            return 0.0

    def hijos(self, ruta):
        """Las entradas de una carpeta (os.DirEntry), o nada si no se puede leer."""
        try:
            return sorted(os.scandir(ruta), key=lambda e: e.name.lower())
        except OSError:
            return []

    def plist(self, ruta):
        try:
            with open(ruta, "rb") as f:
                return plistlib.load(f)
        except Exception:
            return None

    def espacio(self):
        try:
            u = shutil.disk_usage(self.casa)
            return {"total_mb": u.total / 1048576, "libre_mb": u.free / 1048576}
        except OSError:
            return {"total_mb": 0.0, "libre_mb": 0.0}

    def hay_compilacion(self):
        """¿Hay una compilación o unas pruebas corriendo? Entonces no se toca ninguna compilación."""
        _, salida = self.correr(["/usr/bin/pgrep", "-fl", "xcodebuild|swift-build|swift-frontend"], timeout=10)
        return bool(salida.strip())

    def hay_depuracion(self):
        """¿Hay un depurador abierto? Es lo único que lee los símbolos de un dispositivo real."""
        _, salida = self.correr(["/usr/bin/pgrep", "-fl", "lldb-rpc-server|debugserver|bin/lldb"], timeout=10)
        return bool(salida.strip())

    def hay_gradle(self):
        """¿Hay un Gradle abierto (compilando o esperando)? Tiene su caché en uso."""
        _, salida = self.correr(["/usr/bin/pgrep", "-fl", "GradleDaemon|GradleWrapperMain|GradleWorkerMain"], timeout=10)
        return bool(salida.strip())

    def udids_encendidos(self):
        _, salida = self.correr(["/usr/bin/pgrep", "-fl", "launchd_sim"], timeout=10)
        return {m.group(1).upper() for m in re.finditer(r"/Devices/([0-9A-Fa-f-]{36})/", salida)}

    def dispositivos(self):
        """Los iPhone, iPad… reales que Xcode conoce, con la versión que tienen ahora. Vacío si no se sabe."""
        carpeta = tempfile.mkdtemp(prefix="aligera-dispositivos-")
        try:
            salida = os.path.join(carpeta, "lista.json")
            codigo, _ = self.correr(["/usr/bin/xcrun", "devicectl", "list", "devices", "--json-output", salida], timeout=45)
            datos = cargar_json(salida, {}) if codigo == 0 else {}
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)
        lista = []
        try:
            for uno in datos["result"]["devices"]:
                fisico, propio = uno.get("hardwareProperties") or {}, uno.get("deviceProperties") or {}
                texto = str(propio.get("osVersionNumber") or "")
                if fisico.get("reality") != "physical" or not fisico.get("productType") or not re.fullmatch(r"\d+(\.\d+)*", texto):
                    continue
                lista.append({"modelo": str(fisico["productType"]), "nombre": str(fisico.get("marketingName") or fisico["productType"]),
                              "version": sin_ceros(tuple(int(n) for n in texto.split("."))), "version_texto": texto})
        except (KeyError, TypeError, AttributeError):
            return []
        return lista

    def ultimo_uso(self, ruta):
        """Cuándo se abrió por última vez una app o un archivo, según Spotlight (0 si no se sabe)."""
        _, salida = self.correr(["/usr/bin/mdls", "-raw", "-name", "kMDItemLastUsedDate", str(ruta)], timeout=10)
        try:
            return float(calendar.timegm(time.strptime(salida.strip()[:19], "%Y-%m-%d %H:%M:%S")))
        except ValueError:
            return 0.0

    def uso_de_app(self, ruta):
        """La pista más reciente de cuándo se usó una app (0 si no hay ninguna).

        macOS no deja a la vista cuándo se abrió cada app, así que se juntan pistas: si está abierta ahora,
        lo que dice Spotlight, lo que anota el propio Aligera y la fecha de lo que la app deja en ~/Library.
        Solo se miran fechas: no se lee ningún dato de otras apps.
        """
        ruta = Path(ruta)
        apps = [ruta] if ruta.name.endswith(".app") else sorted(
            Path(p) for patron in ("*.app", "*/*.app") for p in glob.glob(os.path.join(glob.escape(str(ruta)), patron)))[:20]
        frente = cargar_json(self.carpeta / "estado.json", {}).get("ultimo_frente") or {}
        _, abiertas = self.correr(["/bin/ps", "-axo", "comm="], timeout=10)
        biblioteca, pistas = self.casa / "Library", [0.0]
        for app in apps:
            if (str(app) + "/") in abiertas:
                return self.ahora()
            identidad = str((self.plist(app / "Contents" / "Info.plist") or {}).get("CFBundleIdentifier") or "")
            pistas.append(self.ultimo_uso(app))
            lugares = [("Application Support", app.name[:-4]), ("Logs", app.name[:-4])]
            if identidad:
                try:
                    pistas.append(float(frente.get(identidad) or 0))
                except (TypeError, ValueError):
                    pass
                lugares += [("Preferences", identidad + ".plist"), ("Saved Application State", identidad + ".savedState"),
                            ("Caches", identidad), ("HTTPStorages", identidad), ("WebKit", identidad),
                            ("Containers", identidad), ("Application Support", identidad)]
            pistas += [self.mtime(biblioteca / carpeta / hoja) for carpeta, hoja in lugares]
        return max(pistas)

    def carpetas_de_apps(self):
        return [Path("/Applications"), self.casa / "Applications"]

    def remoto_en_internet(self, url):
        """Un remoto que es otra carpeta de esta misma Mac no cuenta como copia en internet."""
        if not url:
            return False
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", url):
            return not url.lower().startswith("file://")
        return "::" not in url and bool(re.fullmatch(r"(?:[^@/:\s]+@)?[^@/:\s]+:.+", url))

    # --- lo único que cambia el disco

    def contiene_el_remoto(self, ruta, url, puntas, entorno=None):
        """¿Contiene el remoto estos commits locales? True, False, o None si no se pudo saber.

        Hace falta cuando el remoto tiene commits que esta copia todavía no bajó. Para no cambiar nada en el
        proyecto, los baja (solo los commits, sin archivos) a una carpeta temporal que toma prestados los
        objetos del proyecto, compara ahí y la borra.
        """
        comun = self.git(ruta, "rev-parse", "--git-common-dir")[1].strip()
        objetos = (Path(comun) if os.path.isabs(comun) else Path(ruta) / comun) / "objects"
        if not comun or not url or not objetos.is_dir():
            return None
        temporal = tempfile.mkdtemp(prefix="aligera-git-")
        try:
            if self.correr(["/usr/bin/git", "init", "-q", "--bare", temporal])[0] != 0:
                return None
            with open(os.path.join(temporal, "objects", "info", "alternates"), "w", encoding="utf-8") as f:
                f.write(str(objetos.resolve()) + "\n")
            for i, punta in enumerate(puntas):      # así git le dice al remoto lo que ya hay aquí y baja solo lo nuevo
                if self.git(temporal, "update-ref", "refs/aqui/%d" % i, punta)[0] != 0:
                    return None
            self.git(temporal, "remote", "add", "origen", url)
            if self.git(temporal, "fetch", "-q", "--no-tags", "--filter=tree:0", "origen", "+refs/heads/*:refs/alla/*",
                        timeout=120, entorno=entorno)[0] != 0:
                return None
            alla = self.git(temporal, "for-each-ref", "--format=%(objectname)", "refs/alla")[1].split()
            return bool(alla) and all(
                any(self.git(temporal, "merge-base", "--is-ancestor", punta, r)[0] == 0 for r in alla) for punta in puntas)
        except OSError:
            return None
        finally:
            shutil.rmtree(temporal, ignore_errors=True)

    def a_la_papelera(self, ruta, nombre=None):
        """Mueve algo a la Papelera. Devuelve dónde quedó, o None si no se pudo."""
        ruta = Path(ruta)
        papelera = self.casa / ".Trash"
        nombre = nombre or ruta.name
        fechado = "%s %s" % (nombre, time.strftime("%Y-%m-%d %H.%M.%S", time.localtime(self.ahora())))
        try:
            papelera.mkdir(exist_ok=True)
            # RENAME_EXCL pide a macOS comprobar y mover en una sola operación: tampoco pisa
            # un archivo que entró en la Papelera entre la elección del nombre y el movimiento.
            mover = ctypes.CDLL(None, use_errno=True).renamex_np
            for candidato in [nombre, fechado] + ["%s %d" % (fechado, n) for n in range(2, 100)]:
                destino = papelera / candidato
                if mover(os.fsencode(ruta), os.fsencode(destino), 4) == 0:  # RENAME_EXCL
                    return destino
                if ctypes.get_errno() != errno.EEXIST:
                    break
        except OSError:
            pass
        return None

    def borrar(self, ruta):
        """Estado del borrado, MB liberados y MB restantes."""
        ruta = Path(ruta)
        cantidad, antes, _ = medidas_de_ruta(ruta)
        fallos = 0

        def contar_fallo(funcion, donde, error):
            nonlocal fallos
            fallos += 1

        try:
            if ruta.is_dir() and not ruta.is_symlink():
                shutil.rmtree(ruta, onerror=contar_fallo)
            else:
                ruta.unlink()
        except OSError:
            fallos += 1
        if not os.path.lexists(ruta):
            return "entero", antes, 0.0
        quedan, despues, _ = medidas_de_ruta(ruta)
        if fallos and (quedan < cantidad or despues < antes):
            return "a medias", max(0.0, antes - despues), despues
        return "sin tocar", 0.0, despues

    def borrar_simulador(self, udid):
        codigo, _ = self.correr(["/usr/bin/xcrun", "simctl", "delete", udid], timeout=120)
        return codigo == 0

    def podar_arboles(self, repo, movida):
        """Limpia la anotación de la carpeta movida solo si git no podaría también otra carpeta ausente."""
        codigo, salida = self.git(repo, "worktree", "list", "--porcelain", "-z")
        if codigo == 0:
            podables = {ruta for ruta, marcas in fichas_de_arboles(salida) if "prunable" in marcas}
            if podables == {movida.resolve()}:
                self.git(repo, "worktree", "prune", entorno={"GIT_OPTIONAL_LOCKS": "1"})

    # --- informe y avance

    def progreso(self, fase, paso, de):
        guardar_json(self.ruta_progreso, {"pid": os.getpid(), "fase": fase, "paso": paso, "de": de, "cuando": self.ahora()})

    def fin_del_progreso(self):
        try:
            self.ruta_progreso.unlink()
        except OSError:
            pass


def cargar_json(ruta, por_defecto):
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return por_defecto


def escribir_atomico(ruta, texto):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(dir=ruta.parent, prefix="." + ruta.name + ".", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            archivo.write(texto)
        os.replace(temporal, ruta)
    finally:
        try:
            os.unlink(temporal)
        except FileNotFoundError:
            pass


def guardar_json(ruta, datos):
    escribir_atomico(ruta, json.dumps(datos, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------ hallazgos

def hallazgo(tipo, clave, titulo, que_es, tam_mb, clase, consejo, detalle="", accion=None, ruta=None, **extra):
    """Una cosa que ocupa disco, con lo que es, lo que se recomienda y cómo se borraría."""
    return {"id": "%s:%s" % (tipo, clave), "tipo": tipo, "titulo": titulo, "que_es": que_es,
            "tam_mb": round(tam_mb, 1), "clase": clase, "consejo": consejo, "detalle": detalle,
            "accion": accion if clase in ("sola", "contigo") else None,
            "ruta": str(ruta) if ruta else "", "extra": extra}


def corta(d, ruta):
    """La ruta con «~» en vez de la carpeta personal."""
    texto, casa = str(ruta), str(d.casa)
    return "~" + texto[len(casa):] if texto == casa or texto.startswith(casa + os.sep) else texto


def uso_de_carpeta(d, ruta):
    """La última vez que cambió una carpeta o algo de su primer nivel."""
    return max([d.mtime(ruta)] + [d.mtime(e.path) for e in d.hijos(ruta)])


def medidas_de_ruta(ruta):
    """Entradas, MB ocupados y bytes de contenido (None si faltó leer algo), sin seguir enlaces."""
    cantidad, bloques, contenido, completa = 0, 0, 0, True
    pendientes, enlaces = [ruta], {}
    while pendientes:
        actual = pendientes.pop()
        try:
            datos = os.lstat(actual)
            cantidad += 1
            contenido += datos.st_size
            carpeta = stat.S_ISDIR(datos.st_mode)
            if not carpeta and datos.st_nlink > 1:
                # Su espacio solo se libera si aquí están todos los nombres del archivo.
                clave = (datos.st_dev, datos.st_ino)
                enlaces[clave] = enlaces.get(clave, datos.st_nlink) - 1
                if enlaces[clave]:
                    continue
            bloques += datos.st_blocks
            if carpeta:
                with os.scandir(actual) as hijos:
                    pendientes.extend(e.path for e in hijos)
        except OSError:
            completa = False
    return cantidad, bloques * 512 / 1048576, contenido if completa else None


def uso_de_compilacion(d, ruta):
    info = d.plist(ruta / "info.plist") or {}
    ultimo = max(uso_de_carpeta(d, ruta), segundos_de(info.get("LastAccessedDate")))
    return str(info.get("WorkspacePath") or ""), dias_desde(d, ultimo)


def version_de(nombre):
    """(modelo, versión) de una carpeta de símbolos: «iPad14,5 27.0.1 (24A446)» -> ("iPad14,5", (27, 0, 1))."""
    m = re.match(r"^(?:(\S+)\s+)?(\d+(?:\.\d+)*)(?:\s|$)", nombre)
    if not m:
        return nombre, ()
    return m.group(1) or "", sin_ceros(tuple(int(n) for n in m.group(2).split(".")))


def sin_ceros(version):
    """(27, 2, 0) -> (27, 2): para comparar versiones escritas con más o menos cifras."""
    version = tuple(version)
    while version and version[-1] == 0:
        version = version[:-1]
    return version


def dias_desde(d, cuando):
    return max(0.0, (d.ahora() - cuando) / DIA) if cuando else 99999.0


def segundos_de(fecha):
    """Una fecha de un .plist (UTC, sin zona) en segundos."""
    try:
        return float(calendar.timegm(fecha.timetuple()))
    except Exception:
        return 0.0


# --- Xcode

def analizar_xcode(d, a):
    base = d.casa / "Library" / "Developer" / "Xcode"
    medidas = d.du(base, 2)
    area = {"clave": "xcode", "nombre": "Xcode",
            "que_es": "Lo que Xcode guarda al compilar: compilaciones de cada proyecto, símbolos de los "
                      "iPhone que conectaste y las versiones que archivaste para publicar.",
            "tam_mb": round(medidas.get(str(base), 0.0), 1)}
    hallazgos = []

    for e in d.hijos(base / "DerivedData"):
        if not e.is_dir(follow_symlinks=False):
            continue
        ruta, mb = Path(e.path), medidas.get(e.path, 0.0)
        if mb < a["min_mb"]:
            continue
        proyecto, dias = uso_de_compilacion(d, ruta)
        nombre = re.sub(r"-[a-z]{28}$", "", e.name)
        huerfana = bool(proyecto) and not os.path.exists(proyecto)
        if e.name.endswith(".noindex"):
            titulo = "Caché compartida de Xcode «%s»" % e.name[:-8]
            que_es = ("Piezas ya compiladas que comparten todos tus proyectos de Xcode. No son tu código: "
                      "Xcode las vuelve a crear al compilar.")
        else:
            titulo = "Compilación de Xcode de «%s»" % nombre
            que_es = ("Los archivos intermedios que Xcode creó al compilar «%s». No son tu código: "
                      "Xcode los vuelve a crear la próxima vez que compiles (esa vez tarda más)." % nombre)
        partes = [quieto(dias, "usada", "sin usar")]
        if proyecto:
            partes.append("proyecto en %s" % corta(d, Path(proyecto).parent))
        if huerfana and dias >= 1:
            clase, consejo = "sola", "El proyecto ya no está en el disco, así que esta compilación no sirve para nada."
        elif not huerfana and dias >= a["dias_compilaciones"]:
            clase, consejo = "sola", "No se usa %s. Se puede borrar sin perder nada." % hace(dias)
        else:
            clase, consejo = "activo", "Se usó %s: mejor dejarla, o Xcode tendría que compilar todo de nuevo." % hace(dias)
        hallazgos.append(hallazgo("derived", e.name, titulo, que_es, mb, clase, consejo,
                                  detalle=" · ".join(partes), accion="borrar", ruta=ruta))

    for carpeta in d.hijos(base):
        if not carpeta.name.endswith(" DeviceSupport") or not carpeta.is_dir(follow_symlinks=False):
            continue
        versiones = [(d.mtime(e.path), e) for e in d.hijos(carpeta.path) if e.is_dir(follow_symlinks=False)]
        mas_nuevas = {}       # de cada modelo de dispositivo, su versión más nueva: esa no es «anterior»
        for _, e in versiones:
            modelo, version = version_de(e.name)
            mas_nuevas[modelo] = max(version, mas_nuevas.get(modelo, ()))
        sistema = carpeta.name.replace(" DeviceSupport", "")
        dispositivos = d.dispositivos() if versiones else []
        for ultimo, e in versiones:
            mb = medidas.get(e.path) or d.tam_mb(e.path)
            if mb < a["min_mb"]:
                continue
            dias = dias_desde(d, ultimo)
            modelo, version = version_de(e.name)
            # Los dispositivos de ese modelo que Xcode conoce: si todos pasaron ya a una versión más nueva,
            # estos símbolos no les sirven, se hayan usado hace poco o no.
            mios = [x for x in dispositivos if x["modelo"] == modelo]
            superada = bool(mios) and bool(version) and all(x["version"] > version for x in mios)
            que_es = ("Símbolos que Xcode copió de un dispositivo real con %s para poder depurar en él. "
                      "Xcode los vuelve a copiar solo si conectas otra vez un dispositivo con esa versión."
                      % sistema)
            if mas_nuevas[modelo] > version and dias >= a["dias_soporte"]:
                clase, consejo = "sola", "Hay una versión más nueva para ese dispositivo, y esta no se usa %s." % hace(dias)
            elif superada:
                clase = "contigo"
                quien = ("Tu %s ya está" % mios[0]["nombre"] if len(mios) == 1
                         else "Tus %d dispositivos de ese modelo ya están" % len(mios))
                consejo = ("%s en %s %s, así que estos símbolos de la versión %s ya no %s sirven para depurar. "
                           "Solo harían falta para leer informes de fallos de esa versión."
                           % (quien, sistema, min(mios, key=lambda x: x["version"])["version_texto"],
                              ".".join(str(n) for n in version), "le" if len(mios) == 1 else "les"))
            elif dias < a["dias_soporte"]:
                clase, consejo = "activo", "Se usó %s: mejor dejarla." % hace(dias)
            else:
                clase = "contigo"
                consejo = ("Es la versión más reciente de ese dispositivo, pero no lo conectas %s. Si ya no depuras en él, "
                           "se puede borrar; si lo conectas otra vez, Xcode tarda unos minutos en volver a copiarla." % hace(dias))
            hallazgos.append(hallazgo("soporte", "%s/%s" % (carpeta.name, e.name), "Símbolos de %s" % e.name,
                                      que_es, mb, clase, consejo, detalle=quieto(dias, "usados", "sin usar"),
                                      accion="borrar", ruta=e.path))

    archivos = medidas.get(str(base / "Archives"), 0.0)
    if archivos > 0 and archivos >= a["min_mb"]:
        hallazgos.append(hallazgo("archivos", "xcode", "Versiones archivadas en Xcode",
                                  "Las copias de tus apps que archivaste para publicar o repartir. Sirven para leer "
                                  "los informes de fallos de esas versiones.", archivos, "cuidado",
                                  "Si ya no necesitas alguna, bórrala desde Xcode → Window → Organizer.",
                                  ruta=base / "Archives"))
    return area, hallazgos


# --- simuladores

def analizar_simuladores(d, a):
    base = d.casa / "Library" / "Developer" / "CoreSimulator"
    medidas = d.du(base / "Devices", 1)
    resto = d.du(base, 1)
    total = resto.get(str(base), 0.0) or medidas.get(str(base / "Devices"), 0.0)
    area = {"clave": "simuladores", "nombre": "Simuladores de iOS",
            "que_es": "Los iPhone y iPad de mentira donde Xcode prueba las apps. Cada uno guarda su sistema, "
                      "las apps instaladas y sus datos.",
            "tam_mb": round(total, 1)}
    encendidos = d.udids_encendidos()
    hallazgos = []
    for e in d.hijos(base / "Devices"):
        if not UUID.fullmatch(e.name) or not e.is_dir(follow_symlinks=False):
            continue
        datos = d.plist(Path(e.path) / "device.plist")
        mb = medidas.get(e.path, 0.0)
        if not datos or datos.get("isDeleted") or mb < a["min_mb"]:
            continue
        ultimo = max(segundos_de(datos.get("lastUsedAt")), d.mtime(Path(e.path) / "device.plist"))
        dias = dias_desde(d, ultimo)
        if datos.get("state") != 1 or e.name.upper() in encendidos or dias < a["dias_simulador"]:
            continue
        nombre = str(datos.get("name") or "sin nombre")
        hallazgos.append(hallazgo(
            "sim", e.name, "Simulador «%s»" % nombre,
            "Un simulador de iOS con su sistema, sus apps de prueba y los datos que guardaron.",
            mb, "contigo",
            "No se usa %s. Si lo borras se pierde lo que haya dentro; las apps se vuelven a instalar al probar." % hace(dias),
            detalle="sin usar %s" % hace(dias), accion="simulador", ruta=e.path, udid=e.name))
    return area, hallazgos


# --- proyectos

def buscar_proyectos(d, raiz, profundidad):
    """Las carpetas con git que hay bajo `raiz`, sin entrar en ellas, hasta `profundidad` niveles."""
    encontrados = []

    def bajar(carpeta, nivel):
        for e in d.hijos(carpeta):
            if e.name.startswith(".") or e.is_symlink() or not e.is_dir(follow_symlinks=False):
                continue
            if e.name in ("node_modules", "Library") or e.name.endswith((".app", ".photoslibrary", ".xcodeproj", ".xcworkspace", ".bundle")):
                continue
            if os.path.lexists(os.path.join(e.path, ".git")):
                encontrados.append(Path(e.path))
            elif nivel < profundidad:
                bajar(e.path, nivel + 1)

    bajar(raiz, 1)
    return encontrados


def sin_valor(ignorado):
    """¿Es un archivo ignorado por git que no vale la pena mencionar (compilaciones, ajustes del editor)?"""
    nombre = ignorado.rstrip("/").split("/")[-1]
    return nombre in IGNORADOS_SIN_VALOR or nombre.endswith((".xcuserstate", ".log", ".pyc", ".tmp", ".swp"))


def fichas_de_arboles(salida):
    """Ruta y marcas de cada entrada de «worktree list --porcelain -z», incluso en discos desconectados."""
    for bloque in salida.split("\0\0"):
        campos = bloque.split("\0")
        if campos[0].startswith("worktree "):
            yield Path(campos[0][9:]).resolve(), {c.partition(" ")[0] for c in campos[1:]}


def estado_de_proyecto(d, ruta):
    """Lo que se sabe del proyecto, indicando si falló alguna lectura. None si no hay repositorio propio."""
    ruta = Path(ruta)
    if not os.path.lexists(ruta / ".git"):
        return None
    sin_leer = False

    def leer_git(*args, **opciones):
        nonlocal sin_leer
        codigo, salida = d.git(ruta, *args, **opciones)
        if codigo != 0:
            sin_leer = True
            return ""
        return salida

    leer_git("rev-parse", "--git-dir")
    # ¿Una carpeta de trabajo extra (git worktree) de otro repositorio? Su .git es un archivo que apunta al principal.
    es_arbol, principal = False, ruta
    if (ruta / ".git").is_file():
        try:
            apunta = re.match(r"gitdir:\s*(.+?)/\.git/worktrees/", (ruta / ".git").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            apunta = None
        if apunta:
            es_arbol, principal = True, Path(apunta.group(1))
        elif not sin_leer:
            return None       # un submódulo u otra cosa rara: no se opina

    submodulos_o_lfs = (os.path.lexists(ruta / ".gitmodules") or os.path.lexists(principal / ".git" / "modules")
                        or os.path.lexists(principal / ".git" / "lfs" / "objects"))
    atributos = ruta / ".gitattributes"
    if not submodulos_o_lfs and os.path.lexists(atributos):
        if atributos.is_symlink() or not atributos.is_file():
            sin_leer = True
        else:
            try:
                with atributos.open("rb") as f:
                    submodulos_o_lfs = any(b"filter=lfs" in linea for linea in f)
            except OSError:
                sin_leer = True

    # -z: nombres tal cual, separados por \0 (un renombrado trae dos: el nuevo y el viejo).
    estado = leer_git("status", "--porcelain", "-z", "--untracked-files=normal", "--ignored=matching", timeout=180)
    cambios, ignorados, saltar = [], [], False
    for entrada in estado.split("\0"):
        if saltar or len(entrada) < 4:
            saltar = False
            continue
        marca, camino = entrada[:2], entrada[3:]
        if marca == "!!":
            ignorados.append(camino)
        else:
            cambios.append(camino)
            saltar = marca[0] in "RC"
    codigo, cabeza = d.git(ruta, "rev-parse", "--verify", "-q", "HEAD")
    # En un repositorio recién creado HEAD aún no existe. Comprueba también las demás ramas.
    sin_commits = codigo == 1 and not leer_git("rev-list", "-1", "--all").strip()
    if codigo != 0 and not sin_commits:
        sin_leer = True
    puntas = {cabeza.strip()} if cabeza.strip() else set()
    rama = (leer_git("symbolic-ref", "--short", "HEAD") if sin_commits
            else leer_git("rev-parse", "--abbrev-ref", "HEAD")).strip()
    ramas = leer_git("for-each-ref", "--format=%(objectname) %(refname)", "refs/heads").splitlines()
    stash = leer_git("stash", "list", "--format=%H").splitlines()
    otros_arboles = 0
    if not es_arbol:
        puntas.update(r.partition(" ")[0] for r in ramas)
        arboles = leer_git("worktree", "list", "--porcelain", "-z")
        for otro, marcas in fichas_de_arboles(arboles):
            if otro != ruta.resolve() and (otro.is_dir() or "locked" in marcas):
                otros_arboles += 1
    suelto = False
    if es_arbol and rama == "HEAD":     # no está en ninguna rama: ¿alguna rama o remoto contiene ese commit?
        suelto = not leer_git("for-each-ref", "--contains", "HEAD", "refs/heads", "refs/remotes").strip()
    sin_subir = 0
    if puntas:
        cuenta = leer_git("rev-list", "--count", *(sorted(puntas) + ["--not", "--remotes"]))
        sin_subir = int(cuenta.strip()) if cuenta.strip().isdigit() else 0
    remotos = leer_git("remote").split()
    remoto = "origin" if "origin" in remotos else (remotos[0] if remotos else "")
    url = leer_git("remote", "get-url", remoto).strip() if remoto else ""

    # Cuándo se tocó por última vez: el último commit, el índice, lo que hay a primer nivel y lo que está a medio cambiar.
    fecha = "" if sin_commits else leer_git("log", "-1", "--format=%ct", "HEAD")
    tocado = [float(fecha.strip())] if fecha.strip().isdigit() else []
    indice = leer_git("rev-parse", "--git-path", "index").strip()
    if indice:
        tocado.append(d.mtime(indice if os.path.isabs(indice) else ruta / indice))
    tocado += [d.mtime(e.path) for e in d.hijos(ruta) if e.name not in (".DS_Store", ".git")]
    tocado += [d.mtime(ruta / c) for c in cambios[:200]]
    return {"ruta": str(ruta), "es_arbol": es_arbol, "rama": rama, "principal": str(principal),
            "cambios": len(cambios), "sin_subir": sin_subir, "guardados": len(stash), "otros_arboles": otros_arboles, "suelto": suelto,
            "sin_leer": sin_leer, "sin_commits": sin_commits, "submodulos_o_lfs": submodulos_o_lfs, "ramas": ramas, "stash": stash,
            "remoto": remoto, "url": url, "en_internet": d.remoto_en_internet(url), "puntas": sorted(puntas),
            "ignorados": ignorados, "locales": [i for i in ignorados if not sin_valor(i)],
            "tocado": max(tocado) if tocado else 0.0, "en_linea": None}


def comprobar_en_linea(d, estado):
    """¿Tiene el remoto, ahora mismo, todo lo local? True, False, o None si no se pudo preguntar. No cambia el proyecto."""
    if not estado["remoto"] or not estado["puntas"]:
        return False
    ssh = {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=8"}
    codigo, salida = d.git(estado["ruta"], "ls-remote", "--heads", estado["remoto"], timeout=25, entorno=ssh)
    if codigo != 0:
        return None
    remotas = {linea.split()[0] for linea in salida.splitlines() if linea.strip()}
    if not remotas:
        return False
    # Lo que el remoto tiene ahora y esta copia ya conoce: con eso basta casi siempre.
    conocidas = {r for r in remotas if d.git(estado["ruta"], "cat-file", "-e", r + "^{commit}")[0] == 0}
    faltan = [p for p in estado["puntas"] if p not in remotas and not any(
        d.git(estado["ruta"], "merge-base", "--is-ancestor", p, r)[0] == 0 for r in conocidas)]
    if not faltan:
        return True
    if conocidas == remotas:
        return False          # esta copia conoce todo lo que hay en el remoto, y aun así le falta algo de aquí
    # El remoto avanzó (o lo reescribieron) desde la última vez que se bajó: hay que mirar sus commits nuevos.
    return d.contiene_el_remoto(estado["ruta"], estado["url"], faltan, ssh)


def faltas_de_proyecto(estado):
    """Por qué borrar este proyecto perdería algo. Vacío: lo local está todo en el remoto (según el propio git)."""
    if estado["sin_leer"]:
        return ["no pude leer su estado con git"]
    faltas = []
    if estado["submodulos_o_lfs"]:
        faltas.append("tiene submódulos o archivos LFS, y no compruebo que estén subidos")
    if estado["es_arbol"]:
        # Una carpeta de trabajo solo tiene suyo lo que no está en un commit: sus commits y su rama viven en el principal.
        if not os.path.isdir(os.path.join(estado["principal"], ".git")):
            faltas.append("no encuentro su proyecto principal")
        if estado["cambios"]:
            faltas.append("%s sin guardar en git" % varios(estado["cambios"], "archivo con cambios", "archivos con cambios"))
        if estado["suelto"]:
            faltas.append("está en un commit suelto que no pertenece a ninguna rama")
        return faltas
    if not estado["remoto"]:
        faltas.append("no tiene copia fuera de esta Mac (ningún remoto de git)")
    elif not estado["en_internet"]:
        faltas.append("su remoto es otra carpeta de esta misma Mac, no internet")
    if estado["cambios"]:
        faltas.append("%s sin guardar en git" % varios(estado["cambios"], "archivo con cambios", "archivos con cambios"))
    if estado["sin_subir"]:
        faltas.append("%s sin subir" % varios(estado["sin_subir"], "commit", "commits"))
    if estado["guardados"]:
        faltas.append("%s con «stash»" % varios(estado["guardados"], "cambio apartado", "cambios apartados"))
    if estado["otros_arboles"]:
        faltas.append("%s de ella" % varios(estado["otros_arboles"], "carpeta de trabajo depende", "carpetas de trabajo dependen"))
    return faltas


def juzgar_proyecto(d, a, estado, en_linea=True):
    """(clase, consejo) de un proyecto. Pregunta al remoto solo si todo lo demás ya dice que se puede borrar."""
    dias = dias_desde(d, estado["tocado"])
    donde = remoto_legible(estado["url"]) or "su remoto"
    if estado["sin_commits"] and not estado["sin_leer"]:
        return "cuidado", "No lo borres: no tiene ningún commit todavía."
    if dias < a["dias_proyecto"] and not estado["sin_leer"]:
        return "activo", "En uso: se tocó %s." % hace(dias)
    faltas = faltas_de_proyecto(estado)
    if faltas:
        return "cuidado", "No lo borres todavía: %s." % "; ".join(faltas)
    aviso = ""
    if estado["locales"]:
        aviso = (" Ojo: tiene %s que no está en git (por ejemplo «%s»); va a la Papelera con todo lo demás."
                 % (varios(len(estado["locales"]), "archivo local", "archivos locales"), estado["locales"][0].rstrip("/")))
    if estado["es_arbol"]:
        return "contigo", ("No tiene cambios sin guardar, y su rama «%s» con todos sus commits sigue en el proyecto "
                           "principal «%s». Borrar esta copia no pierde código.%s"
                           % (estado["rama"], Path(estado["principal"]).name, aviso))
    if not en_linea:
        return "contigo", "Según git, está todo subido a %s." % donde
    estado["en_linea"] = comprobar_en_linea(d, estado)
    if estado["en_linea"] is None:
        return "cuidado", ("Según git está todo subido a %s, pero no pude comprobarlo en internet ahora. "
                           "Vuelve a analizar con conexión." % donde)
    if estado["en_linea"] is False:
        return "cuidado", "No lo borres: %s ya no tiene todo lo que hay aquí (o el repositorio no existe)." % donde
    return "contigo", ("Está completo en %s (comprobado ahora). Si lo borras no pierdes nada: se puede volver a bajar.%s"
                       % (donde, aviso))


def notas_dentro(d, ruta):
    """(cuántas, en qué subcarpeta hay más) notas o capturas en los primeros niveles de una carpeta de compilación."""
    args = ["/usr/bin/find", str(ruta), "-maxdepth", "3", "("]
    for i, patron in enumerate(SIN_NOTAS):
        args += (["-o"] if i else []) + ["-name", patron]
    args += [")", "-prune", "-o", "-type", "f", "("]
    for i, ext in enumerate(EXTENSIONES_DE_NOTAS):
        args += (["-o"] if i else []) + ["-iname", "*" + ext]
    _, salida = d.correr(args + [")", "-print"], timeout=30)
    base, cuenta = str(ruta).rstrip("/") + "/", {}
    lineas = [l for l in salida.splitlines() if l.startswith(base)]
    for linea in lineas:
        partes = linea[len(base):].split("/")
        if len(partes) > 1:
            cuenta[partes[0]] = cuenta.get(partes[0], 0) + 1
    return len(lineas), (max(sorted(cuenta), key=cuenta.get) if cuenta else "")


def analizar_proyectos(d, a):
    area = {"clave": "proyectos", "nombre": "Proyectos y documentos",
            "que_es": "Tus carpetas de trabajo: el código de cada proyecto, lo que se compiló dentro y tus documentos.",
            "tam_mb": 0.0}
    hallazgos, vistos, cuantos, viejos = [], set(), 0, 0
    raices = dict.fromkeys(raiz.resolve() for raiz in raices_de_proyectos(d, a) if raiz.is_dir())
    motor = Path(DIR).resolve()
    for raiz in raices:
        medidas = d.du(raiz, 2)
        if not any(padre in raices for padre in raiz.parents):
            area["tam_mb"] += medidas.get(str(raiz), 0.0)
        proyectos = buscar_proyectos(d, raiz, a["profundidad_proyectos"])

        for ruta in proyectos:
            real = ruta.resolve()
            if real in vistos or real == motor or motor in real.parents or real in motor.parents:
                continue          # tampoco un proyecto que se llevaría al propio Aligera
            vistos.add(real)
            propias = medidas if (ruta.parent == raiz and str(ruta) in medidas) else d.du(ruta, 1)
            mb = propias.get(str(ruta), 0.0)
            cuantos += 1
            if mb < a["min_proyecto_viejo_mb"]:
                continue
            estado = estado_de_proyecto(d, ruta)
            if not estado:
                continue
            dias = dias_desde(d, estado["tocado"])
            viejos += dias >= a["dias_proyecto"]
            if mb < a["min_mb"] and dias < a["dias_proyecto"]:
                continue          # chico y en uso: no mueve la aguja. Uno viejo sí se lista, para saber si está subido.
            clase, consejo = juzgar_proyecto(d, a, estado, a["comprobar_en_linea"])
            nombre = ruta.name

            # Las carpetas que el proyecto vuelve a crear solo.
            regenerable_mb = 0.0
            for ignorado in estado["ignorados"]:
                base = ignorado.rstrip("/").split("/")[-1]
                carpeta = ruta / ignorado.rstrip("/")
                if base not in REGENERABLES or not carpeta.is_dir() or carpeta.is_symlink():
                    continue
                sub = propias.get(str(carpeta))
                if sub is None:
                    sub = d.tam_mb(carpeta)
                regenerable_mb += sub
                if sub < a["min_mb"] or clase == "contigo":     # si se recomienda borrar el proyecto entero, ya va incluida
                    continue
                notas, donde = notas_dentro(d, carpeta) if base in PUEDEN_TENER_NOTAS else (0, "")
                extra = ""
                if notas:
                    extra = (" Dentro hay %s%s: si quieres conservar alguna, sácala antes."
                             % (varios(notas, "nota o captura", "notas o capturas"), " (por ejemplo en «%s»)" % donde if donde else ""))
                quieta = min(dias, dias_desde(d, uso_de_carpeta(d, carpeta)))
                if quieta < a["dias_compilacion_de_proyecto"]:
                    sub_clase, sub_consejo = "activo", "Se usó %s: mejor no tocarla ahora." % hace(quieta)
                else:
                    sub_clase = "contigo"
                    sub_consejo = "No se usa %s. Va a la Papelera y se vuelve a crear cuando haga falta.%s" % (hace(quieta), extra)
                hallazgos.append(hallazgo(
                    "compilacion", str(carpeta), "«%s» de %s" % (ignorado.rstrip("/"), nombre), REGENERABLES[base], sub,
                    sub_clase, sub_consejo, detalle=quieto(quieta, "usada", "sin usar"), accion="papelera",
                    ruta=carpeta, proyecto=str(ruta), ignorado=ignorado.rstrip("/"), notas=notas))

            if estado["es_arbol"]:
                titulo = "Carpeta de trabajo «%s»" % nombre
                que_es = ("Una copia de trabajo extra del proyecto «%s» (git worktree), en la rama «%s». Comparte el "
                          "historial con el proyecto principal." % (Path(estado["principal"]).name, estado["rama"]))
            else:
                titulo = "Proyecto «%s»" % nombre
                que_es = "Una carpeta de código con su historial de git."
            partes = [quieto(dias, "tocado", "sin tocar")]
            if remoto_legible(estado["url"]):
                partes.append(remoto_legible(estado["url"]))
            if regenerable_mb >= 100:
                partes.append("%s son compilaciones" % tam(regenerable_mb))
            hallazgos.append(hallazgo("proyecto", str(ruta), titulo, que_es, mb, clase, consejo,
                                      detalle=" · ".join(partes), accion="papelera", ruta=ruta,
                                      es_arbol=estado["es_arbol"], principal=estado["principal"]))

        # Carpetas grandes sin git que nadie toca: no se recomienda borrarlas, solo se avisa.
        con_proyecto = {str(p) for p in proyectos} | {str(pp) for p in proyectos for pp in p.parents}
        for e in d.hijos(raiz):
            if e.name.startswith(".") or not e.is_dir(follow_symlinks=False) or e.path in con_proyecto:
                continue
            mb = medidas.get(e.path, 0.0)
            if mb < a["min_carpeta_sin_git_mb"]:
                continue
            dias = dias_desde(d, max([d.mtime(e.path)] + [d.mtime(h.path) for h in d.hijos(e.path)]))
            if dias < a["dias_carpeta_sin_git"]:
                continue
            hallazgos.append(hallazgo("carpeta", e.path, "Carpeta «%s»" % e.name,
                                      "Una carpeta tuya sin historial de git.", mb, "cuidado",
                                      "No tiene copia en git: si la borras, se pierde. Revísala tú antes de decidir.",
                                      detalle="sin tocar %s" % hace(dias), ruta=e.path))
    area["tam_mb"] = round(area["tam_mb"], 1)
    if cuantos:
        area["detalle"] = "%s; %s más de %d días sin tocarse." % (
            varios(cuantos, "carpeta con git", "carpetas con git"),
            varios(viejos, "lleva", "llevan") if viejos else "ninguna lleva", a["dias_proyecto"])
    return area, hallazgos


# --- chats de Claude Code

def proyecto_del_chat(archivo):
    """La carpeta donde trabajaba un chat, leída de sus primeras líneas."""
    try:
        with open(archivo, "r", encoding="utf-8", errors="replace") as f:
            for _ in range(30):
                linea = f.readline()
                if not linea:
                    break
                m = re.search(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"', linea)
                if m:
                    return json.loads('"%s"' % m.group(1))
    except (OSError, ValueError):
        pass
    return ""


def analizar_chats(d, a):
    base = d.casa / ".claude" / "projects"
    rutas = [d.casa / ".claude", d.casa / "Library" / "Application Support" / "Claude"]
    area = {"clave": "claude", "nombre": "Claude",
            "que_es": "Los chats guardados de Claude Code, su memoria y los datos de la app de Claude. "
                      "Los datos de la app no se borran a mano: se rompería.",
            "tam_mb": round(sum(d.tam_mb(r) for r in rutas if r.is_dir()), 1)}
    hallazgos, cuenta = [], [0, 0.0, 0, 0.0]       # chats, MB, chats viejos, MB
    for carpeta in d.hijos(base):
        if not carpeta.is_dir(follow_symlinks=False):
            continue
        tam_carpetas = d.du(carpeta.path, 1)
        chats = {}       # uuid -> [última vez, MB, nombres]
        for e in d.hijos(carpeta.path):
            identidad = e.name[:-6] if e.name.endswith(".jsonl") else e.name
            if not UUID.fullmatch(identidad) or e.is_symlink():
                continue      # «memory» y lo demás no se toca nunca
            mb = tam_carpetas.get(e.path, 0.0) if e.is_dir(follow_symlinks=False) else d.tam_archivo_mb(e.path)
            chat = chats.setdefault(identidad, [0.0, 0.0, []])
            chat[0] = max(chat[0], d.mtime(e.path))
            chat[1] += mb
            chat[2].append(e.name)
        viejos = {u: c for u, c in chats.items() if dias_desde(d, c[0]) >= a["dias_chats"]}
        mb = sum(c[1] for c in viejos.values())
        cuenta = [cuenta[0] + len(chats), cuenta[1] + sum(c[1] for c in chats.values()), cuenta[2] + len(viejos), cuenta[3] + mb]
        if not viejos or mb < a["min_chats_mb"]:
            continue
        mas_nuevo = max(chats.values(), key=lambda c: c[0])
        muestra = next((n for n in mas_nuevo[2] if n.endswith(".jsonl")), "")
        proyecto = proyecto_del_chat(os.path.join(carpeta.path, muestra)) if muestra else ""
        nombre = Path(proyecto).name if proyecto else carpeta.name
        falta = bool(proyecto) and not os.path.isdir(proyecto)
        mas_reciente = min(dias_desde(d, c[0]) for c in viejos.values())
        hallazgos.append(hallazgo(
            "chats", carpeta.name, "%s de «%s»" % (varios(len(viejos), "chat viejo", "chats viejos"), nombre),
            "Conversaciones guardadas de Claude Code en ese proyecto. Sirven para reabrir un chat o buscar en él; "
            "el código del proyecto no está aquí.",
            mb, "contigo",
            ("No se abre %s%s. Va a la Papelera; después ya no se puede reabrir." if len(viejos) == 1 else
             "No se abren %s%s. Van a la Papelera; después ya no se pueden reabrir.") %
            (hace(mas_reciente), " y el proyecto ya no está en el disco" if falta else ""),
            detalle="%s de %d · el más reciente, %s" % (varios(len(viejos), "chat", "chats"), len(chats), hace(mas_reciente)),
            accion="papelera", ruta=carpeta.path,
            archivos=sorted(n for c in viejos.values() for n in c[2]), nombre=nombre))
    if cuenta[0]:
        area["detalle"] = "%s de Claude Code %s %s; %s más de %d días sin abrirse%s." % (
            varios(cuenta[0], "chat guardado", "chats guardados"), "ocupa" if cuenta[0] == 1 else "ocupan", tam(cuenta[1]),
            varios(cuenta[2], "lleva", "llevan") if cuenta[2] else "ninguno lleva", a["dias_chats"],
            " (%s)" % tam(cuenta[3]) if cuenta[2] else "")
    return area, hallazgos


# --- descargas, apps y cachés

def datos_de_descarga(d, ruta):
    try:
        datos = os.lstat(ruta)
    except OSError:
        return None
    ultimo = max(datos.st_mtime, getattr(datos, "st_birthtime", 0.0), d.ultimo_uso(ruta))
    tam_bytes = medidas_de_ruta(ruta)[2] if stat.S_ISDIR(datos.st_mode) else datos.st_size
    if tam_bytes is None:
        return None
    return dias_desde(d, ultimo), {"inodo": datos.st_ino, "tam_bytes": tam_bytes}


def analizar_descargas(d, a):
    base = d.casa / "Downloads"
    medidas = d.du(base, 1)
    area = {"clave": "descargas", "nombre": "Descargas", "que_es": "Lo que bajaste de internet: instaladores, comprimidos, documentos.",
            "tam_mb": round(medidas.get(str(base), 0.0), 1)}
    hallazgos = []
    for e in d.hijos(base):
        if e.name.startswith(".") or e.is_symlink():
            continue
        es_carpeta = e.is_dir(follow_symlinks=False)
        mb = medidas.get(e.path, 0.0) if es_carpeta else d.tam_archivo_mb(e.path)
        if mb < a["min_mb"]:
            continue
        datos = datos_de_descarga(d, e.path)
        if not datos or datos[0] < a["dias_descargas"]:
            continue
        dias, identidad = datos
        ext = os.path.splitext(e.name)[1].lower()
        if ext in (".dmg", ".pkg"):
            que_es = "Un instalador. Una vez instalada la app, ya no hace falta."
        elif ext in (".zip", ".tar", ".gz", ".tgz", ".rar", ".7z", ".xip"):
            que_es = "Un archivo comprimido. Si ya lo descomprimiste, es una copia de más."
        else:
            que_es = "Una carpeta que bajaste." if es_carpeta else "Un archivo que bajaste."
        hallazgos.append(hallazgo("descarga", e.name, "Descarga «%s»" % e.name, que_es, mb, "contigo",
                                  "Lleva ahí %s sin abrirse. Va a la Papelera." % hace(dias).replace("hace ", ""),
                                  detalle="sin abrir %s" % hace(dias), accion="papelera", ruta=e.path, **identidad))
    return area, hallazgos


def carpetas_de_apps(d, a):
    propias = a.get("carpetas_apps") or []
    return [Path(t.replace("~", str(d.casa), 1) if t.startswith("~") else t) for t in propias] or d.carpetas_de_apps()


def identidad_de_app(d, ruta):
    return str((d.plist(Path(ruta) / "Contents" / "Info.plist") or {}).get("CFBundleIdentifier") or "")


def analizar_apps(d, a):
    area = {"clave": "apps", "nombre": "Apps", "que_es": "Las aplicaciones instaladas, juegos incluidos.", "tam_mb": 0.0}
    hallazgos, todas = [], []
    for base in carpetas_de_apps(d, a):
        if not base.is_dir():
            continue
        medidas = d.du(base, 1)
        area["tam_mb"] += medidas.get(str(base), 0.0)
        for e in d.hijos(base):
            if e.is_symlink() or not e.is_dir(follow_symlinks=False):
                continue
            mb, es_app = medidas.get(e.path, 0.0), e.name.endswith(".app")
            nombre = e.name[:-4] if es_app else e.name
            todas.append((mb, nombre))
            if mb < a["min_app_mb"]:
                continue
            usada = d.uso_de_app(e.path)
            dias = dias_desde(d, usada)
            if usada and dias < a["dias_app"]:
                continue
            if not usada and mb < a["min_app_sin_pistas_mb"]:
                continue          # sin pistas de uso no se recomienda nada, salvo que sea enorme
            # Una app suelta se puede llevar a la Papelera desde Aligera; una carpeta de apps, o una app
            # protegida, solo se señala.
            la_lleva = es_app and identidad_de_app(d, e.path) not in a["apps_protegidas"]
            como = ("puedes llevarla a la Papelera desde aquí (sus datos y ajustes se quedan en tu Mac)" if la_lleva
                    else "ábrela en el Finder y arrastra a la Papelera lo que ya no uses" if not es_app
                    else "arrástrala a la Papelera desde Aplicaciones")
            if usada:
                detalle = "sin señales de uso %s" % hace(dias)
                consejo = ("No encuentro señales de que la hayas abierto desde %s (macOS no anota la fecha exacta). "
                           "Si ya no la usas, %s." % (hace(dias), como))
            else:
                detalle = "no sé cuándo se usó"
                consejo = "No sé cuándo la abriste por última vez: macOS no lo anota. Ocupa mucho; si ya no la usas, %s." % como
            hallazgos.append(hallazgo("app", e.path, ("App «%s»" if es_app else "Carpeta de apps «%s»") % nombre,
                                      "Una aplicación instalada." if es_app else "Una carpeta con aplicaciones instaladas.",
                                      mb, "contigo", consejo, detalle=detalle, accion="papelera" if la_lleva else None,
                                      ruta=e.path, solo_aviso=not la_lleva))
    if todas:
        area["detalle"] = "Las más grandes: %s." % ", ".join("%s (%s)" % (n, tam(mb)) for mb, n in sorted(todas, reverse=True)[:3])
    area["tam_mb"] = round(area["tam_mb"], 1)
    return area, hallazgos


def analizar_caches(d, a):
    base = d.casa / "Library" / "Caches"
    medidas = d.du(base, 1)
    area = {"clave": "caches", "nombre": "Cachés",
            "que_es": "Copias temporales que las apps y las herramientas guardan para ir más rápido. Se vuelven a crear solas.",
            "tam_mb": medidas.get(str(base), 0.0)}
    hallazgos = []
    for e in d.hijos(base):
        mb = medidas.get(e.path, 0.0)
        if mb < a["min_cache_mb"] or e.is_symlink() or not e.is_dir(follow_symlinks=False):
            continue
        if e.name.startswith("com.apple.") and e.name != "com.apple.dt.Xcode":
            continue          # las del sistema las maneja macOS
        hallazgos.append(hallazgo("cache", e.path, "Caché de «%s»" % e.name,
                                  "Datos temporales de esa app. Se vuelven a crear solos cuando la app los necesita.",
                                  mb, "contigo", "Se puede borrar sin perder nada tuyo. Cierra antes la app que la usa.",
                                  accion="borrar", ruta=e.path))
    for relativa, nombre, que_es, accion in CACHES_CONOCIDAS:
        ruta = d.casa / relativa
        if not ruta.is_dir() or ruta.is_symlink():
            continue
        mb = d.tam_mb(ruta)
        if "CoreSimulator" not in relativa:      # esa ya está contada en «Simuladores de iOS»
            area["tam_mb"] += mb
        if mb >= a["min_cache_mb"]:
            consejo = ("Se puede borrar sin perder nada tuyo: se vuelve a bajar o a crear cuando haga falta." if accion == "borrar"
                       else "Va a la Papelera. Si alguna herramienta echa algo en falta, lo recuperas de ahí antes de vaciarla.")
            hallazgos.append(hallazgo("cache", str(ruta), nombre, que_es, mb, "contigo", consejo, accion=accion, ruta=ruta))
    area["tam_mb"] = round(area["tam_mb"], 1)
    return area, hallazgos


# ------------------------------------------------------------------- análisis

FASES = (
    ("Xcode", analizar_xcode),
    ("Simuladores", analizar_simuladores),
    ("Proyectos", analizar_proyectos),
    ("Chats de Claude", analizar_chats),
    ("Descargas", analizar_descargas),
    ("Apps", analizar_apps),
    ("Cachés", analizar_caches),
)
ORDEN_DE_CLASES = {"sola": 0, "contigo": 1, "cuidado": 2, "activo": 3}


def resumir(informe):
    """Pone al día los totales de un informe a partir de sus hallazgos."""
    hallazgos = informe["hallazgos"]
    hallazgos.sort(key=lambda h: (ORDEN_DE_CLASES.get(h["clase"], 9), -h["tam_mb"]))
    informe["sola_mb"] = round(sum(h["tam_mb"] for h in hallazgos if h["clase"] == "sola"), 1)
    # Todo el grupo «decides tú», apps incluidas: es la misma suma que el usuario ve encima de esa lista.
    informe["contigo_mb"] = round(sum(h["tam_mb"] for h in hallazgos if h["clase"] == "contigo"), 1)
    return informe


def analizar(d, cfg):
    """El análisis completo. Solo lee. Devuelve el informe (y va diciendo por dónde va)."""
    a = ajustes(cfg)
    informe = {"cuando": d.ahora(), "segundos": 0, "disco": d.espacio(), "areas": [], "hallazgos": [], "ajustes": {
        "dias_proyecto": a["dias_proyecto"], "dias_chats": a["dias_chats"], "en_linea": bool(a["comprobar_en_linea"])}}
    por_id = {}
    for paso, (fase, funcion) in enumerate(FASES, 1):
        d.progreso(fase, paso, len(FASES))
        try:
            area, hallazgos = funcion(d, a)
        except Exception as error:      # una parte que falla no tumba el resto del análisis
            area, hallazgos = {"clave": fase, "nombre": fase, "que_es": "No pude analizar esta parte (%s)." % type(error).__name__,
                               "tam_mb": 0.0}, []
        for h in hallazgos:
            h["area"] = area["clave"]       # para que la ventana «Disco» los pueda agrupar por zona
            por_id.setdefault(h["id"], h)
        informe["areas"].append(area)
    informe["hallazgos"] = list(por_id.values())
    informe["areas"].sort(key=lambda x: -x["tam_mb"])
    resto = informe["disco"]["total_mb"] - informe["disco"]["libre_mb"] - sum(x["tam_mb"] for x in informe["areas"])
    if resto > 1024:
        informe["areas"].append({"clave": "resto", "nombre": "Lo demás", "tam_mb": round(resto, 1),
                                 "que_es": "El sistema, tus fotos, música y películas, el correo y los datos de otras apps. "
                                           "Aligera no lo analiza."})
    informe["segundos"] = round(d.ahora() - informe["cuando"])
    return resumir(informe)


# -------------------------------------------------------------------- aplicar

def dentro_de(ruta, raiz):
    """¿Está `ruta` de verdad dentro de `raiz` (sin ser la raíz) y sin enlaces por el camino?"""
    ruta, raiz = Path(ruta), Path(raiz)
    try:
        relativa = ruta.relative_to(raiz)
        real, base = ruta.resolve(), raiz.resolve()
    except (ValueError, OSError):
        return False
    return bool(relativa.parts) and ".." not in relativa.parts and not ruta.is_symlink() and real == base / relativa


def raices_de_proyectos(d, a):
    return [Path(t.replace("~", str(d.casa), 1) if t.startswith("~") else t) for t in a["carpetas_proyectos"]]


def con_minuscula(texto):
    return texto[:1].lower() + texto[1:]


def aplicar_uno(d, a, h):
    """Borra (o lleva a la Papelera) lo que dice un hallazgo, tras volver a comprobarlo.

    Devuelve (terminado, texto, MB liberados en un borrado parcial).
    """
    titulo, cuanto = h["titulo"], tam(h["tam_mb"])

    def no(por_que):
        return False, "%s: %s" % (titulo, por_que), None

    def resultado(bien, frase):
        return (True, "%s (%s)." % (frase, cuanto), None) if bien else no("no pude; quedó como estaba.")

    def borrar(frase):
        estado, liberado, queda = d.borrar(ruta)
        if estado == "a medias":
            h["tam_mb"] = round(queda, 1)
            return False, "%s: Borré una parte; el resto no se pudo borrar (permisos)." % titulo, liberado
        if estado == "entero":
            return resultado(True, frase)
        return no("no pude completar el borrado.")

    if h.get("clase") not in ("sola", "contigo"):
        return no("esto no lo borra Aligera; decide tú.")
    tipo, ruta, casa = h["tipo"], Path(h["ruta"]), d.casa
    if tipo == "cache":
        accion = next((accion for relativa, _, _, accion in CACHES_CONOCIDAS if ruta == casa / relativa), None)
        if ruta.parent == casa / "Library" / "Caches":
            accion = "borrar"
    else:
        accion = {"derived": "borrar", "soporte": "borrar", "sim": "simulador", "proyecto": "papelera",
                  "compilacion": "papelera", "chats": "papelera", "descarga": "papelera", "app": "papelera"}.get(tipo)
    if tipo == "app" and h.get("extra", {}).get("solo_aviso"):
        if h.get("accion") is None:
            return no("esto no lo borra Aligera; decide tú.")
        accion = None
    if not accion or h.get("accion") != accion:
        return no("El análisis no cuadra con lo que hay; vuelve a analizar.")
    if not ruta.is_absolute() or not os.path.lexists(ruta):
        return no("ya no está.")
    real, propio = str(ruta.resolve()), str(Path(DIR).resolve())
    if (real == str(casa.resolve()) or real == propio or real.startswith(propio + os.sep)
            or (tipo == "proyecto" and Path(real) in Path(propio).parents)):
        return no("no se toca.")

    if tipo == "app":       # lo único que puede estar fuera de la carpeta personal: /Applications
        if (not ruta.name.endswith(".app") or ruta.is_symlink() or not ruta.is_dir()
                or not any(ruta.parent == base and real == str(base.resolve() / ruta.name) for base in carpetas_de_apps(d, a))):
            return no("la ruta no es la esperada; no la toco.")
        if identidad_de_app(d, ruta) in a["apps_protegidas"]:
            return no("está en tu lista de apps que no se tocan.")
        usada = d.uso_de_app(ruta)
        if usada and dias_desde(d, usada) < a["dias_app"]:
            return no("está abierta o hay señales de que la usaste hace poco; vuelve a analizar.")
        if not d.a_la_papelera(ruta):
            return no("macOS no me deja moverla (suele pedir tu contraseña). Arrástrala tú a la Papelera desde el Finder.")
        return resultado(True, "Llevé a la Papelera la %s" % con_minuscula(titulo))

    if not dentro_de(ruta, casa):
        return no("está fuera de tu carpeta personal; no lo toco.")

    if tipo in ("derived", "soporte"):
        raiz = casa / "Library" / "Developer" / "Xcode"
        partes = ruta.relative_to(raiz).parts if dentro_de(ruta, raiz) else ()
        if (not ruta.is_dir() or len(partes) != 2
                or not (partes[0] == "DerivedData" if tipo == "derived" else partes[0].endswith(" DeviceSupport"))):
            return no("la ruta no es la esperada; no la toco.")
        # Una compilación usa las compilaciones guardadas; los símbolos de un dispositivo solo los lee un depurador.
        if tipo == "derived" and d.hay_compilacion():
            return no("hay una compilación en marcha; inténtalo cuando termine.")
        if tipo == "soporte" and d.hay_depuracion():
            return no("hay una sesión de depuración abierta; inténtalo cuando la cierres.")
        if tipo == "derived":
            proyecto, dias = uso_de_compilacion(d, ruta)
            minimo = 1 if proyecto and not os.path.exists(proyecto) else a["dias_compilaciones"]
            if dias < minimo:
                return no("%s; vuelve a analizar." % ("se usó hoy" if dias < 1 else "se usó hace poco"))
            return borrar("Borré la %s" % con_minuscula(titulo))
        if h["clase"] == "sola":
            modelo, version = version_de(ruta.name)
            otras = (version_de(e.name) for e in d.hijos(ruta.parent) if e.is_dir(follow_symlinks=False))
            if dias_desde(d, d.mtime(ruta)) < a["dias_soporte"] or not any(m == modelo and v > version for m, v in otras):
                return no("ya no coincide con el análisis; vuelve a analizar.")
        return borrar("Borré los %s" % con_minuscula(titulo))

    if tipo == "cache":
        if ruta.is_symlink() or not ruta.is_dir():
            return no("ya no es una carpeta de caché; vuelve a analizar.")
        if d.hay_compilacion():
            return no("hay una compilación en marcha; inténtalo cuando termine.")
        if ruta == casa / ".gradle" / "caches" and d.hay_gradle():
            return no("Gradle está abierto y la está usando; cierra Android Studio o espera a que termine.")
        if accion == "papelera":
            return resultado(bool(d.a_la_papelera(ruta, "Cache de herramientas")), "Llevé a la Papelera la %s" % con_minuscula(titulo))
        return borrar("Borré la %s" % con_minuscula(titulo))

    if tipo == "sim":
        udid = h["extra"].get("udid", "")
        if not UUID.fullmatch(udid) or ruta != casa / "Library" / "Developer" / "CoreSimulator" / "Devices" / udid:
            return no("la ruta no es la esperada; no lo toco.")
        datos = d.plist(ruta / "device.plist") or {}
        if datos.get("state") != 1 or udid.upper() in d.udids_encendidos():
            return no("está encendido; no lo toco.")
        if dias_desde(d, max(segundos_de(datos.get("lastUsedAt")), d.mtime(ruta / "device.plist"))) < a["dias_simulador"]:
            return no("se usó después del análisis; no lo toco.")
        if d.hay_compilacion():
            return no("hay una compilación o unas pruebas en marcha; inténtalo cuando terminen.")
        return resultado(d.borrar_simulador(udid), "Borré el %s" % con_minuscula(titulo))

    if tipo == "proyecto":
        if not any(dentro_de(ruta, raiz) for raiz in raices_de_proyectos(d, a)):
            return no("no está en tus carpetas de proyectos; no lo toco.")
        estado = estado_de_proyecto(d, ruta)
        if not estado:
            return no("ya no es un repositorio de git; no lo toco.")
        clase, consejo = juzgar_proyecto(d, a, estado.copy(), en_linea=True)  # conservar el estado local para compararlo
        if clase != "contigo":
            return no("cambió desde el análisis. %s" % consejo)
        actual = estado_de_proyecto(d, ruta)
        if actual and actual["sin_leer"]:
            return no("no pude leer su estado con git; vuelve a analizar.")
        if actual != estado:        # la consulta al remoto puede tardar mientras el usuario sigue trabajando
            return no("cambió mientras lo comprobaba; vuelve a analizar.")
        destino = d.a_la_papelera(ruta)
        if destino and estado["es_arbol"]:
            d.podar_arboles(estado["principal"], ruta)
        return resultado(bool(destino), "Llevé a la Papelera %s %s" % ("la" if estado["es_arbol"] else "el", con_minuscula(titulo)))

    if tipo == "compilacion":
        proyecto, ignorado = Path(h["extra"].get("proyecto", "")), h["extra"].get("ignorado", "")
        if not ignorado or ruta != proyecto / ignorado or not dentro_de(ruta, proyecto) or ruta.name not in REGENERABLES:
            return no("la ruta no es la esperada; no la toco.")
        if not any(dentro_de(proyecto, raiz) for raiz in raices_de_proyectos(d, a)):
            return no("no está en tus carpetas de proyectos; no la toco.")
        if d.git(proyecto, "check-ignore", "-q", ignorado)[0] != 0:
            return no("git ya no la ignora (puede tener algo tuyo); no la toco.")
        if d.hay_compilacion():
            return no("hay una compilación en marcha; inténtalo cuando termine.")
        if dias_desde(d, uso_de_carpeta(d, ruta)) < a["dias_compilacion_de_proyecto"]:
            return no("se usó después del análisis; no la toco.")
        return resultado(bool(d.a_la_papelera(ruta, "%s de %s" % (ruta.name, proyecto.name))), "Llevé a la Papelera %s" % titulo)

    if tipo == "chats":
        base = casa / ".claude" / "projects"
        if ruta.parent != base or not dentro_de(ruta, base):
            return no("la ruta no es la esperada; no los toco.")
        mover = []
        for nombre in h["extra"].get("archivos", []):
            identidad = nombre[:-6] if nombre.endswith(".jsonl") else nombre
            uno = ruta / nombre
            if not UUID.fullmatch(identidad) or uno.is_symlink() or not os.path.lexists(uno):
                continue
            if dias_desde(d, d.mtime(uno)) < a["dias_chats"]:
                return no("alguno se abrió después del análisis; vuelve a analizar.")
            mover.append(uno)
        if not mover:
            return no("ya no están.")
        caja = casa / ".Trash" / ("Chats de Claude - %s - %s" % (re.sub(r"[/:]", "-", h["extra"].get("nombre", ruta.name)),
                                                                time.strftime("%Y-%m-%d %H.%M.%S")))
        try:
            caja.mkdir(parents=True)
            for uno in mover:
                os.rename(uno, caja / uno.name)
        except OSError:
            return no("no pude llevarlos todos a la Papelera.")
        return resultado(True, "Llevé a la Papelera %s" % titulo)

    if tipo == "descarga":
        if ruta.parent != casa / "Downloads" or not dentro_de(ruta, casa / "Downloads"):
            return no("la ruta no es la esperada; no la toco.")
        datos = datos_de_descarga(d, ruta)
        if (not datos or datos[0] < a["dias_descargas"]
                or any(h["extra"].get(k) != v for k, v in datos[1].items())):
            return no("se abrió o cambió después del análisis; vuelve a analizar.")
        return resultado(bool(d.a_la_papelera(ruta)), "Llevé a la Papelera la %s" % con_minuscula(titulo))

    return no("no sé borrar esto.")


def aplicar(d, cfg, informe, pedidos, anotar=None):
    """Aplica los hallazgos pedidos (sus id, o «seguro» para todo lo de la clase «sola»)."""
    a = ajustes(cfg)
    por_id = {h["id"]: h for h in informe.get("hallazgos", [])}
    if list(pedidos) == ["seguro"]:
        elegidos = [h for h in informe.get("hallazgos", []) if h["clase"] == "sola"]
    elif all(p in por_id for p in pedidos):
        elegidos = [por_id[p] for p in pedidos]
    else:
        return {"lineas": [{"tipo": "error", "texto": "Eso ya no está en el último análisis. Vuelve a analizar."}],
                "liberado_mb": 0, "papelera_mb": 0}
    lineas, liberado, papelera, hechos, a_papelera = [], 0.0, 0.0, set(), 0
    for h in elegidos:
        try:
            hecho, texto, parcial = aplicar_uno(d, a, h)
        except Exception as error:      # un fallo con una cosa no impide seguir con las demás
            hecho, texto, parcial = False, "%s: falló (%s); no la toqué más." % (h["titulo"], type(error).__name__), None
        lineas.append({"tipo": "ok" if hecho else "aviso", "texto": texto})
        if parcial is not None:
            liberado += parcial
            if anotar:
                anotar("[disco] %s" % texto)
        if not hecho:
            continue
        hechos.add(h["id"])
        if h["accion"] == "papelera":
            papelera += h["tam_mb"]
            a_papelera += 1
        else:
            liberado += h["tam_mb"]
        if anotar:
            anotar("[disco] %s" % texto)
    if not elegidos:
        lineas.append({"tipo": "info", "texto": "No hay nada que limpiar."})
    if a_papelera:
        lineas.append({"tipo": "info", "texto": "Lo que fue a la Papelera libera su espacio cuando la vacíes (%s)." % tam(papelera)})
    informe["hallazgos"] = [h for h in informe.get("hallazgos", []) if h["id"] not in hechos]
    informe["disco"] = d.espacio()
    resumir(informe)
    return {"lineas": lineas, "liberado_mb": round(liberado, 1), "papelera_mb": round(papelera, 1)}


# ------------------------------------------------------- ajustes desde la app

ERROR_CONFIG = "Tu config.json tiene un error y no lo toco. Arréglalo o vuelve a los ajustes de fábrica."


def ajustes_para_la_app(d):
    """Lo que enseña «Ajustes» en la ventana «Disco»: los valores de ahora y los de fábrica."""
    a = ajustes(leer_ajustes_propios(d.carpeta / "config.json"))
    carpetas = [str(c) for c in a["carpetas_proyectos"]]
    return {"numeros": {clave: a[clave] for clave in AJUSTABLES},
            "de_fabrica": {clave: CONFIG_DISCO[clave] for clave in AJUSTABLES},
            "comprobar_en_linea": bool(a["comprobar_en_linea"]),
            "carpetas": [{"ruta": texto, "existe": raiz.is_dir()} for texto, raiz in zip(carpetas, raices_de_proyectos(d, a))],
            "cambiado": any(a[clave] != CONFIG_DISCO[clave]
                            for clave in list(AJUSTABLES) + ["comprobar_en_linea", "carpetas_proyectos"])}


def guardar_ajuste(d, clave, valor, mensaje=""):
    """Guarda un ajuste del disco en config.json («disco»). El de fábrica no se guarda: se quita la línea."""
    ruta = d.carpeta / "config.json"
    propio = leer_ajustes_propios(ruta)
    seccion = dict(propio.get("disco") or {})
    if clave is None:        # volver a los ajustes de fábrica en una sola escritura
        for nombre in list(AJUSTABLES) + ["comprobar_en_linea", "carpetas_proyectos"]:
            seccion.pop(nombre, None)
    elif valor is None or valor == CONFIG_DISCO[clave]:
        seccion.pop(clave, None)
    else:
        seccion[clave] = valor
    if seccion:
        propio["disco"] = seccion
    else:
        propio.pop("disco", None)
    try:
        texto = json.dumps(propio, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    except (ValueError, RecursionError):
        return False, ERROR_CONFIG
    escribir_atomico(ruta, texto)
    return True, mensaje


def cambiar_ajuste(d, resto):
    """`ajuste <clave> <valor>`, `ajuste <clave> fabrica` o `ajuste fabrica` (todos). Devuelve (bien, texto)."""
    if resto == ["fabrica"]:
        return guardar_ajuste(d, None, None, "disco: todo de vuelta a los ajustes de fábrica")
    if len(resto) != 2:
        return False, "Uso: disco ajuste <clave> <valor> | disco ajuste <clave> fabrica | disco ajuste fabrica"
    clave, texto = resto[0], resto[1].lower()
    if clave == "comprobar_en_linea":
        if texto not in ("si", "sí", "no", "fabrica"):
            return False, "«comprobar_en_linea» se pone en «si» o en «no»."
        valor = None if texto == "fabrica" else texto != "no"
    elif clave in AJUSTABLES:
        minimo, maximo = AJUSTABLES[clave]
        if texto == "fabrica":
            valor = None
        elif re.fullmatch(r"\d{1,6}", texto) and minimo <= int(texto) <= maximo:
            valor = int(texto)
        else:
            return False, "«%s» tiene que ser un número entre %d y %d." % (clave, minimo, maximo)
    else:
        return False, "No conozco el ajuste «%s»." % clave
    dicho = "el de fábrica" if valor is None else ("sí" if valor is True else "no" if valor is False else str(valor))
    return guardar_ajuste(d, clave, valor, "disco: %s = %s" % (clave, dicho))


def cambiar_carpeta(d, resto):
    """`carpeta agregar <ruta>` o `carpeta quitar <ruta>`: dónde se buscan proyectos. Devuelve (bien, texto)."""
    if len(resto) != 2 or resto[0] not in ("agregar", "quitar"):
        return False, "Uso: disco carpeta agregar <carpeta> | disco carpeta quitar <carpeta>"
    orden, texto = resto
    a = ajustes(leer_ajustes_propios(d.carpeta / "config.json"))
    lista = [str(c) for c in a["carpetas_proyectos"]]
    if orden == "quitar":
        if texto not in lista:
            return False, "Esa carpeta no está en la lista."
        return guardar_ajuste(d, "carpetas_proyectos", [c for c in lista if c != texto],
                              "disco: ya no se buscan proyectos en %s" % texto)
    ruta = Path(texto.replace("~", str(d.casa), 1) if texto.startswith("~") else texto)
    if not ruta.is_absolute() or not ruta.is_dir():
        return False, "Esa carpeta no existe."
    real, casa = ruta.resolve(), d.casa.resolve()
    if real == casa or real in casa.parents:
        return False, "Elige una carpeta más concreta que tu carpeta personal entera."
    if casa not in real.parents:        # fuera de la carpeta personal Aligera no borra nada: mejor ni buscar ahí
        return False, "Solo busco proyectos dentro de tu carpeta personal."
    interna = (casa / ".claude").resolve()
    if real == interna or interna in real.parents:
        return False, "Ahí están tus chats y Aligera; no busco proyectos ahí."
    if real == casa / "Library" or casa / "Library" in real.parents:
        return False, "En la Biblioteca no hay proyectos tuyos; elige otra carpeta."
    nueva = corta(d, real)
    if nueva in lista or any(raiz.resolve() == real for raiz in raices_de_proyectos(d, a) if raiz.is_dir()):
        return True, ""         # ya estaba: no hay nada que cambiar ni que anotar
    return guardar_ajuste(d, "carpetas_proyectos", lista + [nueva],
                          "disco: ahora también se buscan proyectos en %s" % nueva)


def imprimir_ajustes(datos):
    print("Ajustes del análisis del disco (se guardan en config.json, dentro de \"disco\"):")
    for clave in AJUSTABLES:
        distinto = datos["numeros"][clave] != datos["de_fabrica"][clave]
        print("  %-30s %s%s" % (clave, datos["numeros"][clave], "   (de fábrica: %s)" % datos["de_fabrica"][clave] if distinto else ""))
    print("  %-30s %s" % ("comprobar_en_linea", "sí" if datos["comprobar_en_linea"] else "no"))
    print("  Carpetas donde se buscan proyectos:")
    for carpeta in datos["carpetas"]:
        print("    %s%s" % (carpeta["ruta"], "" if carpeta["existe"] else "   (no existe)"))
    print("Para cambiar uno: vigilante-ram disco ajuste <clave> <valor>. Vale desde el próximo análisis.")


# ----------------------------------------------------------------- en palabras

TITULOS = (
    ("sola", "Aligera puede limpiarlo sola"),
    ("contigo", "Recomiendo borrarlo, pero decides tú"),
    ("cuidado", "Ocupa, pero no lo borres todavía"),
    ("activo", "En uso"),
)


def imprimir(informe, todo=False):
    disco = informe.get("disco") or {}
    print("Disco: %s libres de %s.   Análisis del %s (tardó %d s)." % (
        tam(disco.get("libre_mb", 0)), tam(disco.get("total_mb", 0)),
        time.strftime("%Y-%m-%d %H:%M", time.localtime(informe.get("cuando", 0))), informe.get("segundos", 0)))
    print("\nQué ocupa:")
    for area in informe.get("areas", []):
        print("  %9s  %s — %s" % (tam(area["tam_mb"]), area["nombre"], " ".join(x for x in (area["que_es"], area.get("detalle")) if x)))
    for clase, titulo in TITULOS:
        lista = [h for h in informe.get("hallazgos", []) if h["clase"] == clase]
        if not lista or (clase == "activo" and not todo):
            continue
        print("\n%s (%s):" % (titulo, tam(sum(h["tam_mb"] for h in lista))))
        for h in lista:
            print("  %9s  %s  [%s]" % (tam(h["tam_mb"]), h["titulo"], h["detalle"]) if h["detalle"]
                  else "  %9s  %s" % (tam(h["tam_mb"]), h["titulo"]))
            print("             %s" % h["que_es"])
            if h["consejo"]:
                print("             → %s" % h["consejo"])
            if todo:
                print("             id: %s" % h["id"])
    if not todo:
        print("\nCon --todo salen también lo que está en uso y el id de cada cosa (para `disco aplicar <id>`).")


def uso():
    print("Uso: vigilante.py disco analizar [--json] | informe [--json] [--todo] | "
          "aplicar (<id>… | seguro) [--analisis <cuando>] [--json] | ajustes [--json] | "
          "ajuste <clave> <valor> [--json] | carpeta agregar|quitar <carpeta> [--json]")
    return 2


def principal(args, cfg=None, anotar=None, d=None):
    """`vigilante.py disco analizar|informe|aplicar|ajustes|ajuste|carpeta …`."""
    orden = args[0] if args else ""
    resto = list(args[1:])
    permitidas = {"analizar": ("--json",), "informe": ("--json", "--todo"),
                  "aplicar": ("--json", "--analisis"), "ajustes": ("--json",),
                  "ajuste": ("--json",), "carpeta": ("--json",)}
    if orden not in permitidas or any(x.startswith("--") and x not in permitidas[orden] for x in resto):
        return uso()
    cuando = None
    if "--analisis" in resto:
        i = resto.index("--analisis")
        if resto.count("--analisis") != 1 or i + 1 == len(resto) or resto[i + 1].startswith("--"):
            return uso()
        cuando = resto[i + 1]
        del resto[i:i + 2]
    en_json, todo = "--json" in resto, "--todo" in resto
    resto = [x for x in resto if x not in ("--json", "--todo")]
    if orden in ("analizar", "informe", "ajustes") and resto:
        return uso()
    if orden == "aplicar" and resto != ["seguro"] and any(
            not re.match(r"^[a-z]+:.+", x, re.DOTALL) for x in resto):
        return uso()
    d = d or Disco()
    try:
        if cfg is None and orden in ("analizar", "aplicar"):
            cfg = leer_ajustes_propios(d.carpeta / "config.json")
        if orden in ("ajustes", "ajuste", "carpeta"):
            bien, texto = True, ""
            if orden != "ajustes":
                bien, texto = (cambiar_ajuste if orden == "ajuste" else cambiar_carpeta)(d, resto)
                if bien and texto and anotar:
                    anotar("Ajuste cambiado por el usuario: %s" % texto)
            datos = ajustes_para_la_app(d)
            if en_json:
                print(json.dumps(dict(datos, error=None if bien else texto), ensure_ascii=False))
            elif not bien:
                print(texto)
            else:
                imprimir_ajustes(datos)
            return 0 if bien else 1
    except ValueError as error:
        return avisar_config_danada("disco", args, error)
    if orden == "analizar":
        previo = cargar_json(d.ruta_progreso, {})
        if previo.get("pid") and previo.get("pid") != os.getpid() and d.ahora() - previo.get("cuando", 0) < 1800:
            try:
                os.kill(int(previo["pid"]), 0)
                print(json.dumps({"error": "Ya hay un análisis en marcha."}) if en_json else "Ya hay un análisis en marcha.")
                return 1
            except (OSError, ValueError):
                pass
        try:
            os.nice(10)       # que no moleste a lo que esté corriendo
        except OSError:
            pass
        try:
            informe = analizar(d, cfg)
            guardar_json(d.ruta_informe, informe)
        finally:
            d.fin_del_progreso()
        if anotar:
            anotar("[disco] Análisis del disco: puedo limpiar sola %s y te recomiendo revisar %s."
                   % (tam(informe["sola_mb"]), tam(informe["contigo_mb"])))
        if en_json:
            print(json.dumps(informe, ensure_ascii=False))
        else:
            imprimir(informe, todo)
        return 0
    informe = cargar_json(d.ruta_informe, None)
    if orden == "informe":
        if en_json:
            print(json.dumps(informe or {}, ensure_ascii=False))
        elif informe:
            imprimir(informe, todo)
        else:
            print("Todavía no hay ningún análisis. Corre: vigilante-ram disco analizar")
        return 0
    error = None
    if cuando is not None:
        try:
            coincide = abs(float(cuando) - informe["cuando"]) <= 0.001
        except (TypeError, KeyError, ValueError, OverflowError):
            coincide = False
        if not coincide:
            error = "El análisis cambió desde que lo viste. Vuelve a mirarlo antes de borrar."
    if not error and (not informe or not resto):
        error = "Primero hay que analizar el disco." if not informe else "Falta decir qué: un id del análisis, o «seguro»."
    if error:
        print(json.dumps({"lineas": [{"tipo": "error", "texto": error}], "liberado_mb": 0, "papelera_mb": 0}, ensure_ascii=False)
              if en_json else error)
        return 1
    resultado = aplicar(d, cfg, informe, resto, anotar)
    guardar_json(d.ruta_informe, informe)
    if en_json:
        print(json.dumps(resultado, ensure_ascii=False))
    else:
        for linea in resultado["lineas"]:
            print(linea["texto"])
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:] or ["informe"]))
