#!/usr/bin/env python3
"""Pruebas del vigilante de RAM con dobles del sistema y de la API.
Para comprobar libproc se leen el proceso de pruebas y sus propios hijos en macOS.
(Las de «DiscoDeVerdad» y las del análisis del disco borran archivos de verdad, pero solo en una carpeta temporal.)

Correr con:  ~/.claude/vigilante-ram/venv/bin/python ~/.claude/vigilante-ram/pruebas.py
"""

import copy
import ctypes
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import reglas
import vigilante as v
import disco as dk

AHORA = 1_800_000_000.0
JBR = "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin/java"
QEMU_ANDROID = "/Users/x/Library/Android/sdk/emulator/qemu/darwin-aarch64/qemu-system-aarch64-headless"
GRADLE = JBR + " -Xmx2g -cp /Users/x/.gradle/lib/gradle-daemon-main-8.9.jar org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.9"
CLIENTE_GRADLE_9 = (JBR + " -Xmx64m -Xms64m -Dorg.gradle.appname=gradlew -jar "
                   "/Users/x/Documents/Finanzas-android/android/gradle/wrapper/gradle-wrapper.jar :app:connectedDebugAndroidTest")
LIB_GRADLE_9 = "/Users/x/.gradle/wrapper/dists/gradle-9.9.2-bin/97064c5p4ehinw82kldqczj5t/gradle-9.9.2/lib"
DAEMON_GRADLE_9 = (JBR + " --add-opens=java.base/java.lang=ALL-UNNAMED -Xmx2g -Dfile.encoding=UTF-8 "
                   "-Duser.country=EC -Duser.language=en -Duser.variant -cp " + LIB_GRADLE_9 + "/gradle-daemon-main-9.9.2.jar"
                   " -javaagent:" + LIB_GRADLE_9 + "/agents/gradle-instrumentation-agent-9.9.2.jar"
                   " org.gradle.launcher.daemon.bootstrap.GradleDaemon 9.9.2")
KOTLIN = JBR + " -Dkotlin.daemon.jvm.options=x org.jetbrains.kotlin.daemon.KotlinCompileDaemon"
UDID = "0A4A8DC7-017A-40C7-AD9A-C5C449EA4B63"
OTRO_UDID = "5B1E2C3D-4F50-4A6B-8C7D-9E0F1A2B3C4D"
LAUNCHD_SIM = "launchd_sim /Users/x/Library/Developer/CoreSimulator/Devices/%s/data/var/run/launchd_bootstrap.plist" % UDID


def aislar_ajustes():
    # La limpieza relee la pausa antes de cada borrado, incluso en los simuladores de prueba.
    temporal = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(temporal.cleanup)
    ajustes = patch.multiple(v, RUTA_PAUSA=Path(temporal.name) / "pausa.json",
                              RUTA_CONFIG=Path(temporal.name) / "config.json",
                              RUTA_DIARIO=Path(temporal.name) / "aprendizaje.jsonl")
    ajustes.start()
    unittest.addModuleCleanup(ajustes.stop)


def proc(pid, comando, mem=0.0, cpu=0.0, minutos=120.0, ppid=0, ejecutable=None):
    if ejecutable is None:
        ejecutable = JBR if comando == JBR or comando.startswith(JBR + " ") else comando.split()[0]
    return {"pid": pid, "ppid": ppid, "minutos": minutos, "comando": comando,
            "ejecutable": ejecutable, "mem_mb": mem, "cpu": cpu}


def parte(pid, ppid, nombre="codex", **opciones):
    ruta = os.path.join("/Applications/ChatGPT.app/Contents/Resources", nombre)
    return proc(pid, ruta, ppid=ppid, **opciones)


def broker(pid=40, ppid=1, **opciones):
    p = parte(pid, ppid, "node", **opciones)
    p["socket"] = "/tmp/cxc-%d/broker.sock" % pid
    p["comando"] += " /complemento/scripts/app-server-broker.mjs serve --endpoint unix:" + p["socket"]
    return p


def datos_de_argv(ruta, argv, entorno=()):
    # KERN_PROCARGS2 añade argc al principio. La ruta y su relleno ocupan múltiplos de 8 bytes.
    cabecera = os.fsencode(ruta) + b"\0"
    cabecera += b"\0" * (-len(cabecera) % 8)
    cadenas = b"".join(os.fsencode(palabra) + b"\0" for palabra in (*argv, *entorno))
    return len(argv).to_bytes(4, sys.byteorder) + cabecera + cadenas


def tabla(*procesos):
    return {p["pid"]: p for p in procesos}


def app(nombre, bundle, pid, ruta=None, tipo="Foreground", al_frente=False):
    return {"nombre": nombre, "bundle": bundle, "pid": pid, "tipo": tipo, "al_frente": al_frente,
            "ruta": ruta or "/Applications/%s.app" % nombre}


def cfg(**cambios):
    return v.mezclar(copy.deepcopy(v.CONFIG_BASE), cambios)


MEM_BIEN = {"nivel_presion": 1, "libre_pct": 60, "swap_mb": 0.0}
MEM_MAL = {"nivel_presion": 2, "libre_pct": 12, "swap_mb": 3000.0}


# Ninguna prueba puede salir a internet (gastaría la clave real de quien la corre). El código
# trata los fallos de red, así que el intento se anota y hace fallar toda la colección.
SALIDAS_A_INTERNET = []
buscar_direccion = socket.getaddrinfo


def solo_en_esta_mac(host, *args, **opciones):
    if host in (None, "", "localhost", "127.0.0.1", "::1"):
        return buscar_direccion(host, *args, **opciones)
    SALIDAS_A_INTERNET.append(host)
    raise OSError("las pruebas no salen a internet")


def fingir_el_sdk():
    """Aligera se instala sin el SDK de Claude: las pruebas también deben poder correr sin él."""
    try:
        import anthropic  # noqa: F401
    except ImportError:
        error = type("AnthropicError", (Exception,), {})
        nombres = ("AuthenticationError", "PermissionDeniedError", "RateLimitError", "APIStatusError", "APIConnectionError")
        falso = patch.dict(sys.modules, {"anthropic": SimpleNamespace(
            AnthropicError=error, **{nombre: type(nombre, (error,), {}) for nombre in nombres})})
        falso.start()
        unittest.addModuleCleanup(falso.stop)


def setUpModule():
    socket.getaddrinfo = solo_en_esta_mac
    aislar_ajustes()
    fingir_el_sdk()


def tearDownModule():
    socket.getaddrinfo = buscar_direccion
    if SALIDAS_A_INTERNET:
        raise AssertionError("Alguna prueba intentó salir a internet: %s" % sorted(set(map(str, SALIDAS_A_INTERNET))))


class SistemaFalso:
    def __init__(self, memorias, procesos=None, apps=None, sims=None, apagados=None):
        self.memorias = list(memorias)
        self._procesos, self._apps, self._sims = procesos or {}, apps or [], sims or []
        self._apagados = apagados or []   # simuladores apagados, con su basura ya medida
        self.llamadas, self.notas, self.avisos = [], [], []
        self.cierre_funciona = True
        self.mediciones_de_disco = 0      # cuántas veces se midió el disco de los simuladores
        self.limpieza_libera = None       # MB que «libera» limpiar_simulador; None: toda la basura
        self.actividad = {"pruebas_ios": False, "gradle": False}
        self.sondeos = {}
        self.huellas = {}
        self.clientes_codex = {}
        self.ausente_min = 3
        self.sin_puerto = set()  # pids cuyo puerto tiene otro emulador
        self.rutas = {}  # rutas del núcleo cuando el ps ligero solo trae el título
        self.diario, self.en_vela, self.categorias = [], set(), {}
        self.visibles, self.usadas, self.encendida = set(), {}, 5000.0

    def actividad_de_desarrollo(self):
        return self.actividad

    def ahora(self):
        return AHORA

    def dormir(self, s):
        self.llamadas.append(("dormir", s))

    def memoria(self):
        return self.memorias.pop(0) if len(self.memorias) > 1 else self.memorias[0]

    def procesos(self, con_cpu=True):
        self.llamadas.append(("procesos",))
        return self._procesos

    def ruta_de_proceso(self, pid):
        return self.rutas.get(pid, self._procesos.get(pid, {}).get("ejecutable", ""))

    def inicio_de_parte(self, pid):
        if pid in self._procesos:
            return self._procesos[pid].get("inicio", "1700000000-123456")

    def sigue_vivo(self, pid):
        return pid in self._procesos

    def identidad_ayudante_codex(self, pid):
        p = self._procesos.get(pid, {})
        if "socket" in p:
            return self.inicio_de_parte(pid), self.ruta_de_proceso(pid), p["socket"]

    def sockets_codex(self, pids):
        self.llamadas.append(("sockets_codex", list(pids)))
        return {pid: [self._procesos[pid]["socket"]] * (1 + self.clientes_codex.get(pid, 0))
                for pid in pids if self.clientes_codex.get(pid, 0) is not None}

    def huellas_codex(self):
        self.llamadas.append(("huellas_codex",))
        return {pid: self.huellas.get(pid, p["mem_mb"]) for pid, p in self._procesos.items()}

    def cerrar_codex(self, pid):
        self.llamadas.append(("cerrar_codex", pid))
        if self.cierre_funciona:
            for parte in [pid] + v.descendientes(self._procesos, pid):
                del self._procesos[parte]
        return True

    def borrar_anotaciones_codex(self, cerrados):
        self.llamadas.append(("borrar_anotaciones_codex", [a["pid"] for a in cerrados]))

    def identidad_emulador(self, pid):
        ruta = self.ruta_de_proceso(pid)
        if (pid in self._procesos and os.path.basename(ruta).startswith("qemu-system-")
                and os.path.isabs(ruta) and v.es_emulador_android(ruta, "")):
            return self._procesos[pid].get("inicio", "1700000000-123456"), ruta

    def segundos_cpu_emulador(self, pid):
        return self._procesos.get(pid, {}).get("segundos_cpu", 0)

    def puerto_emulador(self, pid, comando):
        return v.puerto_de_opciones(comando) or self._procesos[pid].get("puerto")

    def sondear_emulador(self, puerto):
        self.llamadas.append(("sondear_emulador", puerto))
        if puerto is None:
            return None, None
        return self.sondeos.get(puerto, (True, 1000, 1000))[:2]

    def huella_mb(self, pid):
        return self.huellas.get(pid)

    def trafico_emulador(self, pid, puerto):
        """El tercer valor de `sondeos`: bytes de la conexión de siempre, o {conexión: bytes}."""
        bytes_ = self.sondeos.get(puerto, (True, 1000, 1000))[2]
        if puerto is None:
            return None
        if pid in self.sin_puerto:
            return False, {}
        return True, bytes_ if isinstance(bytes_, dict) else {} if bytes_ is None else {"50000": bytes_}

    def procesos_ligeros(self):
        return self._procesos

    def apps(self):
        return self._apps

    def simuladores(self):
        return self._sims

    def inactividad_min(self):
        return self.ausente_min

    def despiertos(self):
        return self.en_vela

    def categoria_de_app(self, ruta):
        return self.categorias.get(ruta)

    def a_la_vista(self):
        return self.visibles

    def frentes(self):
        return self.usadas

    def despierto(self):
        return self.encendida

    def total_gb(self):
        return 16.0

    def en_diario(self, registro):
        self.diario.append(json.loads(json.dumps(registro)))   # también comprueba que se pueda guardar

    def terminar_pid(self, pid):
        self.llamadas.append(("terminar_pid", pid))
        return True

    def cerrar_app(self, pid):
        self.llamadas.append(("cerrar_app", pid))
        return self.cierre_funciona

    def cerrar_emulador(self, emulador):
        self.llamadas.append(("cerrar_emulador", emulador["pid"]))
        return self.cierre_funciona

    def apagar_simulador(self, udid):
        self.llamadas.append(("apagar_simulador", udid))
        return True

    def simuladores_apagados(self, min_minutos=0):
        self.mediciones_de_disco += 1
        return [s for s in self._apagados if s["minutos_apagado"] >= min_minutos]

    def limpiar_simulador(self, udid):
        self.llamadas.append(("limpiar_simulador", udid))
        if self.limpieza_libera is not None:
            return self.limpieza_libera
        return next(s["basura_mb"] for s in self._apagados if s["udid"] == udid)

    def notificar(self, titulo, texto):
        self.avisos.append((titulo, texto))

    def anotar(self, texto):
        self.notas.append(texto)

    def hizo(self, nombre):
        return [c for c in self.llamadas if c[0] == nombre]


class IdentidadDelProceso(unittest.TestCase):
    def emulador(self, sis, pid):
        # Solo fingimos la ruta de Android. El inicio lo da el mismo lector que usa el tick.
        p = proc(pid, QEMU_ANDROID + " -avd Prueba -port 5554")
        with patch.object(sis, "ruta_de_proceso", return_value=QEMU_ANDROID):
            emu, = v.emuladores_android(sis, tabla(p))
        return emu

    def test_info_bsd_valida_tamano_pid_y_microsegundos(self):
        sis = v.Sistema()
        # Valores en las posiciones de sys/proc_info.h, independientes de la estructura del lector.
        for tamano_devuelto, pid_leido, estado in ((136, 42, 2), (120, 42, 2), (136, 43, 2), (136, 42, 5)):
            def leer(pid, selector, incluir_zombis, salida, tamano):
                self.assertEqual((pid, selector, incluir_zombis, tamano), (42, 3, 1, 136))
                datos = bytearray(tamano)
                datos[4:8] = estado.to_bytes(4, sys.byteorder)
                datos[12:16] = pid_leido.to_bytes(4, sys.byteorder)
                datos[120:128] = (1700000000).to_bytes(8, sys.byteorder)
                datos[128:136] = (3201).to_bytes(8, sys.byteorder)
                ctypes.memmove(salida, bytes(datos), tamano)
                return tamano_devuelto
            with self.subTest(tamano=tamano_devuelto, pid=pid_leido, estado=estado), \
                    patch.object(v, "lector_de_info_bsd", return_value=leer), \
                    patch.object(sis, "ruta_de_proceso", return_value=QEMU_ANDROID):
                esperado = ("1700000000-3201", QEMU_ANDROID) if (tamano_devuelto, pid_leido, estado) == (136, 42, 2) else None
                self.assertEqual(sis.identidad_emulador(42), esperado)

    @unittest.skipUnless(sys.platform == "darwin", "requiere libproc de macOS")
    def test_identidad_del_propio_proceso_y_de_un_hijo(self):
        sis = v.Sistema()
        antes = time.time_ns() // 1000
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(1)"],
                              stdin=subprocess.PIPE) as hijo:
            despues = time.time_ns() // 1000
            with patch.object(sis, "correr", side_effect=AssertionError("la identidad no debe depender de ps")):
                for pid in (os.getpid(), hijo.pid):
                    with self.subTest(pid=pid):
                        emu = self.emulador(sis, pid)
                        self.assertRegex(emu["id"], r"^%d-[0-9]+-[0-9]+$" % pid)
                        seg, useg = map(int, emu["inicio"].split("-"))
                        self.assertLess(useg, 1000000)
                        self.assertEqual(emu["id"], "%d-%d-%d" % (pid, seg, useg))
                        marca = seg * 1000000 + useg
                        self.assertGreater(seg, 0)
                        self.assertLessEqual(marca, despues)
                        if pid == hijo.pid:
                            self.assertGreaterEqual(marca, antes)
                        for zona in ("UTC", "America/Guayaquil"):
                            with patch.dict(os.environ, TZ=zona, LANG="C"):
                                self.assertEqual(self.emulador(sis, pid)["id"], emu["id"])

    @unittest.skipUnless(sys.platform == "darwin", "requiere el estado de zombi de macOS")
    def test_hijo_zombi_ya_cuenta_como_cerrado(self):
        sis = v.Sistema()
        with subprocess.Popen([sys.executable, "-c", "pass"]) as hijo:
            # Python en macOS no expone waitid. WNOWAIT espera la salida sin recoger al hijo.
            info = ctypes.create_string_buffer(512)
            self.assertEqual(ctypes.CDLL(None).waitid(os.P_PID, hijo.pid, info, os.WEXITED | os.WNOWAIT), 0)
            os.kill(hijo.pid, 0)  # todavía existe el pid
            emu = {"pid": hijo.pid, "inicio": "1-2", "ejecutable": QEMU_ANDROID}
            with patch.object(sis, "ruta_de_proceso", return_value=""), patch.object(v.os, "kill") as senal:
                self.assertIs(sis.cerrar_emulador(emu), True)
                self.assertTrue(all(llamada.args == (hijo.pid, 0) for llamada in senal.call_args_list))
            self.assertFalse(sis.sigue_vivo(hijo.pid))


class CierreDelEmulador(unittest.TestCase):
    def setUp(self):
        self.sis = SistemaFalso([])
        self.emu = dict(pid=81, inicio="1700000000-123456", ejecutable=QEMU_ANDROID, puerto=5554)
        self.identidad = (self.emu["inicio"], QEMU_ANDROID)
        self.puertos = {5554, 5561}  # -ports 5554,5561
        self.vivo = True
        self.segundo = 0
        self.pasos = []
        self.al_dormir = lambda: None
        self.coste_consola = 0
        self.sis.identidad_emulador = self.leer_identidad
        self.sis.ruta_de_proceso = lambda pid: ""
        self.sis.sigue_vivo = self.sigue_vivo
        self.sis.correr = self.consola
        self.sis.dormir = self.dormir
        for objeto, nombre, doble in ((v.time, "monotonic", lambda: self.segundo),
                                      (v.os, "kill", self.senal)):
            parche = patch.object(objeto, nombre, doble)
            parche.start()
            self.addCleanup(parche.stop)

    def leer_identidad(self, pid):
        self.assertEqual(pid, 81)
        return self.identidad

    def sigue_vivo(self, pid):
        self.assertEqual(pid, 81)
        return self.vivo

    def dormir(self, segundos):
        self.segundo += segundos
        self.al_dormir()

    def consola(self, argumentos, timeout):
        if argumentos[0] == "/usr/sbin/lsof":
            self.assertEqual(argumentos, ["/usr/sbin/lsof", "-nP", "-a", "-p", "81", "-iTCP:5554",
                                          "-sTCP:LISTEN", "-Fp"])
            return "p81\n" if 5554 in self.puertos else ""
        self.assertEqual(argumentos, ["/Users/x/Library/Android/sdk/platform-tools/adb", "-s",
                                      "emulator-5554", "emu", "kill"])
        self.assertEqual(timeout, 30)
        self.pasos.append(("consola", self.segundo))
        self.segundo += self.coste_consola
        return ""

    def senal(self, pid, senal):
        self.assertEqual(pid, 81)
        self.pasos.append((senal, self.segundo))

    def cerrar(self):
        return v.Sistema.cerrar_emulador(self.sis, self.emu)

    def salir_a_los(self, segundos):
        def salir():
            if self.segundo >= segundos:
                self.vivo = False
                self.identidad = None
        self.al_dormir = salir

    def test_da_tiempo_a_guardar_la_instantanea(self):
        self.salir_a_los(29)
        self.assertTrue(self.cerrar())
        self.assertEqual(self.pasos, [("consola", 0)])

    def test_termina_con_sigterm_tras_30_segundos_en_total(self):
        self.coste_consola = 12
        self.salir_a_los(39)
        self.assertTrue(self.cerrar())
        self.assertEqual(self.pasos, [("consola", 0), (v.signal.SIGTERM, 30)])

    def test_termina_con_sigkill_si_sobrevive_a_sigterm(self):
        self.salir_a_los(45)
        self.assertTrue(self.cerrar())
        self.assertEqual(self.pasos, [("consola", 0), (v.signal.SIGTERM, 30), (v.signal.SIGKILL, 40)])

    def test_avisa_del_fallo_si_sobrevive_a_todo(self):
        self.assertIs(self.cerrar(), False)
        self.assertEqual(self.segundo, 45)
        self.assertEqual(self.pasos, [("consola", 0), (v.signal.SIGTERM, 30), (v.signal.SIGKILL, 40)])

    def test_comprueba_inicio_antes_de_emu_kill(self):
        self.identidad = ("1700000000-123457", QEMU_ANDROID)
        self.assertTrue(self.cerrar())  # el original ya se fue
        self.assertEqual(self.pasos, [])

    def test_comprueba_inicio_antes_de_sigterm(self):
        def reemplazar():
            self.identidad = ("1700000000-123457", QEMU_ANDROID)
        self.al_dormir = reemplazar
        self.assertTrue(self.cerrar())
        self.assertEqual(self.pasos, [("consola", 0)])

    def test_comprueba_ejecutable_antes_de_sigkill(self):
        def cambiar():
            if self.segundo == 40:
                self.identidad = (self.emu["inicio"], "/opt/homebrew/bin/qemu-system-aarch64")
        self.al_dormir = cambiar
        self.assertTrue(self.cerrar())
        self.assertEqual(self.pasos, [("consola", 0), (v.signal.SIGTERM, 30)])

    def test_no_toca_un_qemu_ajeno_a_android(self):
        self.emu["ejecutable"] = "/opt/homebrew/bin/qemu-system-aarch64"
        self.identidad = (self.emu["inicio"], self.emu["ejecutable"])
        self.assertIsNone(self.cerrar())
        self.assertEqual(self.pasos, [])

    def test_reconoce_que_el_pid_ya_es_de_otro_programa(self):
        self.identidad = None
        self.sis.ruta_de_proceso = lambda pid: "/opt/homebrew/bin/qemu-system-aarch64"
        self.assertTrue(self.cerrar())
        self.assertEqual(self.pasos, [])

    def test_permiso_denegado_no_confirma_la_salida(self):
        with patch.object(v, "info_bsd_del_pid", return_value=None), \
                patch.object(v.os, "kill", side_effect=PermissionError()) as comprobar:
            self.assertTrue(v.Sistema.sigue_vivo(self.sis, 81))
            comprobar.assert_called_once_with(81, 0)

    def test_no_manda_emu_kill_a_un_puerto_ajeno(self):
        self.puertos = {5556, 5557}
        self.salir_a_los(1)
        self.assertTrue(self.cerrar())
        self.assertEqual(self.pasos, [(v.signal.SIGTERM, 0)])

    def test_si_no_puede_verificar_el_pid_vivo_no_envia_senales(self):
        self.identidad = None
        self.assertIsNone(self.cerrar())
        self.assertEqual(self.pasos, [])

    def test_distingue_identidad_ilegible_tras_la_ultima_senal(self):
        def ilegible():
            if self.segundo == 45:
                self.identidad = None
        self.al_dormir = ilegible
        self.assertIsNone(self.cerrar())
        self.assertEqual(self.pasos, [("consola", 0), (v.signal.SIGTERM, 30), (v.signal.SIGKILL, 40)])


def uso(presentes, activo=None, desde=AHORA - 10 * 3600):
    """Lo que el vigilante observó: minutos en la Mac sin abrir cada app y quién trabajó."""
    return {"cuando": AHORA, "desde": desde, "presente": 1000.0, "activo": activo or {},
            "frente": {bundle: 1000.0 - minutos for bundle, minutos in presentes.items()}}


class ClienteFalso:
    """Imita anthropic.Anthropic(): guarda lo que le piden y devuelve lo que se le diga."""

    def __init__(self, respuesta=None, error=None, stop_reason="end_turn", texto=None):
        self.pedidos, self.error = [], error
        cuerpo = texto if texto is not None else json.dumps(respuesta or {"decisiones": [], "resumen": "nada"})
        self.respuesta = SimpleNamespace(
            stop_reason=stop_reason, model="claude-opus-5-5",
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=cuerpo)],
            usage=SimpleNamespace(input_tokens=900, output_tokens=200))
        crear = lambda via: (lambda **kw: self._crear(via, kw))
        self.messages = SimpleNamespace(create=crear("estable"))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=crear("beta")))

    def _crear(self, via, kw):
        self.pedidos.append((via, kw))
        if self.error:
            raise self.error
        return self.respuesta


def decision(id_, accion, motivo="porque sí"):
    return {"id": id_, "accion": accion, "motivo": motivo}


# ------------------------------------------------------------------ lectores

class Lectores(unittest.TestCase):
    def test_memoria_de_top(self):
        self.assertEqual(v.mem_a_mb("926M"), 926)
        self.assertEqual(v.mem_a_mb("1013M+"), 1013)
        self.assertAlmostEqual(v.mem_a_mb("1.9G"), 1945.6)
        self.assertAlmostEqual(v.mem_a_mb("5648K-"), 5648 / 1024)
        self.assertEqual(v.mem_a_mb("0B"), 0)
        self.assertEqual(v.mem_a_mb("N/A"), 0)

    def test_tiempo_de_ps(self):
        self.assertAlmostEqual(v.etime_a_minutos("27:07"), 27 + 7 / 60)
        self.assertAlmostEqual(v.etime_a_minutos("01:16:14"), 76 + 14 / 60)
        self.assertAlmostEqual(v.etime_a_minutos("2-03:04:05"), 2 * 1440 + 184 + 5 / 60)

    def test_ps_con_espacios_en_la_ruta(self):
        ps = v.interpretar_ps("  501     1    12:30 %s\n   77   501 1-00:00:00 /bin/zsh -l\nbasura\n" % GRADLE)
        self.assertEqual(ps[501]["comando"], GRADLE)
        self.assertEqual(ps[77]["ppid"], 501)
        self.assertEqual(ps[77]["minutos"], 1440)

    def test_ps_ligero_mide_cpu_en_una_pasada_y_tolera_un_tiempo_ilegible(self):
        sis = v.Sistema()
        salida = ("40 1 32:00 0,0 20480 215:05,19 %s\n" % broker()["comando"]
                  + "41 40 30:00 1.2 3072 ? /bin/codex app-server\n")
        with patch.object(sis, "correr", return_value=salida) as correr:
            ps = sis.procesos_ligeros()
        correr.assert_called_once_with(["/bin/ps", "-axo", "pid=,ppid=,etime=,pcpu=,rss=,time=,command="])
        self.assertEqual(ps[40]["segundos_cpu"], 12905.19)
        self.assertIsNone(ps[41]["segundos_cpu"])
        self.assertEqual((ps[41]["comando"], ps[41]["cpu"], ps[41]["mem_mb"]), ("/bin/codex app-server", 1.2, 3))

    def test_top_usa_la_ultima_muestra(self):
        salida = ("Processes: 600\n\nPID    MEM   %CPU\n10     100M  99.0\n20     5M    0.0\n"
                  "Processes: 601\n\nPID    MEM   %CPU\n10     1.5G+ 3.5\n20     6000K 0.0 \n")
        datos = v.interpretar_top(salida)
        self.assertEqual(datos[10], (1536.0, 3.5))
        self.assertAlmostEqual(datos[20][0], 6000 / 1024)

    def test_lsappinfo(self):
        salida = ''' 8) "Finder" ASN:0x0-0x14014:
    bundleID="com.apple.finder"
    bundle path="/System/Library/CoreServices/Finder.app"
    executable path="/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder"
    pid = 797 token=[sess=100022 pid=797 uid:501] type="Foreground" flavor=3 Version="1865"
44) "Safari" ASN:0x0-0xcb0cb: (in front)
    bundleID="com.apple.Safari"
    bundle path="/Applications/Safari.app"
    pid = 4410 token=[sess=1] type="Foreground" flavor=3
45) "sin pid" ASN:0x0-0x1:
    bundleID="x.y"
'''
        apps = v.interpretar_lsappinfo(salida)
        self.assertEqual([a["nombre"] for a in apps], ["Finder", "Safari"])
        self.assertEqual((apps[0]["bundle"], apps[0]["pid"], apps[0]["tipo"], apps[0]["al_frente"]),
                         ("com.apple.finder", 797, "Foreground", False))
        self.assertTrue(apps[1]["al_frente"])
        self.assertEqual(apps[1]["ruta"], "/Applications/Safari.app")

    def test_swap_y_simuladores(self):
        self.assertAlmostEqual(v.interpretar_swap("total = 4096.00M  used = 2893.50M  free = 1202.50M  (encrypted)"), 2893.5)
        self.assertEqual(v.interpretar_swap(""), 0)
        sims = v.interpretar_simuladores(json.dumps({"devices": {"iOS-26": [
            {"udid": UDID, "name": "iPhone 18 Pro", "state": "Booted"},
            {"udid": "otro", "name": "iPad", "state": "Shutdown"}]}}))
        self.assertEqual(sims, [{"udid": UDID, "nombre": "iPhone 18 Pro"}])
        self.assertEqual(v.interpretar_simuladores("no es json"), [])

    def test_nombres_sin_rutas(self):
        node = "/opt/homebrew/bin/node"
        motor = "/Users/x/Library/Application Support/Cosa/bin/motor"
        self.assertEqual(v.nombre_corto(node, "/Users/x/secreto/a.js"), "node a.js")
        self.assertEqual(v.nombre_corto(node, "/Users/x/Documents/Finanzas/server.js"), "node server.js")
        self.assertEqual(v.nombre_corto(motor), "motor")
        self.assertEqual(v.nombre_corto(QEMU_ANDROID), "Emulador de Android")
        self.assertEqual(v.ruta_de_app("/Applications/Google Chrome.app/Contents/Frameworks/X.framework/Helpers/"
                                       "Google Chrome Helper.app/Contents/MacOS/Google Chrome Helper --type=renderer"),
                         "/Applications/Google Chrome.app")
        self.assertIsNone(v.ruta_de_app("node /Applications/X.app/Contents/Resources/servidor.js"))

    def test_presion(self):
        c = cfg()
        self.assertFalse(v.hay_presion(MEM_BIEN, c))
        self.assertTrue(v.hay_presion({"nivel_presion": 2, "libre_pct": 70, "swap_mb": 0}, c))
        self.assertTrue(v.hay_presion({"nivel_presion": 1, "libre_pct": 9, "swap_mb": 0}, c))
        self.assertTrue(v.hay_presion({"nivel_presion": 1, "libre_pct": 20, "swap_mb": 2600}, c))
        self.assertFalse(v.hay_presion({"nivel_presion": 1, "libre_pct": 30, "swap_mb": 2600}, c))  # swap viejo, hay memoria
        self.assertFalse(v.hay_presion({"nivel_presion": 1, "libre_pct": 20, "swap_mb": 500}, c))

    def test_memoria_como_el_monitor_de_actividad(self):
        # Datos reales de esta Mac el 2026-12-07; el Monitor de Actividad mostraba unos 14 GB usados de 16.
        vm_stat = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     5741.
Pages active:                                 176953.
Pages inactive:                               161349.
Pages wired down:                             271716.
Pages purgeable:                                   4.
"Translation faults":                      580386179.
File-backed pages:                            119539.
Anonymous pages:                              233510.
Pages stored in compressor:                   838441.
Pages occupied by compressor:                 363766.
"""
        m = v.interpretar_vm_stat(vm_stat, 17179869184)
        self.assertEqual((m["total_mb"], m["app_mb"], m["fija_mb"], m["comprimida_mb"], m["cache_mb"]),
                         (16384, 3649, 4246, 5684, 1868))
        self.assertEqual(m["usada_mb"], 14426)          # 14,1 GB: total menos caché y menos lo libre
        self.assertEqual(m["libre_pct"], 12)            # y no el 35 % que daba el indicador anterior
        self.assertEqual(v.interpretar_vm_stat("", 0)["libre_pct"], 100)


# -------------------------------------------------------------------- reglas

class IdentidadDeCodex(unittest.TestCase):
    def setUp(self):
        self.sis = v.Sistema()
        self.node = "/opt/bin/node"
        self.guion = "/Complemento de prueba/scripts/app-server-broker.mjs"
        self.socket = "/tmp/cxc-40/broker.sock"
        self.args = [self.guion, "serve", "--endpoint", "unix:" + self.socket, "--cwd", "/mi obra"]
        self.info = v.InfoBSD(pbi_pid=40, pbi_ppid=1, pbi_uid=os.getuid(), pbi_status=2,
                              pbi_start_tvsec=1700000000, pbi_start_tvusec=321)

    def reconocer(self, ruta, args, argv0=None):
        datos = datos_de_argv(ruta, [argv0 or ruta] + args) if args else b""
        with patch.object(self.sis, "ruta_de_proceso", return_value=ruta), \
                patch.object(v, "info_bsd_del_pid", return_value=self.info), \
                patch.object(v, "datos_de_argumentos_del_pid", return_value=datos):
            return v.ayudantes_codex(self.sis, tabla(broker()))

    def test_ruta_real_y_argumentos_con_espacios_y_enlace(self):
        with patch.object(os.path, "realpath", return_value=self.node):
            ayudante, = self.reconocer(self.node, self.args, "/otro/bin/node")
        self.assertEqual((ayudante["pid"], ayudante["id"], ayudante["ejecutable"], ayudante["socket"]),
                         (40, "40-1700000000-321", self.node, self.socket))

    def test_solo_consulta_al_nucleo_si_ps_menciona_el_guion(self):
        with patch.object(self.sis, "identidad_ayudante_codex") as leer, \
                patch.object(self.sis, "ruta_de_proceso") as ruta:
            self.assertFalse(v.ayudantes_codex(self.sis, tabla(proc(50, "node /otro.mjs"))))
            leer.assert_not_called()
            ruta.assert_not_called()

    def test_mencion_del_guion_sin_la_identidad_completa(self):
        for ruta, args in (
                ("/usr/bin/python", self.args), ("node", self.args),
                (self.node, ["/otro.mjs"] + self.args[1:]), (self.node, ["/otro.mjs"] + self.args),
                (self.node, [self.guion[1:]] + self.args[1:]),
                (self.node, ["/otro/app-server-broker.mjs"] + self.args[1:]),
                (self.node, [self.guion, "status"] + self.args[2:]),
                (self.node, self.args[:2]), (self.node, self.args[:3] + ["tcp:localhost:5555"]),
                (self.node, self.args[:3] + ["unix:relativo.sock"]), (self.node, None)):
            with self.subTest(ruta=ruta, args=args):
                self.assertFalse(self.reconocer(ruta, args))

    def test_otro_usuario_zombi_o_identidad_ilegible(self):
        self.info.pbi_uid += 1
        self.assertFalse(self.reconocer(self.node, self.args))
        self.info.pbi_uid -= 1
        self.info.pbi_status = v.SZOMB
        self.assertFalse(self.reconocer(self.node, self.args))
        self.info = None
        self.assertFalse(self.reconocer(self.node, self.args))

    def test_tras_actualizar_chatgpt_se_cuenta_aparte_y_se_cierra(self):
        procesos = tabla(proc(10, "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT", 600),
                         broker(mem=100), parte(41, 40, mem=2700))
        sis = SistemaFalso([MEM_BIEN], procesos, [app("ChatGPT", "com.openai.chat", 10)])
        sis.rutas = {40: "", 41: ""}
        sis.identidad_ayudante_codex = self.sis.identidad_ayudante_codex
        datos = {pid: datos_de_argv(p["ejecutable"], p["comando"].split()) for pid, p in procesos.items()}
        self.info.pbi_name = b"node"
        parte_viva = v.InfoBSD(pbi_pid=41, pbi_uid=os.getuid(), pbi_status=2, pbi_name=b"codex")
        with patch.object(v, "lector_de_rutas", return_value=None), \
                patch.object(v, "datos_de_argumentos_del_pid", side_effect=datos.get), \
                patch.object(v, "info_bsd_del_pid", side_effect={40: self.info, 41: parte_viva}.get):
            ayudantes = v.ayudantes_codex(sis, procesos)
            self.assertEqual(v.ruta_del_pid(40), "")
            self.assertEqual(self.sis.ruta_de_proceso(40), "")
            self.assertEqual([a["partes"] for a in ayudantes], [{40, 41}])
            filas = v.lo_que_ocupa(procesos, sis.apps(), {}, cfg(), AHORA, ayudantes=ayudantes)
            self.assertEqual([(f["nombre"], f["mb"]) for f in filas],
                             [("Ayudantes de Codex", 2800), ("ChatGPT", 600)])
            estado = {}
            v.ciclo(sis, cfg(), estado)
            ficha, = estado["ayudantes_codex"].values()
            ficha["sin_uso"] = 1800
            accion, = v.ciclo(sis, cfg(), estado)["acciones"]
            self.assertTrue(accion["hecho"])
            self.assertEqual(sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])

    def test_sin_ruta_exige_nombre_usuario_y_proceso_vivo(self):
        self.info.pbi_name = b"node"
        self.info.pbi_comm = b"node"
        datos = datos_de_argv(self.node, [self.node] + self.args)
        for campo, valor in (("pbi_name", b"otro"), ("pbi_uid", os.getuid() + 1), ("pbi_status", v.SZOMB)):
            info = copy.copy(self.info)
            setattr(info, campo, valor)
            with self.subTest(campo=campo), patch.object(self.sis, "ruta_de_proceso", return_value=""), \
                    patch.object(v, "datos_de_argumentos_del_pid", return_value=datos), \
                    patch.object(v, "info_bsd_del_pid", return_value=info):
                self.assertEqual(v.ruta_para_codex(self.sis, 40), "")
                self.assertIsNone(self.sis.identidad_ayudante_codex(40))

    def test_sin_ruta_no_se_fia_de_argv_ni_de_rutas_relativas_o_incompletas(self):
        self.info.pbi_name = b"node"
        sin_terminar = (1).to_bytes(4, sys.byteorder) + b"/opt/bin/nodeX"
        for datos in (datos_de_argv("bin/node", [self.node]), datos_de_argv("/bin/otro", [self.node]),
                      datos_de_argv(self.node, []), sin_terminar, b""):
            with self.subTest(datos=datos), patch.object(self.sis, "ruta_de_proceso", return_value=""), \
                    patch.object(v, "info_bsd_del_pid", return_value=self.info):
                self.assertEqual(v.ruta_para_codex(self.sis, 40, datos), "")

    def test_solo_busca_otra_ruta_si_falta_y_con_informacion_del_nucleo(self):
        with patch.object(self.sis, "ruta_de_proceso", return_value=self.node) as ruta, \
                patch.object(v, "datos_de_argumentos_del_pid") as argumentos, \
                patch.object(v, "info_bsd_del_pid", return_value=None) as info:
            self.assertEqual(v.ruta_para_codex(self.sis, 40), self.node)
            argumentos.assert_not_called()
            info.assert_not_called()
            ruta.return_value = ""
            self.assertEqual(v.ruta_para_codex(self.sis, 40, datos_de_argv(self.node, [self.node])), "")
            info.return_value = self.info
            self.assertEqual(v.ruta_para_codex(self.sis, 40, datos_de_argv("/opt/", [self.node])), "")

    def test_solo_son_partes_si_toda_la_cadena_lo_es(self):
        procesos = tabla(broker(), parte(41, 40), parte(42, 41, "codex-code-mode-host"),
                         parte(43, 42, "node_repl"), proc(44, "/bin/zsh", ppid=41), parte(45, 44),
                         parte(46, 41), parte(47, 41, "node"), parte(48, 1), parte(49, 41))
        sis = SistemaFalso([MEM_BIEN], procesos)
        sis.rutas[46] = ""
        sis.rutas[49] = "codex"  # El nombre corto tampoco demuestra de dónde salió.
        host = v.InfoBSD(pbi_uid=os.getuid(), pbi_status=2, pbi_name=b"codex-code-mode-host", pbi_comm=b"codex-code-mode")
        otro = v.InfoBSD(pbi_uid=os.getuid(), pbi_status=2, pbi_name=b"otro", pbi_comm=b"codex")
        datos = {pid: datos_de_argv(p["ejecutable"], [p["ejecutable"]]) for pid, p in procesos.items()}
        for ruta in (procesos[42]["ejecutable"], ""):
            sis.rutas[42] = ruta
            with self.subTest(ruta=ruta), patch.object(v, "info_bsd_del_pid", side_effect={42: host, 46: otro}.get), \
                    patch.object(v, "datos_de_argumentos_del_pid", side_effect=datos.get):
                ayudante, = v.ayudantes_codex(sis, procesos)
                self.assertEqual(ayudante["partes"], {40, 41, 42, 43})
                self.assertEqual(ayudante["trabajo"], {44, 45, 46, 47, 49})

    def test_lsof_conserva_las_repeticiones_por_pid(self):
        otro = "/tmp/cxc-50/broker.sock"
        salida = "p40\nn%s\nn->0xabc\nn%s\np50\nn%s\nn->0xdef\n" % (self.socket, self.socket, otro)
        with patch.object(self.sis, "correr", return_value=salida) as correr:
            self.assertEqual(self.sis.sockets_codex([40, 50]), {40: [self.socket, self.socket], 50: [otro]})
        correr.assert_called_once()
        orden = correr.call_args.args[0]
        self.assertEqual(orden[0], "/usr/sbin/lsof")
        self.assertEqual(orden[orden.index("-p") + 1], "40,50")
        self.assertTrue({"-nP", "-U", "-a", "-Fpn"}.issubset(orden))

    def test_lsof_fallido_no_da_por_buena_una_salida_parcial(self):
        parcial = subprocess.CompletedProcess([], 1, stdout="p40\nn%s\n" % self.socket)
        with patch.object(subprocess, "run", return_value=parcial):
            self.assertEqual(self.sis.sockets_codex([40]), {})


class UsoDeCodex(unittest.TestCase):
    def setUp(self):
        self.sis = SistemaFalso([MEM_BIEN], tabla(broker(), parte(41, 40)))
        self.cfg = cfg(reglas={"disco_simuladores": False}, claude={"activo": False})
        self.estado = {}

    def tick(self, segundos, **opciones):
        with patch.object(self.sis, "ahora", return_value=AHORA + segundos):
            return v.ciclo(self.sis, self.cfg, self.estado, **opciones)

    def ficha(self):
        self.assertEqual(len(self.estado["ayudantes_codex"]), 1)
        ficha, = self.estado["ayudantes_codex"].values()
        return ficha

    def observar_hasta(self, minutos):
        for minuto in range(minutos + 1):
            self.tick(minuto * 60)

    def medir_cpu(self, minuto, nodo, parte):
        self.sis._procesos[40]["segundos_cpu"] = nodo
        self.sis._procesos[41]["segundos_cpu"] = parte
        self.tick(minuto * 60)

    def test_tarea_de_40_segundos_entre_revisiones_cada_cinco_minutos(self):
        # Del segundo 10 al 50 hay un cliente. Al revisar solo quedan los 0,9 s de CPU que gastó.
        for minuto in range(66):
            self.medir_cpu(minuto, 10, 100 + 0.9 * (minuto // 5))
            self.assertFalse(self.sis.hizo("cerrar_codex"))
            self.assertIs(self.ficha()["muestra"]["en_uso"], False)
            self.assertEqual(self.ficha()["sin_uso"], (minuto % 5) * 60)

    def test_en_reposo_con_un_pico_se_cierra_a_los_30_minutos(self):
        for minuto in range(31):
            self.medir_cpu(minuto, 60, 200 + minuto * 0.08 + (0.1 if minuto >= 15 else 0))
            if minuto < 30:
                self.assertEqual(self.ficha()["sin_uso"], minuto * 60)
        self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])

    def test_turno_sin_cliente_y_con_cero_por_ciento_instantaneo(self):
        for memoria in (MEM_BIEN, MEM_MAL):
            with self.subTest(memoria=memoria):
                self.sis.memorias = [memoria]
                self.estado.clear()
                for minuto in range(32):
                    self.medir_cpu(minuto, 0, minuto)
                    self.assertFalse(self.sis.hizo("cerrar_codex"))
                    self.assertEqual(self.ficha()["sin_uso"], 0)

    def test_suma_por_pid_y_solo_reinicia_si_supera_el_margen(self):
        self.medir_cpu(0, 10, 20)
        self.assertEqual(self.ficha()["muestra"]["cpu"], {"40": 10, "41": 20})
        self.estado = json.loads(json.dumps(self.estado))
        self.medir_cpu(1, 10.14, 20.21)  # 0,35 s exactos
        self.assertEqual(self.ficha()["sin_uso"], 60)
        self.medir_cpu(2, 10.31, 20.4)
        self.assertEqual(self.ficha()["sin_uso"], 0)
        self.medir_cpu(5, 10.31, 20.94)  # En 3 min se admiten 0,55 s.
        self.assertEqual(self.ficha()["sin_uso"], 180)
        self.medir_cpu(8, 10.31, 21.5)
        self.assertEqual(self.ficha()["sin_uso"], 0)

    def test_parte_nueva_o_contador_que_baja_cuenta_solo_lo_suyo(self):
        self.medir_cpu(0, 4, 50)
        self.sis._procesos[42] = dict(parte(42, 41, "node_repl"), segundos_cpu=0.12)
        self.medir_cpu(1, 4, 50)
        self.assertEqual(self.ficha()["sin_uso"], 60)
        self.medir_cpu(2, 4.1, 0.26)
        self.assertEqual(self.ficha()["sin_uso"], 0)
        self.medir_cpu(3, 4.1, 0.26)
        self.sis._procesos.pop(42)
        self.sis._procesos[43] = dict(parte(43, 41), segundos_cpu=0.4)
        self.medir_cpu(4, 4.1, 0.26)
        self.assertEqual(self.ficha()["sin_uso"], 0)

    def test_hueco_largo_no_suma_reposo_pero_detecta_trabajo(self):
        self.medir_cpu(0, 0, 0)
        self.medir_cpu(1, 0, 0)
        self.medir_cpu(61, 0, 6)
        self.assertEqual(self.ficha()["sin_uso"], 60)
        self.medir_cpu(121, 0, 13)
        self.assertEqual(self.ficha()["sin_uso"], 0)

    def test_atrasar_el_reloj_no_convierte_el_reposo_en_uso(self):
        self.medir_cpu(5, 0, 1)
        self.medir_cpu(6, 0, 1)
        self.medir_cpu(1, 0, 1)
        self.assertEqual(self.ficha()["sin_uso"], 60)

    def test_ficha_antigua_y_tiempo_ilegible_no_inventan_consumo(self):
        self.observar_hasta(1)
        self.ficha()["muestra"] = {"cuando": AHORA + 60, "en_uso": False}
        self.medir_cpu(2, 5, 100)
        self.assertEqual(self.ficha()["sin_uso"], 120)
        self.medir_cpu(3, 5, None)
        self.medir_cpu(4, 5, 100.01)
        self.assertEqual(self.ficha()["sin_uso"], 240)
        self.medir_cpu(5, 6, None)
        self.assertEqual(self.ficha()["sin_uso"], 0)

    def test_trabajo_entre_la_eleccion_y_la_senal(self):
        self.medir_cpu(0, 5, 10)
        self.ficha()["sin_uso"] = 1740
        def al_medir():
            self.sis._procesos[41]["segundos_cpu"] += 0.3  # Entre dos lecturas del mismo segundo.
            return {}
        with patch.object(self.sis, "huellas_codex", side_effect=al_medir) as medir:
            self.assertFalse(self.tick(60)["acciones"])
        medir.assert_called_once()
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.assertEqual(self.ficha()["sin_uso"], 0)
        self.assertEqual(self.ficha()["muestra"]["cpu"]["41"], 10.3)
        self.tick(120)
        self.assertEqual(self.ficha()["sin_uso"], 60)

    def test_un_solo_lsof_para_todos_ninguno_si_no_hay_y_ps_vacio_conserva_las_fichas(self):
        self.sis._procesos[50] = broker(50)
        self.sis.clientes_codex[50] = 1
        self.tick(0)
        self.assertEqual(len(self.sis.hizo("sockets_codex")), 1)
        fichas = copy.deepcopy(self.estado["ayudantes_codex"])
        self.assertCountEqual([f["muestra"]["en_uso"] for f in fichas.values()], [False, True])
        self.sis._procesos.clear()
        self.tick(60)
        self.assertEqual(self.estado["ayudantes_codex"], fichas)
        self.sis._procesos[1] = proc(1, "/sbin/launchd")
        self.tick(120)
        self.assertFalse(self.estado["ayudantes_codex"])
        self.assertEqual(len(self.sis.hizo("sockets_codex")), 1)

    def test_cada_senal_por_si_sola_reinicia_el_tiempo_y_protege(self):
        for senal in ("cliente", "padre", "trabajo", "cpu"):
            with self.subTest(senal=senal):
                self.sis._procesos = tabla(broker(), parte(41, 40))
                self.sis.clientes_codex.clear()
                self.estado.clear()
                self.observar_hasta(29)
                if senal == "cliente":
                    self.sis.clientes_codex[40] = 1
                elif senal == "padre":
                    self.sis._procesos[40]["ppid"] = 123
                elif senal == "trabajo":
                    self.sis._procesos[42] = proc(42, "/bin/zsh", ppid=41)
                else:
                    self.sis._procesos[40]["cpu"] = 2
                    self.sis._procesos[41]["cpu"] = 3.1
                self.tick(1800)
                self.assertTrue(self.ficha()["muestra"]["en_uso"])
                self.assertEqual(self.ficha()["sin_uso"], 0)
                self.assertFalse(self.sis.hizo("cerrar_codex"))

    def test_cliente_que_se_va_y_sueno_de_la_mac(self):
        self.sis.clientes_codex[40] = 2
        self.tick(0)
        self.sis.clientes_codex[40] = 0
        self.sis._procesos[41]["cpu"] = 5.0
        for segundo, acumulado in ((60, 0), (360, 300), (661, 300), (721, 360)):
            self.tick(segundo)
            self.assertEqual(self.ficha()["sin_uso"], acumulado)
        self.sis._procesos[40]["inicio"] = "1750000000-12"
        self.tick(781)
        self.assertEqual(self.ficha()["sin_uso"], 0)
        self.assertEqual(self.ficha()["muestra"]["cuando"], AHORA + 781)

    def test_no_confunde_otros_sockets_con_el_que_escucha(self):
        otro = "/tmp/otro.sock"
        with patch.object(self.sis, "sockets_codex", return_value={40: [otro]}) as leer:
            self.tick(0)
            self.assertIsNone(self.ficha()["muestra"]["en_uso"])
            leer.return_value[40].append("/tmp/cxc-40/broker.sock")
            self.tick(60)
            self.assertIs(self.ficha()["muestra"]["en_uso"], False)
            self.assertEqual(self.ficha()["sin_uso"], 0)

    def test_sin_socket_que_escucha_no_suma_ni_cierra(self):
        self.observar_hasta(10)
        self.sis.memorias = [MEM_MAL]
        self.sis.llamadas.clear()
        self.sis.clientes_codex[40] = None
        self.tick(660)
        self.assertIsNone(self.ficha()["muestra"]["en_uso"])
        self.assertEqual(self.ficha()["sin_uso"], 600)
        self.assertEqual(len(self.sis.hizo("sockets_codex")), 1)
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.sis.memorias = [MEM_BIEN]
        self.sis.clientes_codex[40] = 0
        self.tick(720)
        self.assertEqual(self.ficha()["sin_uso"], 600)

    def test_limites_con_y_sin_presion(self):
        for memoria, limite in ((MEM_BIEN, 30), (MEM_MAL, 10)):
            with self.subTest(limite=limite):
                self.sis.memorias = [memoria]
                self.sis._procesos = tabla(broker(), parte(41, 40))
                self.sis.llamadas.clear()
                self.estado.clear()
                self.observar_hasta(limite - 1)
                self.assertFalse(self.sis.hizo("cerrar_codex"))
                self.tick(limite * 60)
                self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])

    def test_liberar_usa_diez_minutos_ya_observados(self):
        self.observar_hasta(9)
        self.sis.llamadas.clear()
        self.tick(600, forzar=True)
        self.assertFalse(self.sis.hizo("sockets_codex"))
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.assertEqual(self.ficha()["sin_uso"], 540)
        self.tick(600)
        self.tick(601, forzar=True)
        self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])

    def test_cierre_sin_presion_desactivado(self):
        self.cfg["codex_sin_presion"] = False
        self.observar_hasta(31)
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.sis.memorias = [MEM_MAL]
        self.tick(1920)
        self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])

    def test_con_el_interruptor_apagado_observa_pero_no_cierra(self):
        self.cfg["reglas"]["codex"] = False
        self.observar_hasta(30)
        self.assertEqual(self.ficha()["sin_uso"], 1800)
        self.assertFalse(self.tick(1801, forzar=True)["acciones"])
        self.assertFalse(self.sis.hizo("cerrar_codex"))

    def test_cpu_configurable_y_medicion_incompleta(self):
        self.cfg["codex_max_cpu"] = 2
        self.sis._procesos[41]["cpu"] = 3
        self.tick(0)
        self.assertTrue(self.ficha()["muestra"]["en_uso"])
        self.sis._procesos[41].update(cpu=0, medido=False)
        self.tick(60)
        self.assertIsNone(self.ficha()["muestra"]["en_uso"])

    def test_ajustes_danados_apagan_el_cierre(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "config.json"
            for texto in ("{", '{"reglas":{"codex":"no"}}', '{"codex_sin_presion":0}',
                          '{"codex_min_minutos":false}', '{"codex_minutos_sin_uso":"5"}', '{"codex_max_cpu":-1}',
                          '{"codex_max_cpu":1e999}'):
                with self.subTest(texto=texto):
                    ruta.write_text(texto)
                    ajustes = v.cargar_config(ruta)
                    self.assertTrue(ajustes["_error_config"])
                    self.assertFalse(ajustes["reglas"]["codex"])
                    self.assertFalse(ajustes["codex_sin_presion"])

    def test_la_pausa_observa_pero_no_cierra_ni_al_liberar(self):
        self.estado["pausado_hasta"] = AHORA + 1860
        self.observar_hasta(30)
        self.assertEqual(self.ficha()["sin_uso"], 1800)
        self.tick(1801, forzar=True)
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.tick(1861)
        self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])


class CierreDeCodex(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        raiz = Path(carpeta.name)
        ajustes = patch.multiple(v, RUTA_CONFIG=raiz / "config.json", RUTA_PAUSA=raiz / "pausa.json")
        ajustes.start()
        self.addCleanup(ajustes.stop)
        self.cfg = cfg(reglas={"disco_simuladores": False}, claude={"activo": False})
        self.preparar()

    def preparar(self, *otros):
        self.sis = SistemaFalso([MEM_BIEN], tabla(broker(mem=20), parte(41, 40, mem=180), *otros))
        self.estado = {}
        self.ciclo()
        self.fichas = self.estado["ayudantes_codex"]
        for ficha in self.fichas.values():
            ficha["sin_uso"] = 1800
        self.sis.llamadas.clear()

    def ciclo(self, **opciones):
        return v.ciclo(self.sis, self.cfg, self.estado, **opciones)

    def test_sin_ps_aunque_el_nucleo_confirme_la_identidad(self):
        identidad = self.sis.identidad_ayudante_codex(40)
        self.assertIsNotNone(identidad)
        with patch.object(self.sis, "procesos_ligeros", side_effect=[self.sis._procesos, {}]):
            self.assertFalse(self.ciclo()["acciones"])
        self.assertEqual(self.sis.identidad_ayudante_codex(40), identidad)
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.assertFalse(self.sis.hizo("borrar_anotaciones_codex"))

    def test_inicio_de_parte_viva_zombi_o_desconocida(self):
        sis = v.Sistema()
        info = v.InfoBSD(pbi_status=2, pbi_start_tvsec=1700000000, pbi_start_tvusec=123456)
        with patch.object(v, "info_bsd_del_pid", return_value=info) as leer:
            self.assertEqual(sis.inicio_de_parte(41), "1700000000-123456")
            info.pbi_status = v.SZOMB
            self.assertIsNone(sis.inicio_de_parte(41))
            leer.return_value = None
            self.assertIsNone(sis.inicio_de_parte(41))

    def test_la_pausa_vencida_no_impide_el_cierre(self):
        v.guardar_json(v.RUTA_PAUSA, {"hasta": AHORA - 1})
        self.assertTrue(self.ciclo()["acciones"][0]["hecho"])
        self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])

    def test_vuelve_a_mirar_cada_senal_justo_antes_de_cerrar(self):
        for cambio in ("cliente", "padre", "trabajo", "cpu", "sin socket", "sin ps"):
            with self.subTest(cambio=cambio):
                self.preparar()
                ficha, = self.fichas.values()
                def al_medir():
                    self.sis._procesos = copy.deepcopy(self.sis._procesos)
                    if cambio == "cliente":
                        self.sis.clientes_codex[40] = 1
                    elif cambio == "padre":
                        self.sis._procesos[40]["ppid"] = 9
                    elif cambio == "trabajo":
                        self.sis._procesos[42] = proc(42, "/bin/zsh", ppid=41)
                    elif cambio == "cpu":
                        self.sis._procesos[41]["cpu"] = 6
                    elif cambio == "sin socket":
                        self.sis.clientes_codex[40] = None
                    else:
                        self.sis._procesos = {}
                    return {}
                with patch.object(self.sis, "huellas_codex", side_effect=al_medir):
                    self.assertFalse(self.ciclo()["acciones"])
                self.assertFalse(self.sis.hizo("cerrar_codex"))
                if cambio in ("sin socket", "sin ps"):
                    self.assertEqual(ficha["sin_uso"], 1800)
                else:
                    self.assertEqual(ficha["sin_uso"], 0)
                    self.assertTrue(ficha["muestra"]["en_uso"])

    def test_cambia_la_identidad_antes_o_despues_de_releer_los_sockets(self):
        identidad = self.sis.identidad_ayudante_codex(40)
        inicio, ruta, socket = identidad
        for otra in (None, ("1700000000-123457", ruta, socket), (inicio, "/otro/node", socket),
                     (inicio, ruta, "/otro/broker.sock")):
            for momento in (1, 2):
                lecturas = [identidad] * momento + [otra, otra]
                # El sustituto también puede estar escuchando, en su propio socket.
                segundo = otra[2] if momento == 1 and otra else socket
                with self.subTest(otra=otra, momento=momento), \
                        patch.object(self.sis, "identidad_ayudante_codex", side_effect=lecturas), \
                        patch.object(self.sis, "sockets_codex", side_effect=[{40: [socket]}, {40: [segundo]}]):
                    self.assertFalse(self.ciclo()["acciones"])
                    self.assertFalse(self.sis.hizo("cerrar_codex"))

    def test_sin_inicio_de_una_parte_no_se_arriesga(self):
        inicio = self.sis.inicio_de_parte
        with patch.object(self.sis, "inicio_de_parte", side_effect=lambda p: None if p == 41 else inicio(p)):
            self.assertFalse(self.ciclo()["acciones"])
        self.assertFalse(self.sis.hizo("cerrar_codex"))

    def test_se_apaga_la_regla_o_se_pausa_entre_dos_ayudantes(self):
        for cambio in ("apagar", "pausar"):
            with self.subTest(cambio=cambio):
                v.RUTA_CONFIG.unlink(missing_ok=True)
                v.RUTA_PAUSA.unlink(missing_ok=True)
                self.preparar(broker(50))
                cerrar = self.sis.cerrar_codex
                def primero(pid):
                    enviado = cerrar(pid)
                    if cambio == "apagar":
                        v.guardar_json(v.RUTA_CONFIG, {"reglas": {"codex": False}})
                    else:
                        v.guardar_json(v.RUTA_PAUSA, {"hasta": AHORA + 10})
                    return enviado
                with patch.object(self.sis, "cerrar_codex", side_effect=primero):
                    accion, = self.ciclo()["acciones"]
                self.assertEqual(accion["nombre"], "Ayudante de Codex")
                self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])
                self.assertEqual(self.sis.hizo("borrar_anotaciones_codex"), [("borrar_anotaciones_codex", [40])])

    def test_solo_sigterm_a_los_brokers_y_una_sola_espera(self):
        self.preparar(broker(50), parte(51, 50), broker(60))
        pasos = []
        def enviar(pid, senal):
            pasos.append((pid, senal))
        def esperar(segundos):
            pasos.append(segundos)
        with patch.object(self.sis, "cerrar_codex", v.Sistema().cerrar_codex), \
                patch.object(v.os, "kill", side_effect=enviar), patch.object(v.os, "killpg") as grupo, \
                patch.object(self.sis, "dormir", side_effect=esperar):
            accion, = self.ciclo()["acciones"]
        grupo.assert_not_called()
        self.assertEqual(pasos, [(p, v.signal.SIGTERM) for p in (40, 50, 60)] + [1] * 15)
        self.assertFalse(accion["hecho"])
        self.assertEqual(accion["nombre"], "3 ayudantes de Codex")
        self.assertEqual(self.sis.hizo("borrar_anotaciones_codex"), [("borrar_anotaciones_codex", [40, 50, 60])])

    def test_queda_una_parte_de_uno_de_tres_y_solo_cuentan_los_otros_dos(self):
        self.preparar(broker(50, mem=50), broker(60, mem=10))
        for ficha, minutos in zip(self.fichas.values(), (30, 39, 32)):
            ficha["sin_uso"] = minutos * 60
        def cerrar(pid):
            self.sis._procesos.pop(pid)  # Sobrevive el 41.
            return True
        with patch.object(self.sis, "cerrar_codex", side_effect=cerrar):
            informe = self.ciclo()
        self.assertEqual(len(informe["acciones"]), 2)
        cerrada, fallida = informe["acciones"]
        self.assertEqual((cerrada["hecho"], cerrada["nombre"], cerrada["mem_mb"], cerrada["motivo"]),
                         (True, "2 ayudantes de Codex", 60, "Nadie los usaba hace 32 min."))
        self.assertEqual((fallida["hecho"], fallida["nombre"]), (False, "Ayudante de Codex"))
        self.assertEqual(self.sis.hizo("borrar_anotaciones_codex"), [("borrar_anotaciones_codex", [40, 50, 60])])
        resumen = v.resumen_amigable(informe)
        self.assertEqual(resumen["liberado_mb"], 60)
        v.informar(self.sis, self.cfg, informe, self.estado)
        for texto in (self.sis.notas[1], self.sis.avisos[1][1], resumen["lineas"][1]["texto"]):
            self.assertIn("No pude cerrar un ayudante de Codex", texto)
            self.assertIn("30 min", texto)

    def test_si_sigue_abierto_espera_media_hora_para_otro_intento(self):
        self.sis.cierre_funciona = False
        self.ciclo()
        with patch.object(self.sis, "ahora", return_value=AHORA + 1799) as reloj:
            self.assertFalse(self.ciclo()["acciones"])
            reloj.return_value += 1
            self.assertFalse(self.ciclo()["acciones"][0]["hecho"])
        self.assertEqual(len(self.sis.hizo("cerrar_codex")), 2)

    def test_el_inicio_ilegible_con_pid_vivo_no_confirma_el_cierre(self):
        self.sis.cierre_funciona = False
        inicio = self.sis.inicio_de_parte
        def leer(pid):
            return None if self.sis.hizo("cerrar_codex") else inicio(pid)
        with patch.object(self.sis, "inicio_de_parte", side_effect=leer):
            self.assertFalse(self.ciclo()["acciones"][0]["hecho"])
        self.assertEqual(self.sis.hizo("borrar_anotaciones_codex"), [("borrar_anotaciones_codex", [40])])

    def test_pid_del_broker_y_de_la_parte_reutilizados_mientras_espera(self):
        self.sis.cierre_funciona = False
        def reutilizar(segundos):
            for p in self.sis._procesos.values():
                p["inicio"] = "1700000000-123457"
        with patch.object(self.sis, "dormir", side_effect=reutilizar) as esperar:
            self.assertTrue(self.ciclo()["acciones"][0]["hecho"])
        esperar.assert_called_once()

    def test_la_huella_solo_se_suma_si_la_parte_aun_es_suya(self):
        sis = v.Sistema()
        def medir(*args):
            self.sis._procesos[41] = proc(41, "/otra/app", ppid=1)
            return "PID MEM %CPU\n40 21M 0.0\n41 1500M 0.1\n"
        with patch.object(sis, "correr", side_effect=medir) as correr, \
                patch.object(self.sis, "huellas_codex", sis.huellas_codex):
            self.assertEqual(self.ciclo()["acciones"][0]["mem_mb"], 21)
        correr.assert_called_once_with(["/usr/bin/top", "-l", "1", "-stats", "pid,mem,cpu"])

    def test_simulacro_deja_intactos_estado_procesos_y_anotaciones(self):
        antes = copy.deepcopy(self.estado)
        for forzar in (False, True):
            informe = self.ciclo(simular=True, forzar=forzar)
            self.assertIn("Cerraría un ayudante de Codex", v.resumen_amigable(informe)["lineas"][0]["texto"])
            self.assertEqual(self.estado, antes)
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.assertFalse(self.sis.hizo("sockets_codex"))
        self.assertFalse(self.sis.hizo("borrar_anotaciones_codex"))


class AnotacionesDeCodex(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.raiz = Path(carpeta.name)
        self.datos = self.raiz / ".claude/plugins/data"
        self.estado = self.datos / "complemento/state"
        self.temporal = self.raiz / "codex-companion"
        for cambio in (patch.object(Path, "home", return_value=self.raiz),
                       patch.dict(os.environ, TMPDIR=str(self.raiz))):
            cambio.start()
            self.addCleanup(cambio.stop)
        self.cerrado = broker()
        self.anotacion = {"pid": 40, "endpoint": "unix:" + self.cerrado["socket"]}

    def anotar(self, base, carpeta, **cambios):
        ruta = base / carpeta / "broker.json"
        v.guardar_json(ruta, dict(self.anotacion, **cambios))
        return ruta

    def borrar(self):
        v.Sistema().borrar_anotaciones_codex([self.cerrado])

    def lote(self, *pids):
        procesos = tabla(*(broker(pid, mem=120) for pid in pids))
        self.sis = SistemaFalso([MEM_BIEN], procesos)
        self.sis.borrar_anotaciones_codex = v.Sistema().borrar_anotaciones_codex
        self.uso = {}
        self.ciclo()
        for ficha in self.uso["ayudantes_codex"].values():
            ficha["sin_uso"] = 1800
        return [self.anotar(self.estado, str(pid), pid=pid, endpoint="unix:" + procesos[pid]["socket"])
                for pid in pids]

    def ciclo(self):
        return v.ciclo(self.sis, cfg(), self.uso)["acciones"]

    def test_solo_el_pid_y_endpoint_del_avisado_en_ambos_lugares(self):
        primero, segundo, tercero = self.lote(40, 50, 60)
        buenas = [self.anotar(self.estado, "a"), self.anotar(self.temporal, "b")]
        vecino = buenas[0].with_name("broker.pid")
        vecino.write_text("40")
        otras = [vecino, segundo, self.anotar(self.estado, "c", pid=50),
                 self.anotar(self.temporal, "d", endpoint="unix:/otro/broker.sock"),
                 self.anotar(self.estado, "e", pid=50, endpoint="unix:" + broker(50)["socket"]),
                 self.anotar(self.raiz, "otra"), self.anotar(self.estado, "mas/adentro")]
        antes = {ruta: ruta.read_bytes() for ruta in otras}
        self.sis.cerrar_codex = v.Sistema().cerrar_codex
        def enviar(pid, senal):
            if pid == 50:
                raise PermissionError
            self.sis._procesos.pop(pid)
        with patch.object(v.os, "kill", side_effect=enviar) as enviar_senal:
            cerrada, fallida = self.ciclo()
        self.assertEqual([llamada.args[0] for llamada in enviar_senal.call_args_list], [40, 50, 60])
        self.assertTrue(cerrada["hecho"])
        self.assertFalse(fallida["hecho"])
        for ruta in buenas + [primero, tercero]:
            self.assertFalse(ruta.exists())
        for ruta, contenido in antes.items():
            self.assertTrue(ruta.is_file(), ruta)
            self.assertEqual(ruta.read_bytes(), contenido)

    def test_sin_huellas_cierra_el_lote_y_retira_ambas_anotaciones(self):
        rutas = self.lote(40, 50)
        with patch.object(self.sis, "huellas_codex", return_value={}):
            accion, = self.ciclo()
        self.assertEqual((accion["nombre"], accion["hecho"], accion["mem_mb"]), ("2 ayudantes de Codex", True, 0))
        self.assertFalse(any(ruta.exists() for ruta in rutas))

    def test_si_muere_justo_antes_de_la_senal_se_cuenta_y_el_lote_sigue(self):
        rutas = self.lote(40, 50)
        self.sis.cerrar_codex = v.Sistema().cerrar_codex
        def enviar(pid, senal):
            self.sis._procesos.pop(pid)
            if pid == 40:
                raise ProcessLookupError
        with patch.object(v.os, "kill", side_effect=enviar):
            accion, = self.ciclo()
        self.assertEqual((accion["nombre"], accion["hecho"]), ("2 ayudantes de Codex", True))
        self.assertFalse(self.sis._procesos)
        self.assertFalse(any(ruta.exists() for ruta in rutas))

    def test_si_falla_el_segundo_solo_retira_la_del_primero(self):
        primero, segundo = self.lote(40, 50)
        cerrar = self.sis.cerrar_codex
        def enviar(pid):
            self.assertTrue(primero.exists())
            if pid == 50:
                raise RuntimeError("fallo durante el lote")
            return cerrar(pid)
        with patch.object(self.sis, "cerrar_codex", side_effect=enviar), self.assertRaises(RuntimeError):
            self.ciclo()
        self.assertFalse(primero.exists())
        self.assertTrue(segundo.is_file())

    def test_retira_antes_de_esperar_aunque_tarde_20_segundos_en_salir(self):
        ruta, = self.lote(40)
        self.sis.cierre_funciona = False
        esperar = v.esperar_ayudantes
        def comprobar(sis, pendientes):
            self.assertFalse(ruta.exists())
            return esperar(sis, pendientes)
        with patch.object(v, "esperar_ayudantes", side_effect=comprobar) as espera, \
                patch.object(v.time, "monotonic", return_value=0) as reloj:
            def dormir(segundos):
                reloj.return_value += segundos
                if reloj.return_value >= 20:
                    self.sis._procesos.pop(40)
            self.sis.dormir = dormir
            accion, = self.ciclo()
            espera.assert_called_once()
            self.assertEqual(reloj.return_value, 15)
            self.assertFalse(accion["hecho"])
            self.sis.dormir(5)
        self.assertFalse(self.sis._procesos)
        self.assertFalse(ruta.exists())

    def test_roto_lista_campos_invalidos_archivo_ausente_y_sin_permiso(self):
        (self.estado / "ausente").mkdir(parents=True)
        roto = self.anotar(self.estado, "roto")
        roto.write_text("{")
        lista = self.anotar(self.estado, "lista")
        lista.write_text("[]")
        sin_permiso = self.anotar(self.estado, "sin permiso")
        sin_borrado = self.anotar(self.temporal, "no se borra")
        intactas = [roto, lista, sin_permiso, sin_borrado, self.anotar(self.estado, "mal", endpoint=[])]
        legible = self.anotar(self.temporal, "legible")
        leer, quitar = Path.read_text, Path.unlink
        def lectura(ruta, **opciones):
            if ruta == sin_permiso:
                raise PermissionError
            return leer(ruta, **opciones)
        def borrado(ruta):
            if ruta == sin_borrado:
                raise PermissionError
            quitar(ruta)
        with patch.object(Path, "read_text", lectura), patch.object(Path, "unlink", borrado):
            self.borrar()
        self.assertFalse(legible.exists())
        for ruta in intactas:
            self.assertTrue(ruta.exists())

    def test_no_sigue_enlaces_a_otras_carpetas_ni_archivos(self):
        fuera = self.anotar(self.raiz, "fuera")
        self.estado.mkdir(parents=True)
        enlace = self.estado / "enlace"
        enlace.symlink_to(fuera.parent)
        archivo = self.estado / "otra/broker.json"
        archivo.parent.mkdir()
        archivo.symlink_to(fuera)
        self.borrar()
        self.assertTrue(fuera.is_file())
        self.assertTrue(archivo.is_symlink())

    def test_si_el_complemento_ya_reemplazo_el_archivo_se_conserva_el_nuevo(self):
        ruta = self.anotar(self.estado, "a")
        leer = v.cargar_json
        def reemplazar(ruta, defecto):
            anterior = leer(ruta, defecto)
            v.guardar_json(ruta, dict(self.anotacion, pid=60))
            return anterior
        with patch.object(v, "cargar_json", side_effect=reemplazar):
            self.borrar()
        self.assertEqual(leer(ruta, {}).get("pid"), 60)


class UsoDelEmulador(unittest.TestCase):
    def setUp(self):
        self.qemu = proc(71, QEMU_ANDROID + " -avd Finanzas -port 5554", cpu=100, mem=12000)
        self.sis = SistemaFalso([MEM_BIEN], tabla(self.qemu))
        self.estado = {}

    def observar(self, minuto, ajustes=None):
        procesos = self.sis.procesos_ligeros()
        emus = v.emuladores_android(self.sis, procesos)
        v.registrar_uso_emuladores(self.sis, emus, procesos, self.sis.apps(), self.sis.actividad,
                                   self.estado, ajustes or cfg(), AHORA + minuto * 60)
        return self.estado["emuladores"].get(emus[0]["id"]) if emus else None

    def test_primera_vista_y_siguiente_minuto_quieto(self):
        self.assertEqual(self.observar(0)["ultimo_uso"], AHORA)
        self.assertEqual(self.observar(1)["sin_uso"], 60)

    def test_gradle_en_este_momento(self):
        self.observar(0)
        self.sis.actividad["gradle"] = True
        self.assertEqual(self.observar(1)["sin_uso"], 0)

    def test_cliente_adb_incluso_con_espacios_pero_no_servidor(self):
        adb = "/Disco externo/Android/sdk/platform-tools/adb"
        self.sis._procesos[72] = proc(72, adb + " -L tcp:5037 fork-server server --reply-fd 4", ejecutable=adb)
        self.observar(0)
        self.assertEqual(self.observar(1)["sin_uso"], 60)
        self.sis._procesos[72]["comando"] = adb + " -s emulator-5554 shell echo fork-server server"
        self.assertEqual(self.observar(2)["sin_uso"], 0)

    def test_servidor_adb_con_otras_opciones_y_con_progname_o_enlace(self):
        ruta = "/Volumes/Disco externo/sdk/platform-tools/adb"
        for argv0 in ("adb", "/opt/homebrew/bin/adb", ruta):
            for opciones in ("-a -L tcp:localhost:5037", "-d -Hhost -P 5037", "--one-device pixel"):
                with self.subTest(argv0=argv0, opciones=opciones):
                    p = proc(18, argv0 + " " + opciones + " fork-server server", ejecutable=ruta)
                    self.assertFalse(v.es_cliente_adb(p))
                    p["comando"] = argv0 + " -d shell fork-server server"
                    self.assertTrue(v.es_cliente_adb(p))

    def test_ventana_del_emulador_y_android_studio(self):
        self.observar(0)
        for minuto, (pid, bundle) in enumerate(((71, None), (74, "com.google.android.studio")), 1):
            with self.subTest(bundle=bundle):
                self.sis._apps = [app("Ventana", bundle, pid, al_frente=True)]
                self.assertEqual(self.observar(minuto)["ultimo_uso"], AHORA + minuto * 60)

    def test_toque_nuevo(self):
        self.observar(0)
        self.sis.sondeos[5554] = (True, 1001, 1000)
        self.assertEqual(self.observar(1)["sin_uso"], 0)

    def test_bytes_de_adb_de_otros_cuentan_y_los_del_sondeo_no(self):
        self.observar(0)
        bytes_ = 1000
        for minuto, (suma, sin_uso) in enumerate(((0, 60), (96, 120), (192, 0), (0, 60)), 1):
            bytes_ += suma
            self.sis.sondeos[5554] = (True, 1000, bytes_)
            self.assertEqual(self.observar(minuto)["sin_uso"], sin_uso)

    def test_el_trafico_del_propio_sondeo_no_cuenta(self):
        bytes_ = [5000]
        def sondear(puerto):
            bytes_[0] += 620  # lo medido en un emulador real
            self.sis.sondeos[5554] = (True, 1000, bytes_[0])
            return True, 1000
        with patch.object(self.sis, "sondear_emulador", side_effect=sondear):
            for minuto in range(4):
                ficha = self.observar(minuto)
        self.assertEqual(ficha["sin_uso"], 180)
        self.assertEqual(ficha["muestra"]["trafico"], {"50000": bytes_[0]})

    def test_conexion_nueva_o_ilegible_no_es_uso_por_si_sola(self):
        self.observar(0)
        for minuto, bytes_ in enumerate(({"50001": 2500}, None, {"50002": 8192}), 1):
            self.sis.sondeos[5554] = (True, 1000, bytes_)
            self.assertEqual(self.observar(minuto)["sin_uso"], minuto * 60)
        with patch.object(self.sis, "trafico_emulador", return_value=None):
            self.assertEqual(self.observar(4)["sin_uso"], 240)
        self.assertEqual(self.observar(5)["sin_uso"], 300)
        self.sis.sondeos[5554] = (True, 1000, {"50002": 8400, "50003": 1})
        self.assertEqual(self.observar(6)["sin_uso"], 0)

    def test_una_instalacion_por_una_conexion_nueva_es_uso(self):
        for previo in ({"50000": 1000}, {}):  # servidor ADB reiniciado, y servidor recién arrancado
            with self.subTest(previo=previo):
                self.estado.clear()
                self.sis.sondeos[5554] = (True, 1000, previo)
                self.observar(0)
                self.sis.sondeos[5554] = (True, 1000, {"50001": 80_000_000})
                self.assertEqual(self.observar(1)["sin_uso"], 0)

    def test_un_fallo_de_nettop_no_oculta_el_trafico_ni_deja_el_sondeo_sin_descontar(self):
        self.observar(0)
        self.sis.llamadas.clear()
        with patch.object(self.sis, "trafico_emulador", return_value=None):
            self.assertEqual(self.observar(1)["muestra"]["trafico"], {"50000": 1000})
        self.assertFalse(self.sis.hizo("sondear_emulador"))
        self.sis.sondeos[5554] = (True, 1000, 80_000_000)
        self.assertEqual(self.observar(2)["sin_uso"], 0)

    def test_ps_vacio_no_borra_lo_observado(self):
        self.observar(0)
        self.observar(1)
        v.registrar_uso_emuladores(self.sis, [], {}, [], self.sis.actividad, self.estado, cfg(), AHORA + 120)
        self.assertEqual(self.observar(3)["sin_uso"], 180)

    def test_sin_puerto_no_cuenta_tiempo_sin_uso(self):
        self.qemu["comando"] = QEMU_ANDROID + " -avd Finanzas -ports 5554,5600"
        for minuto in range(4):
            ficha = self.observar(minuto)
        self.assertEqual(ficha["sin_uso"], 0)
        self.assertEqual(v.puerto_de_opciones("qemu -ports 5556,5557"), 5556)

    def test_trabado_no_lo_protegen_las_ordenes_atascadas_ni_su_ventana(self):
        adb = "/sdk/platform-tools/adb"
        for caso in ("adb", "gradle", "ventana"):
            with self.subTest(caso=caso):
                self.setUp()
                self.sis.sondeos[5554] = (False, None, 1000)
                if caso == "adb":
                    self.sis._procesos[72] = proc(72, adb + " -s emulator-5554 shell getprop x", ejecutable=adb)
                self.sis.actividad["gradle"] = caso == "gradle"
                if caso == "ventana":
                    self.sis._apps = [app("Qemu", None, 71, al_frente=True)]
                for minuto in range(3):
                    ficha = self.observar(minuto)
                self.assertEqual(ficha["sin_uso"], 120)

    def test_senales_debiles_protegen_tres_horas_desde_el_ultimo_toque(self):
        adb = "/sdk/platform-tools/adb"
        for caso in ("logcat", "gradle", "bytes", "cpu alterna", "cpu a ratos"):
            with self.subTest(caso=caso):
                self.setUp()
                if caso == "logcat":
                    self.sis._procesos[72] = proc(72, adb + " -s R58N90ABCDE logcat", ejecutable=adb)
                self.sis.actividad["gradle"] = caso == "gradle"
                segundos = 0
                for minuto in range(212):
                    alta = caso == "cpu alterna" and minuto % 2 or caso == "cpu a ratos" and minuto % 25 == 0
                    segundos += 27 if alta else 9
                    self.qemu["segundos_cpu"] = segundos
                    self.sis.sondeos[5554] = (True, 1000, 1000 + (5000 * minuto if caso == "bytes" else 0))
                    ficha = self.observar(minuto)
                    if minuto <= 180 and caso != "cpu a ratos":
                        self.assertLessEqual(ficha["sin_uso"], 60)
                self.assertGreaterEqual(ficha["sin_uso"], 30 * 60)
                self.sis.sondeos[5554] = (True, 2000, 1000 + 5000 * 211)
                self.assertEqual((self.observar(212)["sin_uso"], ficha["sin_toques"]), (0, 0))

    def test_ventana_delante_sin_nadie_en_la_mac(self):
        self.sis._apps = [app("Qemu", None, 71, al_frente=True)]
        for ausente, sin_uso in ((3, 0), (29.9, 0), (None, 0), (30, 60), (600, 120)):
            self.sis.ausente_min = ausente
            minuto = getattr(self, "minuto", 0)
            self.minuto = minuto + 1
            if not minuto:
                self.observar(0)
            self.assertEqual(self.observar(self.minuto)["sin_uso"], sin_uso)

    def test_el_puerto_de_otro_emulador_no_protege_ni_se_sondea(self):
        self.sis._procesos[72] = proc(72, QEMU_ANDROID + " -avd Finanzas -port 5554", cpu=1)
        self.sis.sin_puerto = {72}
        for minuto in range(3):
            self.sis.sondeos[5554] = (True, 1000 + minuto, 1000 + 500 * minuto)
            self.observar(minuto)
        self.assertEqual([(f["sin_uso"], f["muestra"]["responde"]) for f in self.estado["emuladores"].values()],
                         [(0, True), (120, None)])
        self.assertEqual(len(self.sis.hizo("sondear_emulador")), 3)

    def test_lector_de_nettop(self):
        salida = (",bytes_in,bytes_out,\nqemu-system-aar.41772,3346101,2095252,\n"
                  "tcp4 127.0.0.1:5641<->*:*,,,\ntcp6 ::1.5641<->*.*,,,\n"
                  "tcp4 127.0.0.1:5641<->127.0.0.1:52154,6844,1392875,\n"
                  "tcp6 ::1.52156<->::1.52148,3324103,687223,\n")
        self.assertEqual(v.interpretar_nettop(salida, 5640), (True, {"52154": 1399719}))
        self.assertEqual(v.interpretar_nettop(salida.replace("127.0.0.1:52154", "127.0.0.1:52154x"), 5640), (True, {}))
        self.assertEqual(v.interpretar_nettop(salida, 5554), (False, {}))
        self.assertIsNone(v.interpretar_nettop("", 5640))
        self.assertIsNone(v.interpretar_nettop(salida, None))
        sis = v.Sistema()
        with patch.object(sis, "correr", return_value=salida) as correr:
            self.assertEqual(sis.trafico_emulador(41772, 5640), (True, {"52154": 1399719}))
            self.assertIn("41772", correr.call_args.args[0])

    def test_cpu_media_del_quince_y_por_encima_del_cuarenta(self):
        self.observar(0)
        for minuto, (segundos, sin_uso) in enumerate(((9, 60), (33, 120), (58, 0)), 1):
            self.qemu["segundos_cpu"] = segundos
            self.assertEqual(self.observar(minuto)["sin_uso"], sin_uso)

    def test_cpu_sola_se_agota_a_las_tres_horas_y_un_toque_la_renueva(self):
        self.observar(0)
        for minuto in range(1, 182):
            self.qemu["segundos_cpu"] = minuto * 45
            ficha = self.observar(minuto)
            self.assertEqual(ficha["sin_uso"], 0 if minuto <= 180 else 60)
        self.sis.sondeos[5554] = True, 3000, 1000
        self.assertEqual(self.observar(182)["sin_uso"], 0)
        self.qemu["segundos_cpu"] += 45
        self.assertEqual(self.observar(183)["sin_uso"], 0)

    def test_cpu_no_protege_si_se_traba_y_si_protege_sin_servidor(self):
        self.observar(0)
        for minuto in (1, 2):
            self.sis.sondeos[5554] = False, None, None
            self.qemu["segundos_cpu"] = 50 * minuto
            ficha = self.observar(minuto)
            self.assertEqual(ficha["sin_uso"], minuto * 60)
            self.assertEqual(ficha["no_responde_desde"], AHORA + 60)
        self.sis.sondeos[5554] = None, None, None
        self.qemu["segundos_cpu"] = 150
        ficha = self.observar(3)
        self.assertEqual(ficha["sin_uso"], 0)
        self.assertIsNone(ficha["no_responde_desde"])

    def test_hueco_mayor_de_cinco_minutos_no_suma(self):
        self.observar(0)
        self.assertEqual(self.observar(5)["sin_uso"], 300)
        self.assertEqual(self.observar(5 + 480)["sin_uso"], 300)
        self.assertEqual(self.observar(6 + 480)["sin_uso"], 360)

    def test_pid_reciclado_empieza_de_cero_y_se_borra_al_salir(self):
        self.observar(0)
        anterior = next(iter(self.estado["emuladores"]))
        self.observar(1)
        self.qemu["inicio"] = "1700000000-123457"
        self.assertEqual(self.observar(2)["sin_uso"], 0)
        self.assertNotIn(anterior, self.estado["emuladores"])
        self.sis._procesos.clear()
        self.sis._procesos[1] = proc(1, "/sbin/launchd")
        self.observar(3)
        self.assertEqual(self.estado["emuladores"], {})

    def test_el_toque_durante_una_desconexion_se_ve_al_recuperar_el_servidor(self):
        self.observar(0)
        self.sis.sondeos[5554] = None, None, None
        self.assertEqual(self.observar(1)["sin_uso"], 60)
        self.sis.sondeos[5554] = True, 2000, 1000
        self.assertEqual(self.observar(2)["sin_uso"], 0)

    def test_la_revalidacion_no_mide_cpu_ni_renueva_la_proteccion(self):
        self.observar(0)
        self.qemu["segundos_cpu"] = 50
        self.observar(1)
        emu, = v.emuladores_android(self.sis, self.sis._procesos)
        ficha = self.estado["emuladores"][emu["id"]]
        with patch.object(self.sis, "segundos_cpu_emulador") as medir:
            self.assertFalse(v.actualizar_uso_emulador(self.sis, emu, self.sis._procesos, [], self.sis.actividad,
                                                      ficha, cfg(), AHORA + 60.2, revalidar=True))
            medir.assert_not_called()
        self.assertEqual(ficha["sin_toques"], 60)
        self.qemu["segundos_cpu"] = 100
        self.assertAlmostEqual(self.observar(2)["sin_toques"], 120, delta=1)

    def test_un_minuto_interrumpido_por_la_pausa_no_suma(self):
        self.observar(0)
        ficha = self.observar(1)
        ficha["interrumpida"] = True
        self.assertEqual(self.observar(2)["sin_uso"], 60)
        self.assertEqual(self.observar(3)["sin_uso"], 120)

    def test_ligero_con_titulo_cambiado_y_otro_qemu_que_imita_el_comando(self):
        self.qemu.update(comando="nombre cambiado @Finanzas -ports 5554,5555")
        self.sis.rutas[71] = self.qemu.pop("ejecutable")
        self.sis._procesos[72] = proc(72, QEMU_ANDROID + " -avd Otro -port 5556")
        self.sis.rutas[72] = "/opt/homebrew/bin/qemu-system-aarch64"
        del self.sis._procesos[72]["ejecutable"]
        emus = v.emuladores_android(self.sis, self.sis.procesos_ligeros())
        self.assertEqual([(e["pid"], e["nombre"], e["puerto"]) for e in emus], [(71, "Finanzas", 5554)])

    def test_los_contadores_de_dos_emuladores_son_independientes(self):
        self.sis._procesos[72] = proc(72, QEMU_ANDROID + " @Pixel -port 5556")
        self.observar(0)
        self.sis.sondeos[5556] = True, 8000, 1000
        self.observar(1)
        valores = {e["nombre"]: self.estado["emuladores"][e["id"]]["sin_uso"]
                   for e in v.emuladores_android(self.sis, self.sis._procesos)}
        self.assertEqual(valores, {"Finanzas": 60, "Pixel": 0})

    def test_lector_de_la_huella(self):
        sis = v.Sistema()
        with patch.object(sis, "correr", return_value="PID MEM %CPU\n40 7771M 0.0\n") as correr:
            self.assertEqual(sis.huella_mb(40), 7771)
            self.assertIn("40", correr.call_args.args[0])
            correr.return_value = ""
            self.assertIsNone(sis.huella_mb(40))

    def test_lectores_de_ps_y_lsof(self):
        sis = v.Sistema()
        with patch.object(sis, "ruta_de_proceso", return_value=QEMU_ANDROID), patch.object(sis, "correr") as correr:
            for tiempo, segundos in (("215:05.19", 12905.19), ("01:02:03", 3723), ("1-03:00:09", 97209),
                                    ("basura", None)):
                correr.return_value = tiempo
                self.assertEqual(sis.segundos_cpu_emulador(71), segundos)
                self.assertEqual(correr.call_args.args[0], ["/bin/ps", "-p", "71", "-o", "time="])
            correr.return_value = "qemu 71 IPv4 TCP 127.0.0.1:5554 (LISTEN)\nqemu 71 IPv6 TCP [::1]:5555 (LISTEN)"
            self.assertEqual(sis.puerto_emulador(71, ""), 5554)
            self.assertEqual(correr.call_args.args[0], ["/usr/sbin/lsof", "-nP", "-a", "-p", "71", "-iTCP",
                                                        "-sTCP:LISTEN"])
            # Los pares internos de qemu (medidos en un emulador real) no confunden.
            correr.return_value += "\nqemu 71 TCP [::1]:54470 (LISTEN)\nqemu 71 TCP [::1]:54471 (LISTEN)"
            self.assertEqual(sis.puerto_emulador(71, ""), 5554)
            correr.return_value += "\nqemu 71 TCP *:5560 (LISTEN)\nqemu 71 TCP *:5561 (LISTEN)"
            self.assertIsNone(sis.puerto_emulador(71, ""))


class ProtocoloDelEmulador(unittest.TestCase):
    def conversar(self, caso, tcp=False, salida_guest=None, motivo_fail=b"device offline"):
        # Por socketpair comprobamos el intercambio y los tiempos incluso en un sandbox sin bind TCP.
        puerto = 51234
        if tcp:
            escucha = socket.socket()
            self.addCleanup(escucha.close)
            try:
                escucha.bind(("127.0.0.1", 0))
            except PermissionError as e:
                self.skipTest("el sandbox impide escuchar en TCP local: %s" % e)
            escucha.listen(1)
            escucha.settimeout(7)
            puerto = escucha.getsockname()[1]
        else:
            cliente, servidor = socket.socketpair()
            self.addCleanup(cliente.close)
            self.addCleanup(servidor.close)
        fin = threading.Event()
        errores = []
        ordenes = []

        def servir():
            try:
                with (escucha.accept()[0] if tcp else servidor) as conexion:
                    conexion.settimeout(7)
                    with conexion.makefile("rb") as entrada:
                        for paso in range(2):
                            largo = int(entrada.read(4), 16)
                            ordenes.append(entrada.read(largo))
                            if caso == "cuelgue":
                                fin.wait(2 if paso == 0 else 8)
                                if fin.is_set():
                                    return
                            if caso == "FAIL":
                                conexion.sendall(b"FAIL%04x" % len(motivo_fail) + motivo_fail)
                                return
                            if caso == "corto":
                                conexion.sendall(b"OK")
                                return
                            conexion.sendall(b"O")
                            conexion.sendall(b"KAY")
                        salida = b"  mLastUserActivityTime=12345 (102 ms ago)\nFIN\n"
                        if caso == "basura":
                            salida = salida.replace(b"12345", b"-89")
                        if caso == "desborde":
                            salida = salida.replace(b"12345", b"9223372036854775808")
                        if caso == "parcial":
                            salida = salida[:-5]
                        conexion.sendall(salida if salida_guest is None else salida_guest)
                        if caso == "sin_eof":
                            fin.wait(7)
            except Exception as e:
                errores.append(e)

        hilo = threading.Thread(target=servir, daemon=True)
        hilo.start()
        inicio = time.monotonic()
        try:
            with patch.dict(os.environ, ANDROID_ADB_SERVER_PORT=str(puerto)):
                if tcp:
                    resultado = v.leer_sondeo_adb(5554)
                else:
                    with patch.object(v.socket, "socket") as abrir:
                        conexion = abrir.return_value.__enter__.return_value
                        conexion.recv, conexion.sendall, conexion.settimeout = cliente.recv, cliente.sendall, cliente.settimeout
                        resultado = v.leer_sondeo_adb(5554)
                        conexion.connect.assert_called_once_with(("127.0.0.1", puerto))
        finally:
            fin.set()
            hilo.join(timeout=8)
        self.assertFalse(hilo.is_alive())
        self.assertEqual(errores, [])
        self.assertEqual(ordenes[0], b"host:transport:emulator-5554")
        if caso not in ("FAIL", "corto"):
            self.orden_guest = ordenes[1]
            self.assertTrue(ordenes[1].startswith(b"shell:"))
            self.assertIn(b"dumpsys power", ordenes[1])
        if caso == "cuelgue":
            self.assertGreater(time.monotonic() - inicio, 4.5)
            self.assertLess(time.monotonic() - inicio, 6.5)
        return resultado

    casos = (("bien", (True, 12345)), ("FAIL", (False, None)),
             ("corto", (None, None)), ("parcial", (None, None)),
             ("basura", (True, None)), ("desborde", (True, None)),
             ("cuelgue", (False, None)))

    def test_salida_literal_de_android(self):
        salida = (b" mLastUserActivityTime(excludingAttention)=5746\n"
                  b"lastUserActivityTime=5748 (61957 ms ago)\n"
                  b"lastUserActivityTimeNoChangeLights=0 (67705 ms ago)\nFIN\n")
        self.assertEqual(self.conversar("bien", salida_guest=salida), (True, 5746))

    def test_sondeo_silencia_stderr_de_cada_orden(self):
        self.conversar("bien")
        for patron in (rb"dumpsys power 2>/dev/null", rb"grep [^|;]+2>/dev/null", rb"echo FIN 2>/dev/null"):
            with self.subTest(patron=patron):
                self.assertRegex(self.orden_guest, patron)
        self.assertIn(b"grep -i 'lastUserActivityTime'", self.orden_guest)  # incluye el campo con (…)

    def test_toque_ilegible_no_impide_saber_que_responde(self):
        for salida, toque in (
            (b"mLastUserActivityTime(otroNombre)=0\nFIN\n", 0),
            (b"mLastUserActivityTime=9223372036854775808\nFIN\n", None),
            (b"mLastUserActivityTime=roto\nFIN\n", None),
            (b"lastUserActivityTimeNoChangeLights=100\nFIN\n", None),
        ):
            with self.subTest(salida=salida):
                self.assertEqual(self.conversar("bien", salida_guest=salida), (True, toque))

    def test_fin_confirma_la_respuesta_sin_esperar_al_cierre_del_socket(self):
        self.assertEqual(self.conversar("sin_eof", salida_guest=b"FIN\r\n"), (True, None))

    def test_solo_device_offline_confirma_que_android_no_responde(self):
        for motivo, responde in ((b"device offline", False), (b"device 'emulator-5554' not found", None),
                                 (b"device unauthorized.", None), (b"otro fallo", None)):
            with self.subTest(motivo=motivo):
                self.assertEqual(self.conversar("FAIL", motivo_fail=motivo), (responde, None))

    def test_servidor_de_mentira_en_tcp_local(self):
        for caso, esperado in self.casos:
            self.assertEqual(self.conversar(caso, tcp=True), esperado, caso)

    def test_respuestas_y_plazo_de_cinco_segundos_para_todo_el_sondeo(self):
        for caso, esperado in self.casos:
            with self.subTest(caso=caso):
                self.assertEqual(self.conversar(caso), esperado)

    def test_sin_servidor_es_desconocido(self):
        with patch.object(v.socket, "socket") as abrir, patch.dict(os.environ, ANDROID_ADB_SERVER_PORT="5038"):
            conexion = abrir.return_value.__enter__.return_value
            conexion.connect.side_effect = ConnectionRefusedError()
            self.assertEqual(v.leer_sondeo_adb(5554), (None, None))
            conexion.connect.assert_called_once_with(("127.0.0.1", 5038))
            conexion.sendall.assert_not_called()


class ReglaGradle(unittest.TestCase):
    def test_detiene_los_ayudantes_inactivos(self):
        acciones = v.regla_gradle(tabla(proc(1, GRADLE, 1800, 0.1, 45), proc(2, KOTLIN, 900, 0.0, 44),
                                        proc(3, JBR + " -jar otra-cosa.jar", 700)), cfg())
        self.assertEqual([(a["tipo"], a["pid"], a["nombre"]) for a in acciones],
                         [("terminar_pid", 1, "Ayudante de Gradle"), ("terminar_pid", 2, "Ayudante de Kotlin")])
        self.assertEqual(acciones[0]["mem_mb"], 1800)

    def test_no_toca_nada_si_hay_compilacion(self):
        for cliente in ("/bin/zsh ./gradlew assembleDebug",
                        JBR + " -classpath gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain build"):
            self.assertEqual(v.regla_gradle(tabla(proc(1, GRADLE, 1800, 0.1, 45), proc(9, cliente)), cfg()), [])

    def test_no_toca_los_recientes_ni_los_ocupados(self):
        self.assertEqual(v.regla_gradle(tabla(proc(1, GRADLE, 1800, 0.1, minutos=4)), cfg()), [])
        self.assertEqual(v.regla_gradle(tabla(proc(1, GRADLE, 1800, cpu=85.0, minutos=45)), cfg()), [])

    def test_cliente_de_gradle_9_protege_el_daemon_y_anota_la_compilacion(self):
        procesos = tabla(proc(1, DAEMON_GRADLE_9, 1800, 0.1, 45), proc(9, CLIENTE_GRADLE_9))
        estado = {}
        self.assertEqual(v.regla_gradle(procesos, cfg(), estado, AHORA), [])
        self.assertEqual(estado["ultima_compilacion_gradle"], AHORA)

    def test_variantes_del_cliente_protegen_el_daemon(self):
        for cliente in (JBR + " -jar /p/gradle/wrapper/gradle-wrapper.jar build",
                        JBR + " -Dorg.gradle.appname=gradlew otra.Clase",
                        JBR + " -classpath /p/gradle/wrapper/gradle-wrapper.jar:/p/otro.jar org.gradle.wrapper.GradleWrapperMain build",
                        "/bin/zsh ./gradlew assembleDebug", JBR + " org.gradle.wrapper.GradleWrapperMain",
                        JBR + " org.gradle.launcher.GradleMain", "gradle-wrapper.jar", JBR + " -jar gradle-wrapper.jar",
                        JBR + " -Darchivo=gradle-wrapper.jar", JBR + " -cp /p/otro.jar:gradle-wrapper.jar:/p/fin.jar otra.Clase"):
            with self.subTest(cliente=cliente):
                procesos = tabla(proc(1, DAEMON_GRADLE_9, 1800, 0.1, 45), proc(9, cliente))
                self.assertEqual(v.regla_gradle(procesos, cfg()), [])

    def test_cliente_de_gradle_8_con_opciones_del_daemon_kotlin_protege_el_daemon(self):
        cliente = (JBR + " -Dkotlin.daemon.jvm.options=-Xmx1g -classpath /p/gradle/wrapper/gradle-wrapper.jar "
                   "org.gradle.wrapper.GradleWrapperMain build")
        procesos = tabla(proc(1, DAEMON_GRADLE_9, 1800, 0.1, 45), proc(9, cliente))
        self.assertEqual(v.regla_gradle(procesos, cfg()), [])

    def test_daemon_solo_o_con_marcas_del_cliente_se_detiene(self):
        for comando, nombre in ((DAEMON_GRADLE_9, "Ayudante de Gradle"),
                                (DAEMON_GRADLE_9.replace(" -cp ", " -Dorg.gradle.appname=gradlew -cp "), "Ayudante de Gradle"),
                                (DAEMON_GRADLE_9.replace(" -cp ", " -cp gradle-wrapper.jar:"), "Ayudante de Gradle"),
                                (KOTLIN.replace(" -Dkotlin", " -Dorg.gradle.appname=gradlew -Dkotlin"), "Ayudante de Kotlin")):
            with self.subTest(comando=comando):
                estado = {}
                acciones = v.regla_gradle(tabla(proc(1, comando, 1800, 0.1, 45)), cfg(), estado, AHORA)
                self.assertEqual([(a["tipo"], a["pid"], a["nombre"]) for a in acciones], [("terminar_pid", 1, nombre)])
                self.assertNotIn("ultima_compilacion_gradle", estado)

    def test_nombres_parecidos_al_cliente_no_protegen_el_daemon(self):
        for comando in ("vim /p/gradle/wrapper/gradle-wrapper.properties", "cp gradle-wrapper.jar.bak /tmp",
                        JBR + " -Dorg.gradle.appname=gradlew.bat", JBR + " -Dorg.gradle.appname=gradlewx",
                        JBR + " -jar otro-gradle-wrapper.jar"):
            with self.subTest(comando=comando):
                procesos = tabla(proc(1, DAEMON_GRADLE_9, 1800, 0.1, 45), proc(9, comando))
                acciones = v.regla_gradle(procesos, cfg())
                self.assertEqual([(a["tipo"], a["pid"]) for a in acciones], [("terminar_pid", 1)])

    def test_no_toca_nada_si_hubo_compilacion_hace_poco(self):
        procesos = tabla(proc(1, GRADLE, 1800, 0.1, 45))
        self.assertEqual(v.regla_gradle(procesos, cfg(), {"ultima_compilacion_gradle": AHORA - 4 * 60}, AHORA), [])
        self.assertEqual(len(v.regla_gradle(procesos, cfg(), {"ultima_compilacion_gradle": AHORA - 25 * 60}, AHORA)), 1)

    def test_regla_apagada(self):
        self.assertEqual(v.regla_gradle(tabla(proc(1, GRADLE, 1800, 0.1, 45)), cfg(reglas={"gradle": False})), [])


class ReglaSimulador(unittest.TestCase):
    SIMS = [{"udid": UDID, "nombre": "iPhone 18 Pro"}]

    def procesos(self, cpu_app=0.2, minutos=90, extra=()):
        return tabla(proc(100, LAUNCHD_SIM, 20, 0.0, minutos),
                     proc(101, "/Library/Developer/CoreSimulator/Volumes/iOS/RuntimeRoot/usr/libexec/backboardd", 300, 0.1, minutos, ppid=100),
                     proc(102, "/Users/x/Library/Developer/CoreSimulator/Devices/%s/data/Containers/Bundle/Application/A/Finanzas.app/Finanzas" % UDID,
                          900, cpu_app, minutos, ppid=101),
                     proc(500, "launchd_sim /Users/x/Library/Developer/CoreSimulator/Devices/OTRO/data/var/run/launchd_bootstrap.plist", 999),
                     *extra)

    def test_apaga_el_que_nadie_usa(self):
        acciones = v.regla_simulador(self.procesos(), self.SIMS, {}, cfg(), AHORA)
        self.assertEqual(len(acciones), 1)
        self.assertEqual((acciones[0]["tipo"], acciones[0]["udid"], acciones[0]["mem_mb"]), ("apagar_simulador", UDID, 1220))

    def test_no_apaga_con_pruebas_en_curso(self):
        for comando in ("/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -scheme Finanzas",
                        "/Users/x/Library/Developer/CoreSimulator/Devices/U/data/Containers/Bundle/Application/B/FinanzasUITests-Runner.app/FinanzasUITests-Runner",
                        "/Applications/Xcode.app/Contents/Developer/Platforms/iPhoneSimulator.platform/Developer/Library/Xcode/Agents/xctest -XCTest All"):
            self.assertEqual(v.regla_simulador(self.procesos(extra=[proc(900, comando)]), self.SIMS, {}, cfg(), AHORA), [], comando)

    def test_no_apaga_si_se_miro_hace_poco(self):
        estado = {"ultimo_frente": {"com.apple.iphonesimulator": AHORA - 5 * 60}}
        self.assertEqual(v.regla_simulador(self.procesos(), self.SIMS, estado, cfg(), AHORA), [])
        estado = {"ultimo_frente": {"com.apple.iphonesimulator": AHORA - 40 * 60}}
        self.assertEqual(len(v.regla_simulador(self.procesos(), self.SIMS, estado, cfg(), AHORA)), 1)

    def test_no_apaga_en_la_pausa_entre_dos_corridas_de_pruebas(self):
        self.assertEqual(v.regla_simulador(self.procesos(), self.SIMS, {"ultima_prueba_ios": AHORA - 6 * 60}, cfg(), AHORA), [])
        self.assertEqual(len(v.regla_simulador(self.procesos(), self.SIMS, {"ultima_prueba_ios": AHORA - 20 * 60}, cfg(), AHORA)), 1)

    def test_no_apaga_el_ocupado_ni_el_recien_encendido(self):
        self.assertEqual(v.regla_simulador(self.procesos(cpu_app=40.0), self.SIMS, {}, cfg(), AHORA), [])
        self.assertEqual(v.regla_simulador(self.procesos(minutos=6), self.SIMS, {}, cfg(), AHORA), [])

    # --- Pedido del usuario el 2026-12-07: «haz que Aligera apague sola los simuladores sin uso».

    def test_dice_en_que_simulador_corren_las_pruebas(self):
        runner = "/Users/x/Library/Developer/CoreSimulator/Devices/%s/data/Containers/Bundle/Application/B/FinanzasUITests-Runner.app/FinanzasUITests-Runner" % OTRO_UDID
        destino = "/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -scheme Finanzas -destination platform=iOS Simulator,id=%s" % UDID.lower()
        self.assertEqual(v.simuladores_con_pruebas([runner]), ({OTRO_UDID}, False))
        self.assertEqual(v.simuladores_con_pruebas([destino]), ({UDID}, False))
        self.assertEqual(v.simuladores_con_pruebas(["/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -scheme Finanzas"]), (set(), True))
        self.assertEqual(v.simuladores_con_pruebas(["/usr/bin/python3 server.py"]), (set(), False))

    def test_las_pruebas_en_otro_simulador_no_protegen_a_este(self):
        runner = "/Users/x/Library/Developer/CoreSimulator/Devices/%s/data/Containers/Bundle/Application/B/FinanzasUITests-Runner.app/FinanzasUITests-Runner" % OTRO_UDID
        destino = "/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -destination platform=iOS Simulator,id=%s" % OTRO_UDID
        acciones = v.regla_simulador(self.procesos(extra=[proc(900, runner), proc(901, destino)]), self.SIMS, {}, cfg(), AHORA)
        self.assertEqual([a["udid"] for a in acciones], [UDID])

    def test_las_pruebas_en_este_simulador_lo_protegen(self):
        destino = "/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -destination platform=iOS Simulator,id=%s" % UDID
        self.assertEqual(v.regla_simulador(self.procesos(extra=[proc(900, destino)]), self.SIMS, {}, cfg(), AHORA), [])
        # y unas pruebas suyas de hace poco también (la pausa entre dos corridas)
        estado = {"sim_ultima_prueba": {UDID: AHORA - 5 * 60}}
        self.assertEqual(v.regla_simulador(self.procesos(), self.SIMS, estado, cfg(), AHORA), [])

    def test_cuenta_el_tiempo_sin_uso_no_el_tiempo_encendido(self):
        estado = {"sim_ultimo_uso": {UDID: AHORA - 10 * 60}}   # encendido hace 90 min, pero usado hace 10
        self.assertEqual(v.regla_simulador(self.procesos(), self.SIMS, estado, cfg(), AHORA), [])
        estado = {"sim_ultimo_uso": {UDID: AHORA - 20 * 60}}
        acciones = v.regla_simulador(self.procesos(), self.SIMS, estado, cfg(), AHORA)
        self.assertEqual(len(acciones), 1)
        self.assertIn("sin usar desde hace 20 min", acciones[0]["motivo"])

    def test_sin_falta_de_memoria_espera_mas(self):
        reciente = {"sim_ultimo_uso": {UDID: AHORA - 20 * 60}}
        viejo = {"sim_ultimo_uso": {UDID: AHORA - 35 * 60}}
        self.assertEqual(v.regla_simulador(self.procesos(), self.SIMS, reciente, cfg(), AHORA, presion=False), [])
        self.assertEqual(len(v.regla_simulador(self.procesos(), self.SIMS, viejo, cfg(), AHORA, presion=False)), 1)
        self.assertEqual(v.regla_simulador(self.procesos(), self.SIMS, viejo, cfg(simulador_sin_presion=False), AHORA, presion=False), [])

    def test_anota_cuando_se_usa_cada_simulador(self):
        estado = {}
        v.registrar_uso_simuladores(self.procesos(), self.SIMS, estado, cfg(), AHORA - 600, False, set())
        self.assertEqual(estado["sim_ultimo_uso"], {UDID: AHORA - 600})        # visto por primera vez
        v.registrar_uso_simuladores(self.procesos(), self.SIMS, estado, cfg(), AHORA, False, set())
        self.assertEqual(estado["sim_ultimo_uso"], {UDID: AHORA - 600})        # quieto: no cuenta como uso
        v.registrar_uso_simuladores(self.procesos(cpu_app=40.0), self.SIMS, estado, cfg(), AHORA, False, set())
        self.assertEqual(estado["sim_ultimo_uso"], {UDID: AHORA})              # trabajando
        v.registrar_uso_simuladores(self.procesos(), self.SIMS, estado, cfg(), AHORA + 60, True, set())
        self.assertEqual(estado["sim_ultimo_uso"], {UDID: AHORA + 60})         # Simulador al frente
        v.registrar_uso_simuladores(self.procesos(), self.SIMS, estado, cfg(), AHORA + 120, False, {UDID})
        self.assertEqual(estado["sim_ultima_prueba"], {UDID: AHORA + 120})     # con pruebas
        v.registrar_uso_simuladores(self.procesos(), [], estado, cfg(), AHORA + 180, False, set())
        self.assertEqual((estado["sim_ultimo_uso"], estado["sim_ultima_prueba"]), ({}, {}))  # ya apagado

    def test_ps_ligero(self):
        texto = ("  100     1    01:30:00   0,4  20480 0:01.90 launchd_sim /x/Devices/%s/data/var/run/launchd_bootstrap.plist\n" % UDID
                 + "  101   100       12:00  12.5 102400 0:00.50 /x/Finanzas.app/Finanzas -arg\n")
        procesos = v.interpretar_ps_ligero(texto)
        self.assertEqual((procesos[100]["minutos"], procesos[100]["cpu"], procesos[100]["mem_mb"]), (90, 0.4, 20.0))
        self.assertEqual((procesos[101]["comando"], procesos[101]["cpu"]), ("/x/Finanzas.app/Finanzas -arg", 12.5))


# ---------------------------------------------------------------- candidatos

class Candidatos(unittest.TestCase):
    def escena(self):
        procesos = tabla(
            proc(10, "/Applications/Notion.app/Contents/MacOS/Notion", 400, 0.2, 300),
            proc(11, "/Applications/Notion.app/Contents/Frameworks/Notion Helper (Renderer).app/Contents/MacOS/Notion Helper (Renderer) --type=renderer", 500, 0.3, 300, ppid=10),
            proc(20, "/Applications/Safari.app/Contents/MacOS/Safari", 2000, 5.0),
            proc(30, "/Applications/Claude.app/Contents/MacOS/Claude", 1500, 2.0),
            proc(31, "/Users/x/Library/Application Support/Claude/claude-code/2.1/claude.app/Contents/MacOS/claude --resume", 340),
            proc(40, "/Applications/Xcode.app/Contents/MacOS/Xcode", 1200),
            proc(50, "/Applications/Notas.app/Contents/MacOS/Notas", 80),
            dict(proc(60, "node /Users/x/Documents/Proyecto Secreto/server.js --token abc123", 450, 1.0, 600),
                 guion="server.js"),
            proc(70, "/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer -daemon", 900),
            proc(80, LAUNCHD_SIM, 20), proc(81, "/algo/RuntimeRoot/usr/libexec/backboardd", 800, ppid=80),
            proc(90, JBR + " -jar huerfano.jar", 700, 0.0, 50),
        )
        apps = [app("Notion", "notion.id", 10), app("Safari", "com.apple.Safari", 20, al_frente=True),
                app("Claude", "com.anthropic.claudefordesktop", 30), app("Xcode", "com.apple.dt.Xcode", 40),
                app("Notas", "com.apple.Notes", 50), app("Agente", "x.agente", 51, tipo="UIElement")]
        estado = {"ultimo_frente": {"notion.id": AHORA - 95 * 60}, "visto_desde": {"com.apple.dt.Xcode": AHORA - 20 * 60}}
        return procesos, apps, estado

    def test_elige_lo_grande_y_no_protegido(self):
        procesos, apps, estado = self.escena()
        c = v.armar_candidatos(procesos, apps, estado, cfg(), AHORA)
        self.assertEqual([(x["id"], x["nombre"], x["tipo"], x["memoria_mb"]) for x in c],
                         [("c1", "Xcode", "app", 1200), ("c2", "Notion", "app", 900),
                          ("c3", "java", "proceso", 700), ("c4", "node server.js", "proceso", 450)])
        notion = c[1]
        self.assertEqual((notion["minutos_sin_usar"], notion["minutos_abierta"], notion["cpu_pct"]), (95, 300, 0.5))
        self.assertEqual(c[0]["minutos_sin_usar"], 20)   # nunca al frente: cuenta desde que se la vio
        self.assertIsNone(c[2]["minutos_sin_usar"])

    def test_tope_de_candidatos(self):
        procesos, apps, estado = self.escena()
        c = v.armar_candidatos(procesos, apps, estado, cfg(claude={"max_candidatos": 2}), AHORA)
        self.assertEqual([x["id"] for x in c], ["c1", "c2"])

    def test_a_la_api_solo_van_nombres_y_numeros(self):
        procesos, apps, estado = self.escena()
        c = v.armar_candidatos(procesos, apps, estado, cfg(), AHORA)
        cliente = ClienteFalso()
        v.consultar_claude(cliente, cfg(), c, v.contexto_para_claude(procesos, apps, MEM_MAL, 3))
        enviado = json.dumps(cliente.pedidos[0][1], ensure_ascii=False)
        for secreto in ("/Users", "Proyecto Secreto", "abc123", "--token", "notion.id", '"pid"'):
            self.assertNotIn(secreto, enviado)
        cuerpo = json.loads(cliente.pedidos[0][1]["messages"][0]["content"])
        self.assertEqual(cuerpo["estado"]["chats_de_claude_code_abiertos"], 1)
        self.assertEqual(cuerpo["estado"]["memoria_de_esos_chats_mb"], 340)
        self.assertEqual(cuerpo["estado"]["app_al_frente"], "Safari")
        self.assertEqual(sorted(cuerpo["candidatos"][0]), sorted(reglas.VISIBLES))
        self.assertTrue({"pid", "bundle"}.isdisjoint(reglas.VISIBLES))


# ------------------------------------------------------------- protecciones

class Protecciones(unittest.TestCase):
    def cands(self):
        base = {"cpu_pct": 0.1, "minutos_abierta": 500}
        return [
            dict(base, id="c1", tipo="app", nombre="Notion", bundle="notion.id", pid=10, memoria_mb=900, minutos_sin_usar=95),
            dict(base, id="c2", tipo="app", nombre="Figma", bundle="figma.id", pid=11, memoria_mb=800, minutos_sin_usar=8),
            dict(base, id="c3", tipo="app", nombre="Xcode", bundle="com.apple.dt.Xcode", pid=12, memoria_mb=1200, minutos_sin_usar=300),
            dict(base, id="c4", tipo="proceso", nombre="node server.js", bundle=None, pid=13, memoria_mb=450, minutos_sin_usar=None),
            dict(base, id="c5", tipo="app", nombre="Energiza", bundle="de.appgineers.energiza", pid=14, memoria_mb=400, minutos_sin_usar=900),
            dict(base, id="c6", tipo="app", nombre="Slack", bundle="slack.id", pid=15, memoria_mb=600, minutos_sin_usar=200),
        ]

    def tipos(self, decisiones, **cambios):
        return [(a["nombre"], a["tipo"]) for a in v.filtrar_decisiones(decisiones, self.cands(), cfg(**cambios))]

    def test_cierra_solo_apps_que_llevan_rato_sin_usarse(self):
        todas = [decision("c%d" % i, "cerrar") for i in range(1, 7)]
        self.assertEqual(self.tipos(todas), [
            ("Notion", "cerrar_app"),        # app, 95 min sin usar
            ("Figma", "avisar"),             # usada hace 8 min
            ("Xcode", "avisar"),             # lista «solo_avisar»
            ("node server.js", "avisar"),    # proceso de fondo
            ("Slack", "cerrar_app"),         # Energiza (nunca_tocar) ni aparece
        ])

    def test_ignora_ids_inventados_repetidos_y_acciones_raras(self):
        decisiones = [decision("c99", "cerrar"), decision("c1", "cerrar"), decision("c1", "avisar"),
                      decision("c6", "formatear"), decision("c2", "dejar"), "texto suelto", {"id": "c4"}]
        self.assertEqual(self.tipos(decisiones), [("Notion", "cerrar_app")])

    def test_interruptor_de_cierre(self):
        self.assertEqual(self.tipos([decision("c1", "cerrar")], apps={"cerrar": False}), [("Notion", "avisar")])


# ------------------------------------------------------------------ consulta

class Consulta(unittest.TestCase):
    CANDS = [{"id": "c1", "tipo": "app", "nombre": "Notion", "bundle": "notion.id", "pid": 10,
              "memoria_mb": 900, "cpu_pct": 0.1, "minutos_sin_usar": 95, "minutos_abierta": 300}]

    def test_pedido_bien_formado(self):
        cliente = ClienteFalso({"decisiones": [decision("c1", "cerrar", "Lleva hora y media sin usarse")], "resumen": "Cerrar Notion"})
        r = v.consultar_claude(cliente, cfg(), self.CANDS, {"memoria_disponible_pct": 12})
        via, kw = cliente.pedidos[0]
        self.assertEqual(via, "beta")
        self.assertEqual(kw["model"], "claude-opus-5-5")
        self.assertEqual(kw["betas"], ["server-side-fallback-2026-07-01"])
        self.assertEqual(kw["fallbacks"], "default")
        self.assertEqual(kw["output_config"]["effort"], "low")
        self.assertEqual(kw["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("thinking", kw)
        self.assertNotIn("temperature", kw)
        self.assertEqual(r["decisiones"][0]["accion"], "cerrar")
        self.assertEqual(r["uso"], {"entrada": 900, "salida": 200, "modelo": "claude-opus-5-5"})

    def test_esquema_estricto(self):
        def revisar(nodo):
            if nodo.get("type") == "object":
                self.assertIs(nodo["additionalProperties"], False)
                self.assertEqual(sorted(nodo["required"]), sorted(nodo["properties"]))
                for hijo in nodo["properties"].values():
                    revisar(hijo)
            if nodo.get("type") == "array":
                revisar(nodo["items"])
        revisar(v.ESQUEMA_RESPUESTA)

    def test_haiku_va_sin_respaldo(self):
        cliente = ClienteFalso()
        v.consultar_claude(cliente, cfg(claude={"modelo": "claude-haiku-5-5"}), self.CANDS, {})
        via, kw = cliente.pedidos[0]
        self.assertEqual(via, "estable")
        self.assertNotIn("fallbacks", kw)
        self.assertNotIn("betas", kw)

    def test_respuestas_que_no_sirven(self):
        for cliente, esperado in ((ClienteFalso(stop_reason="refusal"), "declinó"),
                                  (ClienteFalso(stop_reason="max_tokens"), "cortada"),
                                  (ClienteFalso(texto="no soy json"), "JSON"),
                                  (ClienteFalso(error=TypeError("Could not resolve authentication method.")), "iniciar sesión")):
            with self.assertRaises(v.ConsultaFallida) as ctx:
                v.consultar_claude(cliente, cfg(), self.CANDS, {})
            self.assertIn(esperado, str(ctx.exception))

    def test_un_error_de_programa_no_se_esconde(self):
        with self.assertRaises(TypeError):
            v.consultar_claude(ClienteFalso(error=TypeError("otra cosa")), cfg(), self.CANDS, {})


# --------------------------------------------------------------------- ciclo

class Ciclo(unittest.TestCase):
    def escena(self, memorias, con_gradle=True):
        procesos = tabla(proc(10, "/Applications/Notion.app/Contents/MacOS/Notion", 900, 0.1, 300),
                         proc(20, "/Applications/Safari.app/Contents/MacOS/Safari", 2000, 5.0),
                         *([proc(1, GRADLE, 1800, 0.1, 45)] if con_gradle else []))
        apps = [app("Notion", "notion.id", 10), app("Safari", "com.apple.Safari", 20, al_frente=True)]
        estado = {"ultimo_frente": {"notion.id": AHORA - 95 * 60}, "uso": uso({"notion.id": 70})}
        return SistemaFalso(memorias, procesos, apps), estado

    def de_claude(self, accion="cerrar", **mas):
        return ClienteFalso(dict({"decisiones": [decision("c1", accion, "Lleva 95 min sin usarse")],
                                  "resumen": "Notion sobra", "regla_sugerida": ""}, **mas))

    def nunca(self):
        self.fail("no debía consultar a Claude")

    def test_sin_presion_no_mira_procesos_ni_consulta(self):
        sis, estado = self.escena([MEM_BIEN])
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.llamadas, [])
        self.assertFalse(informe["revisado"])
        self.assertEqual(estado["ultimo_frente"]["com.apple.Safari"], AHORA)   # pero sí anota el frente
        self.assertEqual(estado["ultimo_frente"]["notion.id"], AHORA - 95 * 60)

    def test_sin_presion_apaga_el_simulador_que_lleva_rato_sin_uso(self):
        sims = [{"udid": UDID, "nombre": "iPad Air"}]
        procesos = tabla(proc(100, LAUNCHD_SIM, 20, 0.0, 90),
                         proc(102, "/Users/x/Library/Developer/CoreSimulator/Devices/%s/data/Containers/Bundle/Application/A/P.app/P" % UDID, 900, 0.1, 90, ppid=100))
        sis = SistemaFalso([MEM_BIEN], procesos, [], sims)
        estado = {"sim_ultimo_uso": {UDID: AHORA - 40 * 60}}
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.hizo("apagar_simulador"), [("apagar_simulador", UDID)])
        self.assertTrue(informe["revisado"])
        self.assertNotIn(("procesos",), sis.llamadas)   # sin presión no se pagan las dos muestras de top
        # usado hace 10 minutos: lo deja
        sis = SistemaFalso([MEM_BIEN], procesos, [], sims)
        informe = v.ciclo(sis, cfg(), {"sim_ultimo_uso": {UDID: AHORA - 10 * 60}}, crear=self.nunca)
        self.assertEqual(sis.hizo("apagar_simulador"), [])
        self.assertFalse(informe["revisado"])
        # en pausa: tampoco
        sis = SistemaFalso([MEM_BIEN], procesos, [], sims)
        v.ciclo(sis, cfg(), {"sim_ultimo_uso": {UDID: AHORA - 40 * 60}, "pausado_hasta": AHORA + 60}, crear=self.nunca)
        self.assertEqual(sis.hizo("apagar_simulador"), [])

    def test_cada_revision_anota_si_hay_pruebas_o_compilacion(self):
        sis, estado = self.escena([MEM_BIEN])
        sis.actividad = {"pruebas_ios": True, "gradle": False}
        v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(estado["ultima_prueba_ios"], AHORA)
        self.assertNotIn("ultima_compilacion_gradle", estado)

    def test_con_compilacion_en_curso_no_detiene_gradle(self):
        sis, estado = self.escena([MEM_MAL])
        sis.actividad = {"pruebas_ios": False, "gradle": True}
        v.ciclo(sis, cfg(claude={"activo": False}), estado, crear=self.nunca)
        self.assertEqual(sis.hizo("terminar_pid"), [])

    def test_con_presion_y_cliente_gradle_9_en_procesos_no_detiene_el_daemon(self):
        procesos = tabla(proc(1, DAEMON_GRADLE_9, 1800, 0.1, 45), proc(9, CLIENTE_GRADLE_9))
        sis, estado = SistemaFalso([MEM_MAL], procesos), {}
        informe = v.ciclo(sis, cfg(claude={"activo": False}), estado, crear=self.nunca)
        self.assertTrue(informe["revisado"])
        self.assertEqual(estado["ultima_compilacion_gradle"], AHORA)
        self.assertEqual(sis.hizo("terminar_pid"), [])

    def test_si_las_reglas_alcanzan_no_consulta(self):
        sis, estado = self.escena([MEM_MAL, MEM_BIEN])
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.hizo("terminar_pid"), [("terminar_pid", 1)])
        self.assertEqual(sis.hizo("cerrar_app"), [])
        self.assertEqual(informe["memoria_despues_de_reglas"], MEM_BIEN)

    def test_si_no_alcanzan_las_reglas_cierran_la_app_sin_clave_ni_claude(self):
        sis, estado = self.escena([MEM_MAL, MEM_MAL])
        informe = v.ciclo(sis, cfg(claude={"activo": False}), estado, crear=self.nunca)
        self.assertEqual(sis.hizo("terminar_pid"), [("terminar_pid", 1)])
        self.assertEqual(sis.hizo("cerrar_app"), [("cerrar_app", 10)])
        v.informar(sis, cfg(), informe, estado)
        self.assertEqual(len(sis.avisos), 1)
        self.assertIn("2700 MB", sis.avisos[0][0])
        self.assertIn("[regla] Cerré Notion (900 MB): Estuviste 70 min en la Mac sin usarla.", sis.notas)
        self.assertEqual(estado["cerradas"]["notion.id"]["cuando"], AHORA)
        self.assertEqual([r["tipo"] for r in sis.diario], ["cierre", "revision"])
        self.assertIsNone(sis.diario[-1]["claude"])

    def test_claude_solo_se_anota_y_no_cambia_lo_que_hacen_las_reglas(self):
        for accion, coincide, espera in (("cerrar", True, 120), ("dejar", False, 30), ("avisar", False, 30)):
            with self.subTest(claude=accion):
                sis, estado = self.escena([MEM_MAL], con_gradle=False)
                cliente = self.de_claude(accion, regla_sugerida="Cerrar a la hora")
                informe = v.ciclo(sis, cfg(), estado, crear=lambda: cliente)
                self.assertEqual(len(cliente.pedidos), 1)
                self.assertEqual(sis.hizo("cerrar_app"), [("cerrar_app", 10)])
                self.assertEqual(informe["avisos"], [])
                self.assertEqual((estado["ultima_consulta"], estado["espera_consulta_min"]), (AHORA, espera))
                anotado = sis.diario[-1]["claude"]
                self.assertEqual(anotado["regla_sugerida"], "Cerrar a la hora")
                self.assertEqual(anotado["diferencias"], [] if coincide else [
                    {"nombre": "Notion", "regla": "sin_uso", "reglas": "cerrar", "claude": accion,
                     "motivo": "Lleva 95 min sin usarse"}])
                v.informar(sis, cfg(), informe, estado)
                linea, = [n for n in sis.notas if n.startswith("Consulta a Claude (claude-opus-5-5, 900 tokens")]
                self.assertIn("coincide con las reglas" if coincide else
                              "no coincide en Notion (reglas: cerrar, Claude: %s)" % accion, linea)

    def test_claude_no_puede_cerrar_lo_que_las_reglas_dejan(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        estado["uso"] = uso({"notion.id": 45})
        informe = v.ciclo(sis, cfg(), estado, crear=lambda: self.de_claude("cerrar"))
        self.assertEqual(sis.hizo("cerrar_app"), [])
        self.assertEqual((informe["acciones"], informe["avisos"]), ([], []))
        self.assertEqual(informe["consulta"]["diferencias"][0]["regla"], "uso_reciente")

    def test_respeta_la_espera_entre_consultas(self):
        for hace, espera, pedidos in ((10, None, 0), (31, None, 1), (31, 120, 0), (121, 120, 1)):
            with self.subTest(hace=hace, espera=espera):
                sis, estado = self.escena([MEM_MAL], con_gradle=False)
                estado["ultima_consulta"] = AHORA - hace * 60
                if espera:
                    estado["espera_consulta_min"] = espera
                cliente = self.de_claude()
                v.ciclo(sis, cfg(), estado, crear=lambda: cliente)
                self.assertEqual(len(cliente.pedidos), pedidos)

    def test_lo_que_esta_claro_no_gasta_una_consulta(self):
        # Como casi todas las del 7 al 15 de diciembre: unas pruebas de Xcode en marcha y una app recién usada.
        procesos = tabla(proc(60, "/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test", 11264, 12.0, 180),
                         proc(10, "/Applications/Notion.app/Contents/MacOS/Notion", 900, 0.1, 300))
        sis = SistemaFalso([MEM_MAL], procesos, [app("Notion", "notion.id", 10)])
        estado = {"uso": uso({"notion.id": 4}, activo={"60": AHORA})}
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual([d["regla"] for d in informe["juicio"]], ["proceso_trabajando", "uso_reciente"])
        self.assertEqual((informe["acciones"], informe["avisos"]), ([], []))

    def test_revision_completa_como_mucho_cada_tanto(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        estado["ultima_revision"] = AHORA - 60
        v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.llamadas, [])

    def test_en_pausa_no_hace_nada(self):
        sis, estado = self.escena([MEM_MAL])
        estado["pausado_hasta"] = AHORA + 600
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.llamadas, [])
        self.assertEqual(informe["notas"], ["en pausa"])

    def test_simular_no_cierra_ni_cambia_nada_ni_gasta_api(self):
        sis, estado = self.escena([MEM_MAL])
        antes = copy.deepcopy(estado["uso"])
        informe = v.ciclo(sis, cfg(), estado, simular=True, forzar=True, crear=self.nunca)
        self.assertEqual(sis.llamadas, [("procesos",)])
        self.assertEqual([a["tipo"] for a in informe["acciones"]], ["terminar_pid", "cerrar_app"])
        self.assertEqual((sis.diario, estado["uso"]), ([], antes))
        for clave in ("ultima_consulta", "ultima_revision", "espera_consulta_min", "cerradas", "aprendido", "ultima_firma"):
            self.assertNotIn(clave, estado)

    def test_liberar_ahora_no_espera_a_claude(self):
        sis, estado = self.escena([MEM_MAL])
        v.ciclo(sis, cfg(), estado, forzar=True, crear=self.nunca)
        self.assertEqual(sis.hizo("cerrar_app"), [("cerrar_app", 10)])

    def test_un_simulacro_compara_con_claude_solo_si_se_le_pide(self):
        sis, estado = self.escena([MEM_MAL])
        estado["ultima_consulta"] = AHORA - 60   # a pedido no espera
        cliente = self.de_claude()
        informe = v.ciclo(sis, cfg(), estado, simular=True, forzar=True, consultar=True, crear=lambda: cliente)
        self.assertEqual(len(cliente.pedidos), 1)
        self.assertEqual(informe["consulta"]["diferencias"], [])
        self.assertEqual((sis.diario, estado["ultima_consulta"]), ([], AHORA - 60))

    def test_si_falla_la_consulta_las_reglas_ya_actuaron(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)

        def sin_sesion():
            raise v.ConsultaFallida("falta iniciar sesión en la API de Claude (ant auth login)")
        informe = v.ciclo(sis, cfg(), estado, crear=sin_sesion)
        self.assertEqual(sis.hizo("cerrar_app"), [("cerrar_app", 10)])
        self.assertEqual(sis.diario[-1]["tipo"], "revision")
        v.informar(sis, cfg(), informe, estado)
        self.assertTrue(any("fallida: falta iniciar sesión" in n for n in sis.notas))

    def test_con_el_cierre_apagado_solo_avisa_y_no_lo_repite_enseguida(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        ajustes = cfg(claude={"activo": False}, apps={"cerrar": False})
        informe = v.ciclo(sis, ajustes, estado)
        self.assertEqual([a["nombre"] for a in informe["avisos"]], ["Notion"])
        v.informar(sis, ajustes, informe, estado)
        self.assertIn("Notion ocupa 900 MB", sis.avisos[0][0])
        self.assertTrue(sis.notas[0].startswith("[regla] Aviso: Notion (900 MB)"))
        for hace, veces in ((1, 0), (3.9, 0), (4.1, 1)):
            estado["ultima_revision"] = 0
            estado["ultimo_aviso"]["notion.id"] = AHORA - hace * 3600
            self.assertEqual(len(v.ciclo(sis, ajustes, estado)["avisos"]), veces, hace)

    def test_sin_nadie_delante_no_avisa_pero_liberar_si(self):
        ajustes = cfg(claude={"activo": False}, apps={"cerrar": False})
        for ausente, forzar, veces in ((9, False, 1), (10, False, 0), (600, False, 0), (600, True, 1), (None, False, 1)):
            with self.subTest(ausente=ausente, forzar=forzar):
                sis, estado = self.escena([MEM_MAL], con_gradle=False)
                sis.ausente_min = ausente
                self.assertEqual(len(v.ciclo(sis, ajustes, estado, forzar=forzar)["avisos"]), veces)
                self.assertEqual("notion.id" in estado["ultimo_aviso"], bool(veces))

    def test_app_que_no_se_cierra_se_avisa_y_no_se_insiste(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        sis.cierre_funciona = False
        informe = v.ciclo(sis, cfg(claude={"activo": False}), estado)
        v.informar(sis, cfg(), informe, estado)
        self.assertEqual([t for t, _ in sis.avisos], ["Aligera: Notion sigue abierto"])
        self.assertNotIn("cerradas", {k for k, val in estado.items() if val})
        estado["ultima_revision"] = 0
        informe = v.ciclo(sis, cfg(claude={"activo": False}), estado)
        self.assertEqual(len(sis.hizo("cerrar_app")), 1)
        self.assertEqual(informe["juicio"][0]["regla"], "aprendida")
        estado["aprendido"]["notion.id"]["hasta"] = AHORA   # pasó un día
        estado["ultima_revision"] = 0
        v.ciclo(sis, cfg(claude={"activo": False}), estado)
        self.assertEqual(len(sis.hizo("cerrar_app")), 2)

    def test_reglas_de_apps_apagadas(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        informe = v.ciclo(sis, cfg(reglas={"apps": False}), estado, crear=self.nunca)
        self.assertEqual((sis.hizo("cerrar_app"), informe["avisos"], informe["juicio"], sis.diario), ([], [], [], []))

    def test_la_misma_situacion_va_una_sola_vez_al_diario(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        estado["uso"] = uso({"notion.id": 4})
        for _ in range(3):
            estado["ultima_revision"] = 0
            v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual([r["tipo"] for r in sis.diario], ["revision"])
        self.assertNotIn("pid", json.dumps(sis.diario))
        estado["ultima_revision"] = 0            # con otros ajustes es otra situación
        v.ciclo(sis, cfg(apps={"minutos_presente": 90}), estado, crear=self.nunca)
        self.assertEqual(len({r["con"] for r in sis.diario}), 2)
        self.assertNotIn("/Applications", json.dumps(sis.diario))

    def test_registro_de_presion_sin_nada_que_hacer_no_se_repite(self):
        sis = SistemaFalso([MEM_MAL], tabla(proc(20, "/Applications/Safari.app/Contents/MacOS/Safari", 2000)),
                           [app("Safari", "com.apple.Safari", 20, al_frente=True)])
        estado = {}
        for _ in range(2):
            estado["ultima_revision"] = 0
            v.informar(sis, cfg(), v.ciclo(sis, cfg(), estado, crear=self.nunca), estado)
        self.assertEqual(len(sis.notas), 1)
        self.assertEqual(sis.avisos, [])


class Panel(unittest.TestCase):
    def test_tamanos_y_duraciones(self):
        self.assertEqual((v.tam(850), v.tam(1843), v.tam(8387)), ("850 MB", "1,8 GB", "8,2 GB"))
        self.assertEqual((v.duracion(45), v.duracion(180)), ("45 min", "3 h"))

    def test_lo_que_ocupa_en_palabras_de_persona(self):
        procesos = tabla(
            proc(10, "/Applications/Notion.app/Contents/MacOS/Notion", 900),
            proc(20, "/Applications/Safari.app/Contents/MacOS/Safari", 2000),
            proc(30, "/Applications/Claude.app/Contents/MacOS/Claude", 1500),
            proc(31, "/Users/x/Library/Application Support/Claude/claude-code/2.1/claude.app/Contents/MacOS/claude --resume", 340),
            proc(32, "/Users/x/Library/Application Support/Claude/claude-code/2.1/claude.app/Contents/MacOS/claude --resume", 300),
            proc(60, "servidor ClientePrivado contrato.pdf", 8387, ejecutable=QEMU_ANDROID),
            proc(80, LAUNCHD_SIM, 20), proc(81, "/algo/RuntimeRoot/usr/libexec/backboardd", 800, ppid=80),
            proc(1, GRADLE, 1800), proc(2, KOTLIN, 900),
            proc(70, "/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer -daemon", 900),
            proc(90, "/usr/local/bin/pequeno", 40),
        )
        apps = [app("Notion", "notion.id", 10), app("Safari", "com.apple.Safari", 20, al_frente=True),
                app("Claude", "com.anthropic.claudefordesktop", 30)]
        estado = {"ultimo_frente": {"notion.id": AHORA - 95 * 60}}
        emus = v.emuladores_android(SistemaFalso([MEM_BIEN], procesos), procesos)
        filas = v.lo_que_ocupa(procesos, apps, estado, cfg(), AHORA, cuantos=10, emuladores=emus)
        self.assertEqual(filas[0]["pct"], 47)   # 8387 de los 17 687 MB que piden todos
        self.assertEqual([(f["nombre"], f["mb"], f["nota"]) for f in filas], [
            ("Emulador de Android", 8387, "uso sin medir"),
            ("Ayudantes de Gradle", 2700, "en segundo plano"),
            ("Safari", 2000, "la estás usando"),
            ("Claude", 1500, "protegida"),
            ("Notion", 900, "sin usar hace 2 h"),
            ("Simulador de iOS", 820, "en uso"),
            ("Chats de Claude Code", 640, "2 abiertos"),
        ])
        self.assertEqual(len(v.lo_que_ocupa(procesos, apps, estado, cfg(), AHORA, cuantos=3)), 3)

    XCODEBUILD = ("/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -onlyUsePackageVersionsFromResolvedFile"
                  " -project Finanzas.xcodeproj -scheme Finanzas -destination platform=iOS Simulator,id=%s" % UDID)

    def test_dice_de_que_proyecto_es_un_simulador(self):
        dentro = "/Users/x/Library/Developer/CoreSimulator/Devices/%s/data/Containers/Bundle/Application/AB12/%s.app/%s"
        self.assertEqual(v.proyecto_de_simulador(tabla(proc(1, self.XCODEBUILD)), UDID), "Finanzas")
        self.assertIsNone(v.proyecto_de_simulador(tabla(proc(1, self.XCODEBUILD)), OTRO_UDID))
        con_espacios = "/x/xcodebuild test -workspace /Users/x/Mi App/Mi App.xcworkspace -destination id=%s" % UDID
        self.assertEqual(v.proyecto_de_simulador(tabla(proc(1, con_espacios)), UDID), "Mi App")
        solo_esquema = "/x/xcodebuild test -scheme Pianissimo -destination id=%s" % UDID
        self.assertEqual(v.proyecto_de_simulador(tabla(proc(1, solo_esquema)), UDID), "Pianissimo")
        # Sin pruebas: la app abierta dentro del simulador (no la que corre las pruebas).
        apps = tabla(proc(2, dentro % (OTRO_UDID, "Pianissimo", "Pianissimo"), 250),
                     proc(3, dentro % (OTRO_UDID, "PianissimoUITests-Runner", "PianissimoUITests-Runner"), 400))
        self.assertEqual(v.proyecto_de_simulador(apps, OTRO_UDID), "Pianissimo")
        self.assertIsNone(v.proyecto_de_simulador(apps, UDID))

    def test_una_fila_por_simulador_con_su_proyecto_y_lo_que_hace(self):
        otro_sim = LAUNCHD_SIM.replace(UDID, OTRO_UDID)
        procesos = tabla(
            proc(80, LAUNCHD_SIM, 20), proc(81, "/algo/RuntimeRoot/usr/libexec/backboardd", 3000, ppid=80),
            proc(90, otro_sim, 20), proc(91, "/algo/RuntimeRoot/usr/libexec/backboardd", 1500, ppid=90),
            proc(5, self.XCODEBUILD, 120),
        )
        estado = {"sim_info": {UDID: {"nombre": "Finanzas iPad Air 11 M"},
                               OTRO_UDID: {"nombre": "iPhone 17", "proyecto": "Pianissimo"}},
                  "sim_ultimo_uso": {UDID: AHORA, OTRO_UDID: AHORA - 12 * 60},
                  "sim_ultima_prueba": {OTRO_UDID: AHORA - 40 * 60}}
        filas = v.lo_que_ocupa(procesos, [], estado, cfg(), AHORA, cuantos=10)
        self.assertEqual([(f["nombre"], f["mb"], f["nota"]) for f in filas], [
            ("Simulador iPad Air 11 M", 3020, "Finanzas · pruebas en curso"),
            ("Simulador iPhone 17", 1520, "Pianissimo · sin usar hace 12 min"),
            ("Pruebas de Xcode", 120, "en curso"),
        ])
        self.assertIn("No se apaga mientras sigan", filas[0]["detalle"])
        self.assertEqual(filas[1]["detalle"], "Si nadie lo usa, Aligera lo apaga en unos 18 min.")
        # Con el apagado automático desactivado lo dice.
        sin_auto = v.lo_que_ocupa(procesos, [], estado, cfg(simulador_sin_presion=False), AHORA, cuantos=10)
        self.assertIn("desactivado", sin_auto[1]["detalle"])

    def test_recuerda_el_proyecto_de_un_simulador_al_terminar_las_pruebas(self):
        sims = [{"udid": UDID, "nombre": "Finanzas iPad Air 11 M"}]
        estado = {}
        con = tabla(proc(80, LAUNCHD_SIM, 20), proc(5, self.XCODEBUILD, 120))
        v.registrar_uso_simuladores(con, sims, estado, cfg(), AHORA, False, {UDID})
        self.assertEqual(estado["sim_info"], {UDID: {"nombre": "Finanzas iPad Air 11 M", "proyecto": "Finanzas"}})
        v.registrar_uso_simuladores(tabla(proc(80, LAUNCHD_SIM, 20)), sims, estado, cfg(), AHORA + 60, False, set())
        self.assertEqual(estado["sim_info"][UDID]["proyecto"], "Finanzas")
        v.registrar_uso_simuladores({}, [], estado, cfg(), AHORA + 120, False, set())
        self.assertEqual(estado["sim_info"], {})   # ya apagado

    def test_hechos_del_registro(self):
        registro = ("2026-12-07 19:29:33  Consulta a Claude fallida: falta iniciar sesión\n"
                    "línea rota\n"
                    "2026-12-07 19:40:00  [regla] Detuve Ayudante de Gradle (1800 MB): sin compilación\n"
                    "2026-12-07 19:41:00  [claude] Cerré Notion (900 MB): lleva 95 min sin usarse\n")
        hechos = v.hechos_del_registro(registro, cuantos=2)
        self.assertEqual([(h["origen"], h["texto"][:12]) for h in hechos], [("claude", "Cerré Notion"), ("regla", "Detuve Ayuda")])
        self.assertGreater(hechos[0]["cuando"], hechos[1]["cuando"])

    def test_resumen_de_una_liberacion(self):
        base = {"simulacion": False, "avisos": [], "consulta": None}
        gradle = {"tipo": "terminar_pid", "nombre": "Ayudante de Gradle", "mem_mb": 1800, "motivo": "inactivo", "hecho": True}
        notion = {"tipo": "cerrar_app", "nombre": "Notion", "mem_mb": 900, "motivo": "sin uso", "hecho": False}
        r = v.resumen_amigable(dict(base, acciones=[gradle, notion]))
        self.assertEqual(r["liberado_mb"], 1800)
        self.assertEqual([l["tipo"] for l in r["lineas"]], ["ok", "aviso"])
        self.assertEqual(r["lineas"][0]["texto"], "Detuve Ayudante de Gradle (1,8 GB)")
        r = v.resumen_amigable(dict(base, simulacion=True, acciones=[gradle]))
        self.assertEqual((r["liberado_mb"], r["lineas"][0]["texto"]), (0, "Detendría Ayudante de Gradle (1,8 GB): inactivo"))

    def test_el_resumen_dice_por_que_sigue_abierto_lo_mas_grande(self):
        candidatos = [{"id": "c%d" % i, "nombre": "App %d" % i, "memoria_mb": 2048 - i} for i in range(1, 6)]
        juicio = [{"id": c["id"], "accion": "dejar", "motivo": "La usaste hace poco."} for c in candidatos]
        juicio[1]["accion"] = "avisar"
        r = v.resumen_amigable({"simulacion": False, "avisos": [], "consulta": None, "acciones": [],
                                "candidatos": candidatos, "juicio": juicio})
        self.assertEqual([l["texto"] for l in r["lineas"][1:]],
                         ["Dejo App %d (2,0 GB). La usaste hace poco." % i for i in (1, 3, 4)])


class SenalesDeUso(unittest.TestCase):
    """Lo que el vigilante anota cada minuto y de lo que dependen las reglas de apps."""

    def setUp(self):
        self.estado = {}
        self.notion = app("Notion", "notion.id", 10)
        self.safari = app("Safari", "com.apple.Safari", 20)

    def minuto(self, t, frente="com.apple.Safari", quieto=0, cpu=0.0, apps=None, procesos=None, despierto=None, vista=None):
        apps = [dict(a, al_frente=a["bundle"] == frente) for a in (apps if apps is not None else [self.notion, self.safari])]
        if procesos is None:
            procesos = tabla(proc(10, "/Applications/Notion.app/Contents/MacOS/Notion", cpu=cpu),
                             proc(11, "/Applications/Notion.app/Contents/Frameworks/Ayudante.app/Contents/MacOS/Ayudante", cpu=cpu, ppid=10))
        return reglas.registrar_uso(self.estado, apps, procesos, quieto, AHORA + t * 60, cfg(), v.ruta_de_app,
                                    t * 60 if despierto is None else despierto, vista)

    def presente(self, bundle="notion.id", edad=10_000):
        return reglas.minutos_presente(self.estado, bundle, edad, self.estado.get("uso", {}).get("cuando", AHORA))

    def test_solo_cuenta_el_rato_en_que_la_persona_esta(self):
        for t in range(31):
            self.minuto(t)
        self.assertEqual(self.presente(), 30)
        for t in range(31, 300):             # se fue a dormir
            self.minuto(t, quieto=5 + t)
        self.assertEqual(self.presente(), 30)
        for t in range(300, 310):            # pantalla bloqueada, aunque mueva el ratón
            self.minuto(t, frente="com.apple.loginwindow", apps=[self.notion, app("loginwindow", "com.apple.loginwindow", 1)])
        self.assertEqual(self.presente(), 30)
        self.minuto(310, quieto=None)        # sin lectura no se supone que está
        self.assertEqual(self.presente(), 30)
        self.minuto(311)
        self.assertEqual(self.presente(), 31)

    def test_usarla_un_momento_pone_el_rato_a_cero(self):
        for t in range(50):
            self.minuto(t)
        self.minuto(50, frente="notion.id")
        self.assertEqual(self.presente(), 0)
        self.minuto(51)
        self.assertEqual(self.presente(), 1)

    def test_tenerla_a_la_vista_es_usarla(self):
        for t in range(120):
            self.minuto(t, vista={11, 20})       # la ventana puede ser de un ayudante
        self.assertEqual(self.presente(), 0)
        for t in range(120, 125):
            self.minuto(t, vista={20})           # tapada: el rato empieza aquí, no hace dos horas
        self.assertEqual(self.presente(), 5)

    def test_el_rato_no_pasa_de_la_edad_ni_se_inventa(self):
        for t in range(50):
            self.minuto(t)
        self.assertEqual(self.presente(edad=7), 7)
        self.assertIsNone(self.presente(edad=None))
        self.assertIsNone(self.presente("otra.id"))
        self.assertIsNone(reglas.minutos_presente({}, "notion.id", 50, AHORA))

    def test_la_mac_dormida_no_suma_ni_da_por_quieto(self):
        for t in range(40):
            self.minuto(t)
        quieta = lambda t: reglas.minutos_quieta(self.estado, "notion.id", 10_000, AHORA + t * 60)
        self.assertEqual(quieta(39), 39)
        self.minuto(500, despierto=40 * 60)      # 461 min de reloj, 1 despierta
        self.assertEqual((self.presente(), quieta(500)), (39, 0))
        self.minuto(20, despierto=41 * 60)       # el reloj fue hacia atrás
        self.assertEqual(self.presente(), 39)

    def test_si_el_vigilante_estuvo_parado_se_cuenta_desde_cero(self):
        for nombre, despierto in (("estuvo despierta", 220 * 60), ("se reinició", 30), ("no se sabe", None)):
            with self.subTest(nombre):
                self.estado = {}
                for t in range(40):
                    self.minuto(t)
                self.estado["uso"]["despierto"] = None if despierto is None else 39 * 60
                self.minuto(220, despierto=despierto if despierto is not None else 220 * 60)
                self.assertEqual(self.presente(), 0)

    def test_con_datos_viejos_no_se_decide(self):
        for t in range(90):
            self.minuto(t)
        for pasado, hay in ((0, True), (300, True), (301, False), (-60, False)):
            ahora = AHORA + 89 * 60 + pasado
            self.assertEqual(reglas.minutos_presente(self.estado, "notion.id", 10_000, ahora) is not None, hay, pasado)
            self.assertEqual(reglas.minutos_quieta(self.estado, "notion.id", 10_000, ahora) is not None, hay, pasado)

    def test_lo_que_anota_la_app_de_la_barra_ve_los_usos_cortos(self):
        for t in range(61):
            self.minuto(t)
        for hace, esperado in ((20, 0), (10 * 60, 10), (3 * 3600, 60)):
            with self.subTest(hace=hace):
                estado = json.loads(json.dumps(self.estado))
                reglas.sumar_frentes(estado, {"notion.id": AHORA + 3600 - hace, "otra.id": None}, AHORA + 3600)
                self.assertEqual(reglas.minutos_presente(estado, "notion.id", 10_000, AHORA + 3600), esperado)
                self.assertEqual(estado["ultimo_frente"], {"notion.id": AHORA + 3600 - hace})
        for raro in (True, "ayer", None, -3, AHORA + 9999, [1]):
            reglas.sumar_frentes(self.estado, {"notion.id": raro}, AHORA + 3600)
        self.assertEqual(self.presente(), 60)

    def test_si_lsappinfo_falla_un_minuto_no_se_olvida_quien_trabajaba(self):
        self.minuto(0, cpu=30.0)
        self.minuto(1, apps=[])
        self.assertIn("notion.id", self.estado["uso"]["activo"])

    def test_otra_copia_de_la_misma_app_no_es_una_reapertura(self):
        segunda = app("Notion", "notion.id", 12)
        self.minuto(0, apps=[self.notion, segunda, self.safari])
        self.estado["cerradas"] = {"notion.id": {"cuando": AHORA, "nombre": "Notion", "quedan": [12]}}
        self.assertEqual(self.minuto(1, apps=[segunda, self.safari]), [])
        evento, = self.minuto(2, apps=[segunda, app("Notion", "notion.id", 15), self.safari])
        self.assertEqual(evento["tipo"], "reabierta")

    def test_una_app_que_tardo_en_cerrarse_si_se_cerro(self):
        antes = {"veces": 1, "motivo": "reabierta", "hasta": 5, "nombre": "Notion"}
        for previo in (None, antes):
            with self.subTest(previo=previo):
                self.estado = {"pendientes": {"notion.id": {"pid": 10, "cuando": AHORA, "nombre": "Notion", "regla": "sin_uso",
                                                            "quedan": [], "antes": previo}},
                               "aprendido": {"notion.id": {"motivo": "no_se_cerro", "hasta": AHORA + 86400, "veces": 0}}}
                self.assertEqual(self.minuto(1), [])        # sigue abierta
                evento, = self.minuto(2, apps=[self.safari])
                self.assertEqual(evento, {"tipo": "cierre_tardio", "nombre": "Notion", "regla": "sin_uso", "con": None})
                self.assertEqual(self.estado["aprendido"], {"notion.id": antes} if previo else {})
                self.assertEqual((self.estado["pendientes"], list(self.estado["cerradas"])), ({}, ["notion.id"]))
        self.estado["pendientes"] = {"notion.id": {"pid": 10, "cuando": AHORA, "nombre": "Notion", "regla": "sin_uso",
                                                   "quedan": [], "antes": None}}
        self.minuto(13)     # tres minutos después del plazo: de verdad no quiso
        self.assertEqual(self.estado["pendientes"], {})

    def test_la_cpu_se_suma_entre_la_app_y_sus_ayudantes(self):
        self.minuto(0, cpu=2.0)              # 4 % entre los dos: quieta
        self.minuto(1, cpu=2.6)              # 5,2 %: trabajando
        self.minuto(2)
        quieta = lambda clave, t: reglas.minutos_quieta(self.estado, clave, 10_000, AHORA + t * 60)
        self.assertEqual((quieta("notion.id", 2), quieta(10, 2), quieta(99, 2)), (1, 1, 2))
        self.assertIsNone(reglas.minutos_quieta(self.estado, 10, None, AHORA))
        self.assertIsNone(reglas.minutos_quieta({}, 10, 50, AHORA))

    def test_un_fallo_de_lectura_no_borra_lo_observado(self):
        for t in range(20):
            self.minuto(t, cpu=3.0)
        self.assertEqual(self.minuto(20, apps=[], procesos={}), [])
        self.assertEqual(self.presente(), 20)
        self.assertIn("notion.id", self.estado["uso"]["activo"])

    def test_se_olvida_de_lo_que_ya_no_esta(self):
        self.minuto(0, cpu=3.0)
        self.minuto(1, apps=[self.safari], procesos=tabla(proc(20, "/Applications/Safari.app/Contents/MacOS/Safari")))
        self.assertEqual((list(self.estado["uso"]["frente"]), self.estado["uso"]["activo"]), (["com.apple.Safari"], {}))

    def test_volver_a_abrirla_enseguida_la_protege_cada_vez_mas(self):
        self.minuto(0, apps=[self.safari])
        for vez, (cerrada, abierta, dias) in enumerate(((0, 29, 7), (100, 101, 14)), 1):
            self.estado["cerradas"] = {"notion.id": {"cuando": AHORA + cerrada * 60, "nombre": "Notion"}}
            self.estado["uso"]["cuando"] = AHORA + (abierta - 1) * 60
            evento, = self.minuto(abierta)
            self.assertEqual((evento["tipo"], evento["nombre"], evento["dias"]), ("reabierta", "Notion", dias))
            self.assertEqual(self.estado["aprendido"]["notion.id"],
                             {"veces": vez, "nombre": "Notion", "motivo": "reabierta", "hasta": AHORA + abierta * 60 + dias * 86400})
            self.assertEqual(self.estado["cerradas"], {})

    def test_abrirla_mas_tarde_no_ensena_nada(self):
        self.estado["cerradas"] = {"notion.id": {"cuando": AHORA, "nombre": "Notion"}}
        self.assertEqual(self.minuto(31), [])
        self.assertEqual((self.estado["cerradas"], self.estado.get("aprendido")), ({}, None))

    def test_aviso_atendido_si_la_cierra_la_persona(self):
        for cerrada_por_aligera, minutos, esperado in ((False, 20, 1), (False, 31, 0), (True, 20, 0)):
            with self.subTest(aligera=cerrada_por_aligera, minutos=minutos):
                self.estado = {"ultimo_aviso": {"notion.id": AHORA}, "nombres_avisados": {"notion.id": "Notion"}}
                self.minuto(minutos - 1)
                if cerrada_por_aligera:
                    self.estado["cerradas"] = {"notion.id": {"cuando": AHORA + minutos * 60, "nombre": "Notion"}}
                eventos = self.minuto(minutos, apps=[self.safari])
                self.assertEqual(eventos, [{"tipo": "aviso_atendido", "nombre": "Notion"}] * esperado)
                self.assertEqual(self.minuto(minutos + 1, apps=[self.safari]), [])

    def test_aserciones_de_energia(self):
        texto = """Assertion status system-wide:
   PreventUserIdleSystemSleep     1
Listed by owning process:
   pid 570(powerd): [0x000069b50001a015] 00:05:42 PreventUserIdleSystemSleep named: "Powerd - Prevent sleep while display is on"
   pid 3954(Mi App (Beta)): [0x00001b6b00019185] 05:39:44 NoIdleSleepAssertion named: "Electron"
   pid 412(coreaudiod): [0x00001b6b00019186] 00:39:44 PreventUserIdleSystemSleep named: "com.apple.audio.context.preventuseridlesleep"
	Created for PID: 7001.
   pid 628(WindowServer): [0x000069b40009a014] 00:00:00 UserIsActive named: "com.apple.iohideventsystem"
"""
        self.assertEqual(reglas.interpretar_aserciones(texto), {570, 412, 7001} | {3954})
        self.assertIsNone(reglas.interpretar_aserciones(""))

    def test_el_tick_guarda_lo_observado_y_liberar_no_lo_pisa(self):
        sis = SistemaFalso([MEM_BIEN], tabla(), [dict(self.safari, al_frente=True)])
        estado = {}
        v.ciclo(sis, cfg(), estado)
        self.assertEqual(estado["uso"]["frente"], {"com.apple.Safari": 0.0})
        otro = {}
        v.ciclo(sis, cfg(), otro, forzar=True)
        self.assertNotIn("uso", otro)

    def test_se_combina_lo_que_cambiaron_dos_revisiones_a_la_vez(self):
        antes = {"a": 1, "b": 1, "c": 1}
        #              cambió a, quitó b, agregó d           otra: cambió c, agregó e, quitó nada
        self.assertEqual(v.combinar_cambios(antes, {"a": 2, "c": 1, "d": 4}, {"a": 1, "b": 1, "c": 3, "e": 5}),
                         {"a": 2, "c": 3, "d": 4, "e": 5})


class JuicioDeLasReglas(unittest.TestCase):
    def app(self, **cambios):
        return dict({"id": "c1", "tipo": "app", "nombre": "Editor", "bundle": "editor.id", "pid": 10, "memoria_mb": 2400,
                     "cpu_pct": 0.4, "minutos_sin_usar": 300, "minutos_abierta": 900, "minutos_presente": 90,
                     "minutos_quieta": 90, "categoria": None, "despierta": False, "con_otros_dentro": False,
                     "a_la_vista": False}, **cambios)

    def proceso(self, **cambios):
        return dict({"id": "c1", "tipo": "proceso", "nombre": "java", "bundle": None, "pid": 60, "memoria_mb": 1898,
                     "cpu_pct": 0.1, "minutos_sin_usar": None, "minutos_abierta": 900, "minutos_quieta": 300}, **cambios)

    def decide(self, *candidatos, estado=None, ajustes=None, **opciones):
        return [(d["accion"], d["regla"]) for d in
                reglas.juzgar(list(candidatos), ajustes or cfg(), estado or {}, AHORA, **opciones)]

    def test_apps(self):
        for cambios, esperado in (
            ({}, ("cerrar", "sin_uso")),
            ({"minutos_presente": 60}, ("cerrar", "sin_uso")),
            ({"minutos_presente": 59}, ("dejar", "uso_reciente")),
            ({"minutos_presente": 0, "minutos_sin_usar": 900}, ("dejar", "uso_reciente")),   # toda la noche sin nadie
            ({"minutos_presente": None}, ("dejar", "sin_datos")),
            ({"minutos_quieta": None}, ("dejar", "sin_datos")),
            ({"memoria_mb": 499}, ("dejar", "pequena")),
            ({"memoria_mb": 500}, ("cerrar", "sin_uso")),
            ({"a_la_vista": True}, ("dejar", "a_la_vista")),
            ({"a_la_vista": None}, ("dejar", "a_la_vista")),          # no se pudo saber
            ({"bundle": "com.duckduckgo.macos.browser"}, ("avisar", "protegida")),
            ({"bundle": "com.apple.ScreenSharing"}, ("avisar", "protegida")),
            ({"categoria": "navegador"}, ("avisar", "protegida")),
            ({"categoria": "correo"}, ("avisar", "protegida")),
            ({"despierta": True}, ("dejar", "despierta")),
            ({"despierta": None}, ("dejar", "despierta")),            # no se pudo saber
            ({"cpu_pct": 5.1}, ("dejar", "trabajando")),
            ({"minutos_quieta": 29}, ("dejar", "trabajando")),
            ({"minutos_quieta": 30, "cpu_pct": 5.0}, ("cerrar", "sin_uso")),
            ({"con_otros_dentro": True}, ("avisar", "protegida")),
            ({"con_otros_dentro": True, "memoria_mb": 1023}, ("dejar", "protegida_pequena")),
            ({"bundle": "com.apple.dt.Xcode"}, ("avisar", "protegida")),
            ({"bundle": "com.google.Chrome"}, ("avisar", "protegida")),
            ({"bundle": "com.apple.mail"}, ("avisar", "protegida")),
            ({"bundle": "com.googleotra.app"}, ("cerrar", "sin_uso")),
            ({"categoria": "public.app-category.social-networking", "memoria_mb": 600}, ("dejar", "protegida_pequena")),
            ({"categoria": "public.app-category.action-games"}, ("avisar", "protegida")),
            ({"categoria": "public.app-category.productivity"}, ("cerrar", "sin_uso")),
        ):
            with self.subTest(**cambios):
                self.assertEqual(self.decide(self.app(**cambios)), [esperado])

    def test_procesos(self):
        for cambios, esperado in (
            ({}, ("avisar", "proceso_quieto")),
            ({"minutos_quieta": 119}, ("dejar", "proceso_trabajando")),
            ({"minutos_quieta": None}, ("dejar", "proceso_trabajando")),
            ({"cpu_pct": 1.1}, ("dejar", "proceso_trabajando")),
            ({"memoria_mb": 499}, ("dejar", "pequena")),
            ({"nombre": "xcodebuild test", "memoria_mb": 15360, "minutos_quieta": 0}, ("dejar", "proceso_trabajando")),
            ({"nombre": "Emulador de Android", "minutos_sin_usar": 600}, ("dejar", "emulador")),
        ):
            with self.subTest(**cambios):
                self.assertEqual(self.decide(self.proceso(**cambios)), [esperado])
        sin_regla = cfg(reglas={"emulador": False})
        for minutos, accion in ((None, "dejar"), (29, "dejar"), (30, "avisar")):
            emulador = self.proceso(nombre="Emulador de Android", minutos_sin_usar=minutos)
            self.assertEqual(self.decide(emulador, ajustes=sin_regla)[0][0], accion)

    def test_cierra_de_una_en_una_empezando_por_la_mas_grande(self):
        tres = [self.app(id="c%d" % i, bundle="app.%d" % i, memoria_mb=3000 - i) for i in range(3)]
        self.assertEqual(self.decide(*tres), [("cerrar", "sin_uso")] + [("dejar", "de_una_en_una")] * 2)
        self.assertEqual(self.decide(*tres, al_liberar=True, presion=True), [("cerrar", "sin_uso")] * 3)

    def test_con_el_cierre_apagado_avisa_de_todas_no_solo_de_la_mas_grande(self):
        dos = [self.app(id="c%d" % i, bundle="app.%d" % i) for i in range(2)]
        self.assertEqual(self.decide(*dos, ajustes=cfg(apps={"cerrar": False})), [("avisar", "sin_uso")] * 2)

    def test_a_la_vista(self):
        pantalla = (0, 0, 1000, 800, True)
        for ventanas, esperado in (
            ([], set()),
            ([(1, *pantalla), (2, *pantalla)], {1}),                                  # tapada del todo
            ([(1, *pantalla), (2, 1000, 0, 1000, 800, True)], {1, 2}),                # en otro monitor
            ([(1, 0, 0, 500, 800, True), (2, 500, 0, 500, 800, True)], {1, 2}),       # Split View
            ([(1, 0, 0, 760, 800, True), (2, *pantalla)], {1}),                       # asoma un 24 %
            ([(1, 0, 0, 750, 800, True), (2, *pantalla)], {1, 2}),                    # asoma un 25 %
            ([(1, 0, 0, 1000, 800, False), (2, *pantalla)], {1, 2}),                  # la de encima es transparente
            ([(1, 250, 200, 500, 400, True), (2, *pantalla)], {1, 2}),                # una pequeña en el centro
            ([(1, 0, 0, 500, 800, True), (3, 500, 0, 500, 800, True), (2, *pantalla)], {1, 3}),   # entre dos la tapan
            ([(1, 0, 0, 99, 800, True)], set()),                                      # una tira no es una ventana
        ):
            with self.subTest(ventanas=ventanas):
                self.assertEqual(reglas.a_la_vista(ventanas), esperado)

    def test_un_navegador_se_reconoce_por_los_enlaces_que_abre(self):
        tipos = lambda *e: {"CFBundleURLTypes": [{"CFBundleURLSchemes": list(e)}], "LSApplicationCategoryType": "x.productivity"}
        for info, esperado in ((tipos("HTTP", "https", "mailto"), "navegador"), (tipos("mailto"), "correo"),
                               (tipos("notion"), "x.productivity"), ({}, None), ({"CFBundleURLTypes": ["raro", {}]}, None)):
            self.assertEqual(reglas.categoria_de_info(info), esperado)

    def test_liberar_ahora_pide_menos_rato_pero_no_cierra_si_sobra_memoria(self):
        for minutos, libre, presion, esperado in ((30, 20, False, "cerrar"), (29, 20, False, "dejar"), (90, 35, False, "dejar"),
                                                  (90, 34, False, "cerrar"), (90, 60, True, "cerrar"), (90, None, False, "dejar")):
            with self.subTest(minutos=minutos, libre=libre, presion=presion):
                (accion, regla), = self.decide(self.app(minutos_presente=minutos), al_liberar=True, libre_pct=libre, presion=presion)
                self.assertEqual(accion, esperado)

    def test_lo_aprendido_manda_hasta_que_caduca(self):
        for hasta, esperado in ((AHORA + 1, ("dejar", "aprendida")), (AHORA, ("cerrar", "sin_uso"))):
            estado = {"aprendido": {"editor.id": {"hasta": hasta, "motivo": "reabierta"}}}
            self.assertEqual(self.decide(self.app(), estado=estado), [esperado])
            self.assertEqual(self.decide(self.app(), estado=estado, al_liberar=True, presion=True), [esperado])

    def test_las_protecciones_mandan_sobre_las_reglas(self):
        # El tiempo de reloj y «nunca_tocar» se vuelven a comprobar después del juicio.
        for cambios, esperado in (({}, ["cerrar_app"]), ({"minutos_sin_usar": 29}, ["avisar"]),
                                  ({"bundle": "com.apple.finder"}, [])):
            c = self.app(**cambios)
            acciones = v.filtrar_decisiones(reglas.juzgar([c], cfg(), {}, AHORA), [c], cfg())
            self.assertEqual([a["tipo"] for a in acciones], esperado)

    def test_solo_lo_dudoso_merece_una_consulta(self):
        clara = lambda c: reglas.juzgar([c], cfg(), {}, AHORA)[0]["clara"]
        for c in (self.app(minutos_presente=29), self.app(memoria_mb=337), self.app(minutos_presente=None),
                  self.proceso(nombre="xcodebuild test", minutos_quieta=0), self.proceso(nombre="Emulador de Android")):
            self.assertTrue(clara(c), c)
        for c in (self.app(), self.app(minutos_presente=30), self.app(despierta=True), self.app(minutos_quieta=3),
                  self.app(bundle="com.google.Chrome"), self.proceso()):
            self.assertFalse(clara(c), c)

    def test_comparar_con_claude(self):
        candidatos = [self.app(id="c1"), self.proceso(id="c2"), self.app(id="c3", bundle="b", minutos_presente=1)]
        juicio = reglas.juzgar(candidatos, cfg(), {}, AHORA)
        self.assertEqual([d["accion"] for d in juicio], ["cerrar", "avisar", "dejar"])
        self.assertEqual(reglas.comparar(juicio, [decision("c1", "cerrar"), decision("c2", "avisar")], candidatos), [])
        raras = ["texto", {"accion": "cerrar"}, {"id": ["c1"], "accion": "cerrar"}, {"id": "c9", "accion": "cerrar"},
                 {"id": "c1", "accion": "formatear"}, decision("c3", "cerrar", "Sobra")]
        # c3 se usó hace un minuto: las reglas no lo discuten y no cuenta como diferencia.
        self.assertEqual([(d["nombre"], d["reglas"], d["claude"]) for d in reglas.comparar(juicio, raras, candidatos)],
                         [("Editor", "cerrar", "dejar"), ("java", "avisar", "dejar")])

    def test_no_se_le_reprocha_a_claude_lo_que_no_puede_saber(self):
        dos = [self.app(id="c1"), self.app(id="c2", bundle="b")]
        ambas = [decision("c1", "cerrar"), decision("c2", "cerrar")]
        self.assertEqual(reglas.comparar(reglas.juzgar(dos, cfg(), {}, AHORA), ambas, dos), [])
        aprendido = {"aprendido": {"editor.id": {"hasta": AHORA + 9}, "b": {"hasta": AHORA + 9}}}
        self.assertEqual(reglas.comparar(reglas.juzgar(dos, cfg(), aprendido, AHORA), ambas, dos), [])
        solo_avisa = cfg(apps={"cerrar": False})
        self.assertEqual(reglas.comparar(reglas.juzgar(dos, solo_avisa, {}, AHORA), ambas, dos, False), [])
        self.assertEqual(len(reglas.comparar(reglas.juzgar(dos, solo_avisa, {}, AHORA), [], dos, False)), 2)

    def test_senales_de_cada_app_en_los_candidatos(self):
        ruta = "/Applications/Editor.app"
        procesos = tabla(proc(10, ruta + "/Contents/MacOS/Editor", 900),
                         proc(11, ruta + "/Contents/Frameworks/Ayudante.app/Contents/MacOS/Ayudante", 100, ppid=10))
        estado = {"uso": uso({"editor.id": 70}, activo={"editor.id": AHORA - 45 * 60})}
        def candidato(despiertos=(), **extra):
            todos = {**procesos, **tabla(*extra.get("mas", ()))}
            c, = v.armar_candidatos(todos, [app("Editor", "editor.id", 10)], estado, cfg(), AHORA,
                                    despiertos=None if despiertos is None else set(despiertos), categoria_de={ruta: "x.musica"}.get,
                                    a_la_vista=extra.get("vista", {10}))
            return c
        c = candidato()
        self.assertEqual((c["minutos_presente"], c["minutos_quieta"], c["categoria"], c["despierta"], c["con_otros_dentro"]),
                         (70, 45, "x.musica", False, False))
        self.assertIs(candidato(despiertos=[11])["despierta"], True)     # el sonido lo pide un ayudante
        self.assertIsNone(candidato(despiertos=None)["despierta"])
        self.assertEqual([candidato(vista=x)["a_la_vista"] for x in ({10}, {11}, {99}, None)], [True, True, False, None])
        consola = proc(12, "/bin/zsh -l", ppid=11)
        self.assertIs(candidato(mas=[consola])["con_otros_dentro"], True)


class DiarioDeLasReglas(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.ruta = Path(carpeta.name) / "aprendizaje.jsonl"

    def test_solo_lo_lee_el_usuario_y_aguanta_lineas_rotas(self):
        reglas.anotar_en_diario(self.ruta, {"cuando": 1, "tipo": "aviso", "nombre": "Ñandú"})
        self.assertEqual(self.ruta.stat().st_mode & 0o777, 0o600)
        with self.ruta.open("a") as f:
            f.write('{"cuando": 2, "ti\n[]\n"x"\n{}\n')
        reglas.anotar_en_diario(self.ruta, {"cuando": 3})
        self.assertEqual([r["cuando"] for r in reglas.leer_diario(self.ruta)], [1, 3])
        self.assertEqual(reglas.leer_diario(self.ruta.with_name("no-existe")), [])

    def test_no_crece_sin_tope_y_guarda_lo_que_ensena(self):
        with patch.object(reglas, "TOPE_DEL_DIARIO", 6000):
            for i in range(400):
                tipo = {"tipo": "cierre"} if i in (0, 5) else {"tipo": "revision", "claude": {"resumen": "x"} if i == 3 else None}
                reglas.anotar_en_diario(self.ruta, dict(tipo, cuando=i, relleno="x" * 40))
                self.assertLess(self.ruta.stat().st_size, 6200)
            cuandos = [r["cuando"] for r in reglas.leer_diario(self.ruta)]
            self.assertEqual(cuandos[:3], [0, 3, 5])                         # cierres y lo que dijo Claude
            self.assertEqual(cuandos[3:], list(range(cuandos[3], 400)))      # y lo último, sin huecos
            for i in range(400, 800):
                reglas.anotar_en_diario(self.ruta, {"tipo": "cierre", "cuando": i, "relleno": "x" * 40})
                self.assertLess(self.ruta.stat().st_size, 6200)              # ni siquiera los cierres crecen sin fin
        self.assertEqual(self.ruta.stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in self.ruta.parent.iterdir()], [self.ruta.name])

    def test_ni_un_corte_ni_un_separador_raro_pierden_registros(self):
        reglas.anotar_en_diario(self.ruta, {"cuando": 1, "resumen": "a\u2028b\u2029c\x85d\r"})
        with self.ruta.open("a") as f:
            f.write('{"cuando": 2, "ti')
        reglas.anotar_en_diario(self.ruta, {"cuando": 3})
        self.assertEqual([r["cuando"] for r in reglas.leer_diario(self.ruta)], [1, 3])

    def test_un_registro_raro_no_rompe_el_resumen(self):
        for raro in ({"tipo": "revision", "reglas": [{"id": "c1"}]}, {"tipo": "revision", "reglas": None}, {"tipo": ["x"]},
                     {"tipo": "revision", "claude": "x"}, {"tipo": "revision", "claude": {"diferencias": [{"nombre": "x"}]}},
                     {"tipo": "revision", "claude": {"diferencias": 3, "regla_sugerida": 4}}):
            reglas.anotar_en_diario(self.ruta, dict(raro, cuando=5))
        with self.ruta.open("a") as f:
            f.write('{"cuando": null}\n{"cuando": "x"}\n{"cuando": true}\n')
        reglas.anotar_en_diario(self.ruta, {"tipo": "cierre", "cerrada": True, "cuando": 6})
        r = reglas.resumir_diario(reglas.leer_diario(self.ruta), {}, AHORA)
        self.assertEqual((r["cerradas"], r["desde"], r["hasta"]), (1, 5, 6))
        self.assertIn("Apps cerradas: 1", reglas.texto_del_resumen(r))

    def test_las_reglas_de_antes_se_cuentan_aparte(self):
        self.assertNotEqual(reglas.huella(cfg()["apps"]), reglas.huella(cfg(apps={"max_cpu": 8})["apps"]))
        self.assertEqual(reglas.huella(cfg()["apps"]), reglas.huella(cfg()["apps"]))
        registros = [{"cuando": i + 1, "tipo": "revision", "con": con, "reglas": [{"regla": con, "accion": "dejar"}]}
                     for i, con in enumerate("vvvn")]
        r = reglas.resumir_diario(registros, {}, AHORA, "n")
        self.assertEqual((r["revisiones"], r["de_reglas_anteriores"], r["reglas"]), (1, 3, [{"regla": "n", "accion": "dejar", "veces": 1}]))
        self.assertIn("otros 3 registros", reglas.texto_del_resumen(r))
        nada = reglas.texto_del_resumen(reglas.resumir_diario(registros, {}, AHORA, "otra"))
        self.assertIn("todavía no hay nada anotado", nada)
        self.assertIn("otros 4 registros", nada)
        self.assertEqual(reglas.resumir_diario(registros, {}, AHORA)["revisiones"], 4)

    def test_un_disco_que_falla_no_detiene_la_revision(self):
        reglas.anotar_en_diario(self.ruta.parent, {"cuando": 1})   # es una carpeta
        reglas.anotar_en_diario(self.ruta.parent / "no" / "existe", {"cuando": 1})

    def test_resumen_para_mejorar_las_reglas(self):
        difiere = {"nombre": "Editor", "regla": "trabajando", "reglas": "dejar", "claude": "cerrar", "motivo": "Sobra"}
        revision = lambda t, claude: {"cuando": t, "tipo": "revision", "claude": claude,
                                      "reglas": [{"id": "c1", "regla": "trabajando", "accion": "dejar"}]}
        for registro in (revision(AHORA, None), revision(AHORA + 1, {"diferencias": [], "regla_sugerida": ""}),
                         revision(AHORA + 2, {"diferencias": [difiere], "regla_sugerida": "Subir el tope de CPU"}),
                         revision(AHORA + 3, {"diferencias": [difiere], "regla_sugerida": ""}),
                         {"cuando": AHORA + 4, "tipo": "cierre", "cerrada": True}, {"cuando": AHORA + 5, "tipo": "cierre", "cerrada": False},
                         {"cuando": AHORA + 6, "tipo": "reabierta"}, {"cuando": AHORA + 7, "tipo": "aviso"},
                         {"cuando": AHORA + 8, "tipo": "aviso_atendido"}):
            reglas.anotar_en_diario(self.ruta, registro)
        estado = {"aprendido": {"a": {"nombre": "Editor", "motivo": "reabierta", "hasta": AHORA + 99},
                                "b": {"nombre": "Vieja", "motivo": "reabierta", "hasta": AHORA - 1}}}
        r = reglas.resumir_diario(reglas.leer_diario(self.ruta), estado, AHORA)
        self.assertEqual([r[k] for k in ("revisiones", "cerradas", "no_se_cerraron", "reabiertas", "avisos",
                                         "avisos_atendidos", "consultas", "coincidencias")], [4, 1, 1, 1, 1, 1, 3, 1])
        self.assertEqual(r["reglas"], [{"regla": "trabajando", "accion": "dejar", "veces": 4}])
        self.assertEqual(r["diferencias"], [dict(difiere, veces=2)])
        self.assertEqual(r["sugeridas"], ["Subir el tope de CPU"])
        self.assertEqual([a["nombre"] for a in r["aprendido"]], ["Editor"])
        texto = reglas.texto_del_resumen(r)
        for parte in ("Consultas a Claude: 3 · coincidió en todo en 1", "Subir el tope de CPU", "la volviste a abrir"):
            self.assertIn(parte, texto)
        self.assertIn("vacío", reglas.texto_del_resumen(reglas.resumir_diario([], {}, AHORA)))


class SinClaveDeLaApi(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.base = Path(carpeta.name)
        self.sis = SistemaFalso([MEM_MAL], tabla(proc(10, "/Applications/Notion.app/Contents/MacOS/Notion", 900, 0.1, 300)),
                                [app("Notion", "notion.id", 10)])
        self.cliente = ClienteFalso()
        for parche in (patch.multiple(v, Sistema=lambda: self.sis, DIR=self.base, RUTA_ESTADO=self.base / "estado.json",
                                      RUTA_CONFIG=self.base / "config.json", RUTA_PAUSA=self.base / "pausa.json",
                                      RUTA_LOG=self.base / "registro", RUTA_CLAVE=self.base / "clave-api",
                                      RUTA_DIARIO=self.base / "aprendizaje.jsonl"),
                       patch.dict(sys.modules, {"anthropic": SimpleNamespace(Anthropic=lambda **o: self.cliente)}),
                       patch.dict(os.environ, {"ANTHROPIC_API_KEY": "de-prueba"})):
            parche.start()
            self.addCleanup(parche.stop)
        v.guardar_json(v.RUTA_ESTADO, {"uso": uso({"notion.id": 90}), "ultimo_frente": {"notion.id": AHORA - 9000}})

    def orden(self, *args):
        salida = StringIO()
        with redirect_stdout(salida):
            codigo = v.principal(["vigilante.py", *args])
        self.assertEqual(codigo, 0)
        return salida.getvalue()

    def test_una_mac_cualquiera_nunca_consulta_aunque_tenga_una_sesion_de_la_api(self):
        self.assertIn("hace falta la copia de desarrollo", self.orden("revisar", "--consultar"))
        self.orden("tick")
        self.assertEqual(self.cliente.pedidos, [])
        self.assertEqual(self.sis.hizo("cerrar_app"), [("cerrar_app", 10)])   # y las reglas trabajan igual
        self.assertNotIn("Claude", "\n".join(self.sis.notas))

    def desarrollo(self):
        (self.base / ".git").write_text("")
        v.RUTA_CLAVE.write_text("sk-de-prueba")

    def test_solo_compara_la_copia_de_desarrollo_con_su_clave(self):
        for git, clave, pedidos in ((False, None, 0), (False, "sk-de-prueba", 0), (True, None, 0), (True, "", 0), (True, "sk-de-prueba", 1)):
            with self.subTest(git=git, clave=clave):
                for ruta, texto in ((self.base / ".git", "" if git else None), (v.RUTA_CLAVE, clave)):
                    ruta.unlink(missing_ok=True)
                    if texto is not None:
                        ruta.write_text(texto)
                self.cliente.pedidos.clear()
                guardado = v.RUTA_ESTADO.read_bytes()
                self.orden("tick")
                self.assertEqual(len(self.cliente.pedidos), pedidos)
                v.RUTA_ESTADO.write_bytes(guardado)

    def test_lo_hecho_se_avisa_y_se_guarda_antes_de_esperar_a_claude(self):
        self.desarrollo()
        visto = []
        crear = self.cliente.beta.messages.create
        def lento(**pedido):
            visto.append((v.cargar_json(v.RUTA_ESTADO, {}), list(self.sis.notas), list(self.sis.avisos)))
            fresco = v.cargar_json(v.RUTA_ESTADO, {})          # «Liberar ahora» mientras tanto
            fresco["ultimo_aviso"] = {"otra.id": AHORA}
            v.guardar_json(v.RUTA_ESTADO, fresco)
            return crear(**pedido)
        self.cliente.beta.messages.create = lento
        self.orden("tick")
        (estado, notas, avisos), = visto
        self.assertIn("notion.id", estado["cerradas"])
        self.assertEqual(estado["ultima_consulta"], AHORA)
        self.assertTrue(any("Cerré Notion" in n for n in notas) and avisos)
        final = v.cargar_json(v.RUTA_ESTADO, {})
        self.assertEqual((final["ultimo_aviso"], list(final["cerradas"])), ({"otra.id": AHORA}, ["notion.id"]))
        self.assertEqual(sum("Cerré Notion" in n for n in self.sis.notas), 1)
        self.assertEqual(sum("Consulta a Claude" in n for n in self.sis.notas), 1)

    def test_una_respuesta_malformada_no_estropea_la_revision(self):
        self.desarrollo()
        for texto in ("null", "[]", '{"decisiones":null}', '{"decisiones":5}', '{"decisiones":[{"accion":"cerrar"}]}',
                      '{"decisiones":[{"id":["c1"],"accion":"cerrar"}],"resumen":7}', "x"):
            with self.subTest(texto=texto):
                guardado = v.RUTA_ESTADO.read_bytes()
                self.sis.notas.clear()
                self.cliente.respuesta.content[1].text = texto
                self.orden("tick")
                self.assertTrue(any("Cerré Notion" in n for n in self.sis.notas))
                self.assertFalse(any("ERROR" in n for n in self.sis.notas))
                self.assertEqual(v.cargar_json(v.RUTA_ESTADO, {})["ultima_consulta"], AHORA)
                v.RUTA_ESTADO.write_bytes(guardado)

    def test_al_actualizar_no_se_enciende_un_cierre_que_estaba_apagado(self):
        for claude, cierra in (({}, True), ({"activo": True}, True), ({"activo": False}, False),
                               ({"activo": False, "puede_cerrar_apps": True}, False), ({"puede_cerrar_apps": False}, False)):
            with self.subTest(claude=claude):
                v.guardar_json(v.RUTA_CONFIG, {"claude": claude})
                self.assertIs(v.cargar_config()["apps"]["cerrar"], cierra)
        v.guardar_json(v.RUTA_CONFIG, {"claude": {"activo": True}})
        self.orden("interruptor", "claude", "no")                # dejar de comparar no apaga el cierre
        self.assertIs(v.cargar_config()["apps"]["cerrar"], True)
        self.orden("interruptor", "cierre", "no")
        self.orden("interruptor", "claude", "si")
        self.assertIs(v.cargar_config()["apps"]["cerrar"], False)

    def test_pausar_o_apagar_el_cierre_a_mitad_de_revision_vale(self):
        def pausar():
            v.guardar_json(v.RUTA_PAUSA, {"hasta": AHORA + 7200})
        def apagar():
            v.guardar_json(v.RUTA_CONFIG, {"apps": {"cerrar": False}})
        def proteger():
            v.guardar_json(v.RUTA_CONFIG, {"nunca_tocar": ["notion.id"]})
        def solo_avisar():
            v.guardar_json(v.RUTA_CONFIG, {"solo_avisar": ["notion.id"]})
        def danar():
            v.RUTA_CONFIG.write_text("{")
        def abrirla():
            self.sis.usadas = {"notion.id": AHORA + 1}
        for cambio in (pausar, apagar, proteger, solo_avisar, danar, abrirla):
            with self.subTest(cambio.__name__):
                for ruta in (v.RUTA_PAUSA, v.RUTA_CONFIG):
                    ruta.unlink(missing_ok=True)
                guardado = v.RUTA_ESTADO.read_bytes()
                self.sis.a_la_vista = lambda: cambio() or set()      # lo último que se mira antes de decidir
                self.orden("tick")
                self.assertEqual(self.sis.hizo("cerrar_app"), [])
                v.RUTA_ESTADO.write_bytes(guardado)

    def test_liberar_no_cierra_la_que_se_usaba_al_abrir_el_panel(self):
        self.sis.usadas = {"notion.id": AHORA - 20}
        self.orden("liberar")
        self.assertEqual(self.sis.hizo("cerrar_app"), [])

    def test_ajustes_raros_de_apps_avisan_en_vez_de_detenerlo_todo(self):
        for mal in ({"apps": False}, {"apps": None}, {"apps": {"minutos_presente": "60"}}, {"apps": {"max_cpu": True}},
                    {"apps": {"cerrar": 1}}, {"apps": {"min_mb": -1}}, {"claude": 3}, {"reglas": []}):
            v.guardar_json(v.RUTA_CONFIG, mal)
            self.assertIn("_error_config", v.cargar_config(), mal)
        v.guardar_json(v.RUTA_CONFIG, {"apps": {"minutos_presente": 90.5, "nota": "mía"}})
        self.assertEqual(v.cargar_config()["apps"]["minutos_presente"], 90.5)

    def test_el_interruptor_de_claude_sigue_valiendo(self):
        self.desarrollo()
        v.guardar_json(v.RUTA_CONFIG, {"claude": {"activo": False}})
        self.orden("tick")
        self.assertEqual(self.cliente.pedidos, [])

    def test_los_cierres_de_liberar_y_del_tick_quedan_en_el_estado(self):
        for orden in ("tick", "liberar"):
            with self.subTest(orden=orden):
                guardado = v.RUTA_ESTADO.read_bytes()
                self.orden(orden)
                estado = v.cargar_json(v.RUTA_ESTADO, {})
                self.assertEqual(estado["cerradas"], {"notion.id": {"cuando": AHORA, "nombre": "Notion", "regla": "sin_uso", "quedan": [],
                                                                     "con": reglas.huella(v.cargar_config()["apps"])}})
                self.assertIn("uso", estado)
                v.RUTA_ESTADO.write_bytes(guardado)

    def test_aprender_resume_el_diario(self):
        self.assertIn("vacío", self.orden("aprender"))
        reglas.anotar_en_diario(v.RUTA_DIARIO, {"cuando": AHORA, "tipo": "cierre", "cerrada": True,
                                                "con": reglas.huella(v.cargar_config()["apps"])})
        self.assertIn("Apps cerradas: 1", self.orden("aprender"))
        self.assertEqual(json.loads(self.orden("aprender", "--json"))["cerradas"], 1)

    def test_cada_registro_dice_con_que_reglas_se_decidio(self):
        self.orden("tick")
        self.assertEqual([r["tipo"] for r in self.sis.diario], ["cierre", "revision"])
        self.assertEqual({r["con"] for r in self.sis.diario}, {reglas.huella(v.cargar_config()["apps"])})
        self.assertTrue(v.cargar_json(v.RUTA_ESTADO, {})["cerradas"]["notion.id"]["con"])

    def test_el_interruptor_dice_lo_que_de_verdad_pasa(self):
        v.guardar_json(v.RUTA_CONFIG, {"reglas": {"apps": False}})
        self.assertEqual(self.orden("interruptor", "cierre"), "no\n")
        self.assertIs(json.loads(self.orden("panel"))["cierre"], False)
        self.assertEqual(self.orden("interruptor", "cierre", "si"), "si\n")
        self.assertIs(json.loads(self.orden("panel"))["cierre"], True)
        aviso = StringIO()
        with patch.object(sys, "stderr", aviso):
            self.assertEqual((self.orden("interruptor", "claude", "si"), self.orden("interruptor", "claude")), ("si\n", "si\n"))
        self.assertIn("copia de desarrollo", aviso.getvalue())

    def test_lo_que_se_vio_hace_un_momento_no_se_cierra(self):
        self.sis.visibles = {10}
        self.orden("tick")
        self.sis.visibles = set()      # otra ventana la tapa justo antes de la revisión siguiente
        estado = v.cargar_json(v.RUTA_ESTADO, {})
        v.guardar_json(v.RUTA_ESTADO, dict(estado, ultima_revision=0))
        self.orden("tick")
        self.orden("liberar")
        self.assertEqual(self.sis.hizo("cerrar_app"), [])

    def test_bajar_el_minimo_de_memoria_tiene_efecto(self):
        self.sis._procesos[10]["mem_mb"] = 250
        v.guardar_json(v.RUTA_CONFIG, {"apps": {"min_mb": 200}})
        self.orden("tick")
        self.assertEqual(self.sis.hizo("cerrar_app"), [("cerrar_app", 10)])


class InstaladorSinClave(unittest.TestCase):
    @unittest.skipUnless((Path(__file__).resolve().parent / "instalacion/instalar-motor.sh").exists(), "requiere el instalador")
    def test_copia_las_reglas_y_nunca_instala_el_sdk(self):
        raiz = Path(__file__).resolve().parent
        for clave in (False, True):
            with self.subTest(clave=clave), tempfile.TemporaryDirectory() as temporal:
                base = Path(temporal)
                motor, destino = base / "motor", base / "destino"
                (motor / "instalacion").mkdir(parents=True)
                for nombre in ("vigilante.py", "reglas.py", "disco.py", "pruebas.py", "config.json", "VERSION"):
                    shutil.copy(raiz / nombre, motor / nombre)
                for archivo in (raiz / "instalacion").iterdir():
                    shutil.copy(archivo, motor / "instalacion" / archivo.name)
                entorno = destino / "venv/bin"
                entorno.mkdir(parents=True)
                for nombre, cuerpo in (("python", "exit 1"), ("pip", 'echo "$@" >> "%s"' % (base / "pip"))):
                    (entorno / nombre).write_text("#!/bin/sh\n%s\n" % cuerpo)
                    (entorno / nombre).chmod(0o755)
                if clave:
                    (destino / "clave-api").write_text("sk-de-prueba")
                r = subprocess.run(["/bin/zsh", str(motor / "instalacion/instalar-motor.sh"), str(destino), "/Applications/Aligera.app",
                                    "--sin-arranque"], env=dict(os.environ, HOME=str(base)), capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                self.assertEqual((destino / "reglas.py").read_bytes(), (raiz / "reglas.py").read_bytes())
                self.assertFalse((base / "pip").exists())

    @unittest.skipUnless((Path(__file__).resolve().parent / "icono/compilar.sh").exists(), "requiere la copia de desarrollo")
    def test_la_app_lleva_todos_los_modulos_que_importa_el_vigilante(self):
        raiz = Path(__file__).resolve().parent
        for guion in ("icono/compilar.sh", "instalacion/instalar-motor.sh"):
            texto = (raiz / guion).read_text()
            for modulo in raiz.glob("*.py"):
                self.assertIn("/%s" % modulo.name, texto, guion)


class ReglaDelEmulador(unittest.TestCase):
    def setUp(self):
        self.qemu = proc(40, QEMU_ANDROID + " -avd Finanzas -port 5554", 12000)
        self.sis = SistemaFalso([MEM_BIEN], tabla(self.qemu))
        self.cfg = cfg(reglas={"simulador": False, "disco_simuladores": False}, claude={"activo": False})
        self.estado = {}

    def tick(self, segundos, **opciones):
        with patch.object(self.sis, "ahora", return_value=AHORA + segundos):
            return v.ciclo(self.sis, self.cfg, self.estado, **opciones)

    def observar_hasta(self, segundos):
        for t in range(0, segundos, 60):
            self.tick(t)
        self.tick(segundos)

    def cierres(self):
        return self.sis.hizo("cerrar_emulador")

    def test_limites_justo_antes_y_despues_con_y_sin_presion(self):
        for memoria, limite in ((MEM_MAL, 1800), (MEM_BIEN, 3600)):
            with self.subTest(limite=limite):
                self.sis.memorias = [memoria]
                self.sis.llamadas.clear()
                self.estado.clear()
                self.observar_hasta(limite - 1)
                self.assertEqual(self.cierres(), [])
                self.tick(limite + 1)
                self.assertEqual(self.cierres(), [("cerrar_emulador", 40)])

    def test_hueco_de_ocho_horas_no_dispara_el_cierre(self):
        self.observar_hasta(3599)
        self.tick(3599 + 8 * 3600)
        self.assertFalse(self.cierres())
        self.tick(3600 + 8 * 3600)
        self.assertEqual(len(self.cierres()), 1)

    def test_liberar_usa_treinta_y_respeta_simular(self):
        self.cfg["emulador_sin_presion"] = False
        self.observar_hasta(1799)
        self.assertFalse(self.tick(1799, forzar=True)["acciones"])
        self.assertFalse(self.tick(1800, forzar=True, simular=True)["acciones"])
        self.tick(1800)  # La muestra guardada ya alcanza los 30 min para «Liberar ahora».
        informe = self.tick(1800, forzar=True, simular=True)
        self.assertIn("Cerraría", v.resumen_amigable(informe)["lineas"][0]["texto"])
        self.assertEqual(self.cierres(), [])
        self.assertEqual(self.tick(1801, forzar=True)["acciones"][0]["tipo"], "cerrar_emulador")

    def test_simulacro_conserva_las_fichas_hasta_el_siguiente_tick(self):
        self.tick(0)
        self.tick(60)
        self.estado["emuladores"]["identidad que ya salió"] = {"sin_uso": 4000}
        anterior = copy.deepcopy(self.estado["emuladores"])
        for pausa, regla in ((False, True), (True, True), (False, False)):
            with self.subTest(pausa=pausa, regla=regla):
                self.estado["emuladores"] = copy.deepcopy(anterior)
                self.cfg["reglas"]["emulador"] = regla
                self.estado["pausado_hasta"] = AHORA + (600 if pausa else 0)
                self.tick(120, simular=True)
                self.assertEqual(self.estado["emuladores"], anterior)

    def test_sin_muestra_guardada_el_simulacro_no_inventa_uso(self):
        self.sis.memorias = [MEM_MAL]
        identidad = v.emuladores_android(self.sis, self.sis._procesos)[0]["id"]
        # Un cierre manual fallido puede haber guardado únicamente la hora del reintento.
        for fichas in ({}, {identidad: {"reintentar_desde": AHORA + 900}}):
            with self.subTest(fichas=fichas):
                self.estado["emuladores"] = copy.deepcopy(fichas)
                informe = self.tick(60, simular=True)
                self.assertEqual(self.estado["emuladores"], fichas)
                self.assertEqual(informe["acciones"], [])
                self.assertIsNone(informe["candidatos"][0]["minutos_sin_usar"])

    def test_sin_presion_desactivado_y_regla_entera_apagada(self):
        self.cfg["emulador_sin_presion"] = False
        self.observar_hasta(3660)
        self.assertFalse(self.cierres())
        self.assertTrue(self.sis.hizo("sondear_emulador"))
        self.cfg["reglas"]["emulador"] = False
        self.sis.llamadas.clear()
        self.tick(3720, forzar=True)
        self.assertFalse(self.sis.hizo("sondear_emulador"))
        self.assertFalse(self.cierres())

    def test_pausa_tambien_al_liberar_y_al_reanudar_conserva_tiempo_observado(self):
        self.observar_hasta(3500)
        self.estado["pausado_hasta"] = AHORA + 3670
        self.sis.llamadas.clear()
        informe = self.tick(3600, forzar=True)
        self.assertFalse(self.sis.hizo("sondear_emulador"))
        textos = [l["texto"] for l in v.resumen_amigable(informe)["lineas"]]
        self.assertIn("Durante la pausa no cierro emuladores", textos[0])
        self.assertNotIn("No encontré nada seguro", " ".join(textos))
        self.tick(3671)
        self.assertFalse(self.cierres())
        self.tick(3771)
        self.assertEqual(len(self.cierres()), 1)

    def test_desaparece_durante_la_pausa_se_retira_sin_sondear(self):
        self.tick(0)
        self.assertEqual(len(self.estado["emuladores"]), 1)
        self.estado["pausado_hasta"] = AHORA + 600
        self.sis.llamadas.clear()
        self.sis._procesos.clear()
        self.tick(60)  # ps vacío: no se sabe si se fue
        self.assertEqual(len(self.estado["emuladores"]), 1)
        self.sis._procesos[1] = proc(1, "/sbin/launchd")
        self.tick(120)
        self.assertEqual(self.estado["emuladores"], {})
        self.assertFalse(self.sis.hizo("sondear_emulador"))

    def test_apagar_la_regla_o_danar_la_config_durante_el_ultimo_sondeo(self):
        self.observar_hasta(3599)
        base = copy.deepcopy(self.estado)
        for texto in ('{"reglas":{"emulador":false}}', '{'):
            with self.subTest(texto=texto), tempfile.TemporaryDirectory() as carpeta, patch.object(
                    v, "RUTA_CONFIG", Path(carpeta) / "config.json"):
                self.estado = copy.deepcopy(base)
                lecturas = []
                def sondear(puerto):
                    lecturas.append(puerto)
                    if len(lecturas) == 2:
                        v.RUTA_CONFIG.write_text(texto)
                    return True, 1000
                with patch.object(self.sis, "sondear_emulador", side_effect=sondear):
                    self.tick(3600)
                self.assertEqual(lecturas, [5554, 5554])
                self.assertFalse(self.cierres())

    def test_pausa_pedida_entre_decidir_y_cerrar(self):
        self.observar_hasta(3599)
        with tempfile.TemporaryDirectory() as carpeta, patch.object(v, "RUTA_PAUSA", Path(carpeta) / "pausa"):
            v.guardar_json(v.RUTA_PAUSA, {"hasta": AHORA + 3700})
            self.tick(3600)
        self.assertFalse(self.cierres())

    def test_tres_horas_de_cpu_sola_mas_el_margen_sin_uso(self):
        self.sis.memorias = [MEM_MAL]
        for minuto in range(210):
            self.qemu["segundos_cpu"] = 35 * minuto
            self.tick(60 * minuto)
        self.assertFalse(self.cierres())
        self.qemu["segundos_cpu"] += 35
        self.tick(210 * 60)
        self.assertEqual(len(self.cierres()), 1)

    def test_trabado_con_cpu_alta_se_cierra(self):
        self.sis.memorias = [MEM_MAL]
        self.sis.sondeos[5554] = (False, None, None)
        for minuto in range(31):
            self.qemu["segundos_cpu"] = 60 * minuto
            self.tick(60 * minuto)
        self.assertEqual(len(self.cierres()), 1)

    def test_dos_emuladores_solo_cierra_el_que_sigue_sin_uso(self):
        self.sis._procesos[41] = proc(41, QEMU_ANDROID + " @Pixel -port 5556", 3000)
        self.observar_hasta(3599)
        self.sis.sondeos[5554] = (True, 12345, 1000)
        self.tick(3600)
        self.assertEqual(self.cierres(), [("cerrar_emulador", 41)])

    def test_relee_clientes_adb_sin_ejecutable_entre_decidir_y_cerrar(self):
        self.observar_hasta(3599)
        adb = proc(51, "adb -s emulator-5554 shell", ejecutable="/sdk/platform-tools/adb")
        self.sis.rutas[51] = adb.pop("ejecutable")
        with patch.object(self.sis, "procesos_ligeros", side_effect=[tabla(self.qemu), tabla(self.qemu, adb)]):
            self.tick(3600)
        self.assertFalse(self.cierres())

    def test_relee_el_guest_y_la_identidad_entre_decidir_y_cerrar(self):
        self.observar_hasta(3599)
        base = copy.deepcopy(self.estado)
        for senal in ((True, 3000, 1000), (True, 1000, 1200), (True, 1000, {"50001": 1000}), (False, None, 1000)):
            with self.subTest(senal=senal):
                self.estado = copy.deepcopy(base)
                self.sis.sondeos.clear()
                def releer(vueltas=[]):
                    vueltas.append(1)
                    if len(vueltas) == 2:  # la segunda tabla es la de justo antes de cerrar
                        self.sis.sondeos[5554] = senal
                    return tabla(self.qemu)
                with patch.object(self.sis, "procesos_ligeros", side_effect=releer):
                    self.tick(3600)
                self.assertFalse(self.cierres())
        self.sis.sondeos.clear()
        self.estado = base
        with patch.object(self.sis, "identidad_emulador", side_effect=[
                ("1700000000-123456", QEMU_ANDROID), ("1700000000-123457", QEMU_ANDROID)]):
            self.tick(3600)
        self.assertFalse(self.cierres())

    def test_relee_gradle_y_la_ventana_antes_del_cierre(self):
        self.observar_hasta(3599)
        base = copy.deepcopy(self.estado)
        with patch.object(self.sis, "actividad_de_desarrollo", side_effect=[
                self.sis.actividad, dict(self.sis.actividad, gradle=True)]):
            self.tick(3600)
        self.assertFalse(self.cierres())
        self.estado = base
        with patch.object(self.sis, "apps", side_effect=[[], [app("Qemu", None, 40, al_frente=True)]]):
            self.tick(3600)
        self.assertFalse(self.cierres())

    def test_fallo_se_informa_una_vez_y_espera_media_hora(self):
        self.sis.cierre_funciona = False
        self.observar_hasta(3599)
        informe = self.tick(3600)
        v.informar(self.sis, self.cfg, informe, self.estado)
        self.assertEqual((len(self.sis.notas), len(self.sis.avisos)), (1, 1))
        for texto in [self.sis.notas[0], self.sis.avisos[0][1], v.resumen_amigable(informe)["lineas"][0]["texto"]]:
            self.assertIn("macOS no lo suelta; solo se va al reiniciar la Mac", texto)
        self.assertEqual(v.resumen_amigable(informe)["liberado_mb"], 0)
        self.tick(5399)
        self.assertEqual(len(self.cierres()), 1)
        self.tick(5400)
        self.assertEqual(len(self.cierres()), 2)

    def test_claude_recibe_uso_real_y_solo_puede_avisar(self):
        self.cfg["emulador_sin_presion"] = False
        self.observar_hasta(600)
        self.sis.memorias = [MEM_MAL]
        self.sis._apps = [app("qemu", "qemu.app", 40)]
        informe = self.tick(660)
        candidato, = informe["candidatos"]
        self.assertEqual((candidato["tipo"], candidato["minutos_sin_usar"]), ("proceso", 11))
        avisos = v.filtrar_decisiones([decision(candidato["id"], "cerrar")], [candidato], self.cfg)
        self.assertEqual(avisos[0]["tipo"], "avisar")
        self.assertTrue(avisos[0]["motivo"].endswith("Puedes cerrarlo en Aligera, con el botón «Cerrar» de su fila."))


class OrdenDelEmulador(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        base = Path(carpeta.name)
        self.qemu = proc(40, QEMU_ANDROID + " -avd Finanzas -port 5554", 12000)
        self.sis = SistemaFalso([MEM_BIEN], tabla(self.qemu))
        self.sis.total_gb = lambda: 16
        cambios = patch.multiple(v, Sistema=lambda: self.sis, RUTA_ESTADO=base / "estado.json",
                                 RUTA_CONFIG=base / "config.json", RUTA_PAUSA=base / "pausa.json",
                                 RUTA_LOG=base / "registro", RUTA_CLAVE=base / "clave", hay_credencial=lambda: False)
        cambios.start()
        self.addCleanup(cambios.stop)
        # Sin la clave ni la API de verdad: «liberar» consulta a Claude con un cliente de mentira.
        sdk = SimpleNamespace(Anthropic=lambda **opciones: ClienteFalso())
        for entorno in (patch.dict(sys.modules, {"anthropic": sdk}), patch.dict(os.environ)):
            entorno.start()
            self.addCleanup(entorno.stop)
        for nombre in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            os.environ.pop(nombre, None)

    def orden(self, *args):
        salida = StringIO()
        with redirect_stdout(salida):
            codigo = v.principal(["vigilante.py"] + list(args))
        return codigo, salida.getvalue().strip()

    def test_ordenes_simuladas_predicen_con_la_ficha_sin_sondear_android(self):
        v.guardar_json(v.RUTA_CONFIG, {"claude": {"activo": False}})
        self.sis._procesos[41] = proc(41, QEMU_ANDROID + " @Pixel -port 5556", 600)
        identidades = {e["nombre"]: e["id"] for e in v.emuladores_android(self.sis, self.sis._procesos)}
        guardadas = {identidades[nombre]: {"sin_uso": segundos,
                     "muestra": {"cuando": AHORA - 60, "toque": 1000, "trafico": {"50000": 1000}, "responde": True}}
                     for nombre, segundos in (("Finanzas", 3600), ("Pixel", 1799))}
        # Si se extrapola el minuto hasta ahora, Pixel también llegaría al límite de «revisar».
        v.guardar_json(v.RUTA_ESTADO, {"emuladores": guardadas, "ultimo_error_config": "ya corregido"})
        contenido = v.RUTA_ESTADO.read_bytes()
        for orden in (("estado",), ("revisar",), ("liberar", "--simular"), ("tick", "--simular")):
            with self.subTest(orden=orden):
                self.sis.llamadas.clear()
                codigo, salida = self.orden(*orden)
                self.assertEqual(codigo, 0)
                self.assertEqual(self.sis.hizo("sondear_emulador"), [])
                self.assertIn("Cerraría Emulador de Android Finanzas", salida)
                self.assertNotIn("Cerraría Emulador de Android Pixel", salida)
                self.assertEqual(self.sis.hizo("cerrar_emulador"), [])
                self.assertEqual(v.RUTA_ESTADO.read_bytes(), contenido)

    def test_estado_y_revisar_muestran_y_envian_a_claude_el_uso_guardado(self):
        identidad = v.emuladores_android(self.sis, self.sis._procesos)[0]["id"]
        ficha = {"sin_uso": 119, "muestra": {"cuando": AHORA - 75, "toque": 1000, "trafico": {"50000": 1000}}}
        v.guardar_json(v.RUTA_ESTADO, {"emuladores": {identidad: ficha}})
        self.sis.memorias = [MEM_MAL]
        for orden in ("estado", "revisar"):
            cliente = ClienteFalso()
            sdk = SimpleNamespace(Anthropic=lambda **opciones: cliente)
            with self.subTest(orden=orden), patch.dict(sys.modules, {"anthropic": sdk}), patch.dict(
                    os.environ, {"ANTHROPIC_API_KEY": "de-prueba"}), patch.object(v, "modo_mejora", lambda: True):
                codigo, salida = self.orden(orden, "--consultar")
                self.assertEqual(codigo, 0)
                self.assertIn("sin usar: 1 min", salida)
                cuerpo = json.loads(cliente.pedidos[0][1]["messages"][0]["content"])
                self.assertEqual(cuerpo["candidatos"][0]["minutos_sin_usar"], 1)
                self.assertEqual(self.sis.hizo("sondear_emulador"), [])

    def test_manual_con_config_danada_pausa_y_uso_y_sin_pisar_estado(self):
        v.RUTA_CONFIG.write_text("{")
        v.guardar_json(v.RUTA_PAUSA, {"hasta": AHORA + 600})
        v.RUTA_ESTADO.write_text('{"ultima_consulta":42}')
        self.sis.actividad["gradle"] = True
        self.orden("tick")
        self.assertFalse(self.sis.hizo("sondear_emulador"))
        self.assertFalse(self.sis.hizo("cerrar_emulador"))
        estado = v.RUTA_ESTADO.read_bytes()
        self.sis.notas.clear()
        codigo, salida = self.orden("cerrar", "emulador", "--json")
        self.assertEqual((codigo, json.loads(salida)["lineas"][0]["tipo"]), (0, "ok"))
        self.assertEqual(v.RUTA_ESTADO.read_bytes(), estado)
        self.assertEqual(self.sis.hizo("cerrar_emulador"), [("cerrar_emulador", 40)])
        self.assertEqual(len(self.sis.notas), 1)
        self.assertFalse(self.sis.hizo("sondear_emulador"))

    def test_varios_id_obsoleto_id_elegido_y_sin_emuladores(self):
        self.sis._procesos[41] = proc(41, QEMU_ANDROID + " @Pixel -port 5556")
        identidades = [e["id"] for e in v.emuladores_android(self.sis, self.sis._procesos)]
        codigo, salida = self.orden("cerrar", "emulador")
        self.assertEqual(codigo, 0)
        for valor in identidades + ["Finanzas", "Pixel"]:
            self.assertIn(valor, salida)
        self.assertFalse(self.sis.hizo("cerrar_emulador"))
        self.sis._procesos[40]["inicio"] = "1700000000-123458"
        self.assertIn("ya no está abierto", self.orden("cerrar", "emulador", "--id", identidades[0])[1])
        self.assertFalse(self.sis.hizo("cerrar_emulador"))
        self.assertEqual(self.orden("cerrar", "emulador", "--id", identidades[1])[0], 0)
        self.assertEqual(self.sis.hizo("cerrar_emulador"), [("cerrar_emulador", 41)])
        self.sis._procesos.clear()
        self.assertIn("ya no está abierto", self.orden("cerrar", "emulador")[1])

    def test_fallo_manual_conserva_el_estado_fresco(self):
        def no_se_fue(emu):
            v.guardar_json(v.RUTA_ESTADO, {"ultima_consulta": 7654})
            return False
        with patch.object(self.sis, "cerrar_emulador", side_effect=no_se_fue):
            codigo, salida = self.orden("cerrar", "emulador", "--json")
        self.assertEqual(codigo, 1)
        self.assertIn("reiniciar la Mac", json.loads(salida)["lineas"][0]["texto"])
        estado = v.cargar_json(v.RUTA_ESTADO, {})
        self.assertEqual(estado.get("ultima_consulta"), 7654)
        self.assertEqual(next(iter(estado["emuladores"].values()))["reintentar_desde"], AHORA + 1800)

    def test_cerrar_y_liberar_terminan_mientras_el_tick_sigue_ocupado(self):
        en_el_tick = threading.Event()
        dejar_terminar = threading.Event()
        ciclo = v.ciclo

        def revision(sis, cfg, estado, **opciones):
            if not opciones.get("forzar"):
                en_el_tick.set()
                dejar_terminar.wait()
            return ciclo(sis, cfg, estado, **opciones)

        with patch.object(v, "ciclo", side_effect=revision), redirect_stdout(StringIO()), \
                ThreadPoolExecutor(max_workers=3) as hilos:
            tick = hilos.submit(v.principal, ["vigilante.py", "tick"])
            try:
                self.assertTrue(en_el_tick.wait(timeout=3))
                ordenes = {nombre: hilos.submit(v.principal, ["vigilante.py"] + args)
                           for nombre, args in (("Cerrar", ["cerrar", "emulador"]), ("Liberar", ["liberar"]))}
                _, pendientes = wait(ordenes.values(), timeout=3)
                self.assertEqual([nombre for nombre, tarea in ordenes.items() if tarea in pendientes], [],
                                 "Las dos órdenes deben terminar antes que el tick")
                self.assertEqual([tarea.result() for tarea in ordenes.values()], [0, 0])
                self.assertFalse(tick.done())
            finally:
                dejar_terminar.set()
            self.assertEqual(tick.result(), 0)

    def test_tick_y_liberar_respetan_el_uso_y_el_reintento_guardados_mientras_tanto(self):
        identidad = v.emuladores_android(self.sis, self.sis._procesos)[0]["id"]
        self.orden("tick")
        inicial = v.cargar_json(v.RUTA_ESTADO, {})
        inicial["emuladores"][identidad]["muestra"]["cuando"] -= 60
        ciclo = v.ciclo

        def revision_con_otro_cierre(*args, **opciones):
            informe = ciclo(*args, **opciones)
            fresco = v.cargar_json(v.RUTA_ESTADO, {})
            ficha = fresco["emuladores"][identidad]
            ficha["reintentar_desde"] = AHORA + 1801
            if toque_nuevo:
                ficha.update(sin_uso=0, ultimo_uso=AHORA + 1)
                ficha["muestra"].update(cuando=AHORA + 1, toque=9182)
            v.guardar_json(v.RUTA_ESTADO, fresco)
            return informe

        for orden in ("tick", "liberar"):
            for toque_nuevo in (False, True):
                with self.subTest(orden=orden, toque=toque_nuevo), patch.object(
                        v, "ciclo", side_effect=revision_con_otro_cierre):
                    v.guardar_json(v.RUTA_ESTADO, inicial)
                    self.assertEqual(self.orden(orden)[0], 0)
                    ficha = v.cargar_json(v.RUTA_ESTADO, {})["emuladores"][identidad]
                    self.assertEqual(ficha.get("reintentar_desde"), AHORA + 1801)
                    self.assertEqual((ficha["sin_uso"], ficha["muestra"]["toque"]),
                                     (0, 9182) if toque_nuevo else (60 if orden == "tick" else 0, 1000))

    def test_liberar_no_hace_que_el_tick_solapado_vea_uso(self):
        self.orden("tick")
        identidad, = v.cargar_json(v.RUTA_ESTADO, {})["emuladores"]
        estado = v.cargar_json(v.RUTA_ESTADO, {})
        estado["emuladores"][identidad].update(sin_uso=1500)
        estado["emuladores"][identidad]["muestra"]["cuando"] -= 50
        v.guardar_json(v.RUTA_ESTADO, estado)
        self.sis.llamadas.clear()
        ciclo, dentro = v.ciclo, []

        def con_tick_en_medio(*args, **opciones):
            informe = ciclo(*args, **opciones)
            if not dentro:
                dentro.append(1)
                self.assertFalse(self.sis.hizo("sondear_emulador"))
                self.orden("tick")
            return informe
        with patch.object(v, "ciclo", side_effect=con_tick_en_medio):
            self.orden("liberar")
        self.assertEqual(v.cargar_json(v.RUTA_ESTADO, {})["emuladores"][identidad]["sin_uso"], 1550)

    def test_el_tamano_cerrado_es_la_huella_y_no_lo_que_queda_en_ram(self):
        self.qemu["mem_mb"] = 210
        for huella, texto in ((7771, "7,6 GB"), (None, "210 MB")):
            with self.subTest(huella=huella):
                self.sis.huellas = {40: huella}
                resultado = json.loads(self.orden("cerrar", "emulador", "--json")[1])
                self.assertIn(texto, resultado["lineas"][0]["texto"])
                self.assertEqual(resultado["liberado_mb"], huella or 210)

    def test_identidad_ilegible_se_explica_sin_pedir_reinicio(self):
        with patch.object(self.sis, "cerrar_emulador", return_value=None):
            codigo, salida = self.orden("cerrar", "emulador", "--json")
        self.assertEqual(codigo, 1)
        resultado = json.loads(salida)
        for texto in (resultado["lineas"][0]["texto"], self.sis.notas[0], self.sis.avisos[0][1]):
            self.assertIn("identidad", texto)
            self.assertNotIn("reiniciar", texto)
        self.assertEqual(resultado["liberado_mb"], 0)

    def test_orden_incompleta_y_simulada_no_cierran(self):
        for args in [(), ("app",), ("emulador", "--id"), ("emulador", "--id", "--json")]:
            self.assertEqual(self.orden("cerrar", *args)[0], 2)
        self.assertIn("Cerraría", self.orden("cerrar", "emulador", "--simular")[1])
        self.assertFalse(self.sis.hizo("cerrar_emulador"))

    def test_panel_y_su_interruptor(self):
        self.sis._procesos[41] = proc(41, QEMU_ANDROID + " @Pixel -port 5556", 5)
        identidades = [e["id"] for e in v.emuladores_android(self.sis, self.sis._procesos)]
        v.guardar_json(v.RUTA_ESTADO, {"emuladores": {
            identidades[0]: {"sin_uso": 600, "no_responde_desde": AHORA - 120},
            identidades[1]: {"sin_uso": 0}}})
        for pid in range(10, 17):
            self.sis._procesos[pid] = proc(pid, "/opt/bin/herramienta%d" % pid, 500)
        panel = json.loads(self.orden("panel")[1])
        filas = [f for f in panel["ocupan"] if "cerrar" in f]
        self.assertTrue(panel["emulador"])
        self.assertEqual([(f["nombre"], f["nota"], f["cerrar"]) for f in filas], [
            ("Emulador de Android Finanzas", "no responde · sin usar hace 10 min", identidades[0]),
            ("Emulador de Android Pixel", "en uso", identidades[1])])
        self.assertIn("50 min", filas[0]["detalle"])
        self.assertFalse(self.sis.hizo("sondear_emulador"))
        self.assertEqual(self.orden("interruptor", "emulador", "no"), (0, "no"))
        panel = json.loads(self.orden("panel")[1])
        self.assertFalse(panel["emulador"])
        self.assertIn("desactivado", panel["ocupan"][0]["detalle"])
        self.assertEqual(self.orden("interruptor", "emulador", "si"), (0, "si"))


class ContarAyudantesCodex(unittest.TestCase):
    def test_fila_segun_el_estado_y_la_memoria(self):
        procesos = tabla(broker())
        ayudantes = v.ayudantes_codex(SistemaFalso([MEM_BIEN], procesos), procesos)
        casos = [
            ({"pausado_hasta": AHORA + 60}, cfg(), False, "Aligera está en pausa."),
            ({}, cfg(_error_config="error", reglas={"codex": False}), False, "error en config.json"),
            ({}, cfg(codex_sin_presion=False), False, "Solo se cierran con poca memoria o al liberar, tras 10 min"),
            ({}, cfg(codex_sin_presion=False), True, "Aligera los cierra tras 10 min"),
            ({}, cfg(), False, "Aligera los cierra tras 30 min"),
        ]
        for estado, ajustes, presion, detalle in casos:
            with self.subTest(detalle=detalle):
                fila = v.fila_de_codex(ayudantes, procesos, estado, ajustes, AHORA, presion)
                self.assertEqual(fila["nota"], "1 sin medir")
                self.assertIn(detalle, fila["detalle"])

    def test_fila_visible_con_menos_de_100_mb_y_fuera_de_los_seis_mayores(self):
        for mb, mayores in ((50, 0), (350, 8)):
            with self.subTest(mb=mb, mayores=mayores):
                otros = [proc(i, "/opt/programa%d" % i, 500) for i in range(10, 10 + mayores)]
                procesos = tabla(broker(mem=mb), *otros)
                sis = SistemaFalso([MEM_BIEN], procesos)
                filas = v.lo_que_ocupa(procesos, [], {}, cfg(), AHORA, ayudantes=v.ayudantes_codex(sis, procesos))
                self.assertEqual(len(filas), min(mayores, 6) + 1)
                self.assertEqual((filas[-1]["nombre"], filas[-1]["mb"]), ("Ayudantes de Codex", mb))

    def test_solo_las_partes_se_cuentan_aparte_tambien_con_la_regla_apagada(self):
        for encendida in (True, False):
            with self.subTest(encendida=encendida):
                procesos = tabla(proc(10, "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT", 600, 0.1),
                                 broker(mem=400), parte(41, 40, mem=500, cpu=8),
                                 parte(42, 41, "/opt/node_repl", mem=700, cpu=6),
                                 proc(43, "/opt/compilador", 800, 12, ppid=42))
                sis = SistemaFalso([MEM_MAL], procesos, [app("ChatGPT", "com.openai.chat", 10)])
                ajustes = cfg(reglas={"codex": encendida}, claude={"activo": False})
                estado = {}
                informe = v.ciclo(sis, ajustes, estado)
                self.assertEqual(estado["uso"]["activo"], {"43": AHORA})
                self.assertEqual([(c["pid"], c["memoria_mb"], c["cpu_pct"]) for c in informe["candidatos"]],
                                 [(43, 800, 12), (10, 600, 0.1)])
                filas = v.lo_que_ocupa(procesos, sis.apps(), estado, ajustes, AHORA,
                                       ayudantes=v.ayudantes_codex(sis, procesos))
                self.assertEqual([(f["nombre"], f["mb"]) for f in filas],
                                 [("Ayudantes de Codex", 1600), ("compilador", 800), ("ChatGPT", 600)])

    def test_las_pruebas_y_la_compilacion_siguen_protegiendo_al_simulador_y_a_gradle(self):
        for trabajando in (True, False):
            procesos = tabla(broker(), parte(41, 40), proc(50, GRADLE, 900), proc(51, LAUNCHD_SIM, 200))
            if trabajando:
                procesos[42] = proc(42, "xcodebuild test -destination id=" + UDID, ppid=41)
                procesos[43] = proc(43, CLIENTE_GRADLE_9, ppid=41)
            # Solo la tabla de procesos ve la compilación, no el sondeo previo.
            sis = SistemaFalso([MEM_MAL], procesos, sims=[{"nombre": "iPhone", "udid": UDID}])
            estado = {"sim_ultimo_uso": {UDID: AHORA - 3600}}
            informe = v.ciclo(sis, cfg(claude={"activo": False}), estado)
            self.assertCountEqual([a["tipo"] for a in informe["acciones"]],
                                  [] if trabajando else ["apagar_simulador", "terminar_pid"])

    def test_39_ayudantes_una_medicion_de_huella_una_linea_y_una_notificacion(self):
        pids = range(40, 79)
        procesos = tabla(*(broker(pid, mem=1) for pid in pids), *(parte(pid + 100, pid, mem=2) for pid in pids))
        sis = SistemaFalso([MEM_BIEN], procesos)
        sis.huellas = {pid: 10 if pid < 100 else 140 for pid in procesos}
        estado = {}
        v.ciclo(sis, cfg(), estado)
        for i, ficha in enumerate(estado["ayudantes_codex"].values()):
            ficha["sin_uso"] = (30 + abs(i - 12)) * 60
        informe = v.ciclo(sis, cfg(), estado)
        v.informar(sis, cfg(), informe, estado)
        accion, = informe["acciones"]
        self.assertEqual((accion["tipo"], accion["nombre"], accion["motivo"]),
                         ("cerrar_codex", "39 ayudantes de Codex", "Nadie los usaba hace 30 min."))
        self.assertEqual(len(sis.hizo("huellas_codex")), 1)
        self.assertEqual(v.resumen_amigable(informe)["liberado_mb"], 5850)
        nota, = sis.notas
        (titulo, texto), = sis.avisos
        self.assertIn("Cerré 39 ayudantes de Codex", nota)
        self.assertIn(accion["motivo"], nota)
        self.assertIn("5850 MB", titulo)
        self.assertIn(accion["nombre"], texto)


class OrdenesDeCodex(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        base = Path(carpeta.name)
        self.sis = SistemaFalso([MEM_BIEN], tabla(broker(mem=20), parte(41, 40, mem=360)))
        cambios = patch.multiple(v, Sistema=lambda: self.sis, RUTA_ESTADO=base / "estado.json",
                                 RUTA_CONFIG=base / "config.json", RUTA_PAUSA=base / "pausa.json",
                                 RUTA_LOG=base / "registro", RUTA_CLAVE=base / "clave", hay_credencial=lambda: False)
        cambios.start()
        self.addCleanup(cambios.stop)

    def orden(self, *args):
        salida = StringIO()
        with redirect_stdout(salida):
            codigo = v.principal(["vigilante.py", *args])
        self.assertEqual(codigo, 0, salida.getvalue())
        return salida.getvalue().strip()

    def sin_uso(self, minutos):
        self.orden("tick")
        estado = v.cargar_json(v.RUTA_ESTADO, {})
        ficha, = estado["ayudantes_codex"].values()
        ficha["sin_uso"] = minutos * 60
        v.guardar_json(v.RUTA_ESTADO, estado)
        return estado

    def test_panel_e_interruptor(self):
        self.sis._procesos.update(tabla(*(broker(pid, mem=50) for pid in range(42, 46))))
        self.sis.clientes_codex = {40: 1, 42: 2}
        self.orden("tick")
        self.assertEqual(self.orden("interruptor", "codex"), "si")
        for encendida in (True, False):
            panel = json.loads(self.orden("panel"))
            self.assertIs(panel["codex"], encendida)
            fila, = panel["ocupan"]
            self.assertEqual((fila["nombre"], fila["mb"], fila["nota"]),
                             ("Ayudantes de Codex", 580, "2 trabajando · 3 sin uso"))
            self.assertIn("30 min" if encendida else "desactivado", fila["detalle"])
            valor = "no" if encendida else "si"
            self.assertEqual(self.orden("interruptor", "codex", valor), valor)
            self.assertIs(v.cargar_json(v.RUTA_CONFIG, {})["reglas"]["codex"], not encendida)
        self.assertEqual(len(self.sis.hizo("sockets_codex")), 1)

    def test_panel_con_poca_memoria(self):
        self.sis.memorias = [MEM_MAL]
        panel = json.loads(self.orden("panel"))
        self.assertTrue(panel["presion"])
        fila, = panel["ocupan"]
        self.assertEqual((fila["nombre"], fila["nota"]), ("Ayudantes de Codex", "1 sin medir"))
        self.assertIn("tras 10 min sin uso", fila["detalle"])

    def test_liberar_en_pausa_avisa_solo_si_hay_ayudantes_para_cerrar(self):
        def liberar():
            return [linea["texto"] for linea in json.loads(self.orden("liberar"))["lineas"]]

        nota = "Durante la pausa no cierro ayudantes de Codex. Reanuda Aligera para cerrarlos."
        estado = self.sin_uso(10)
        v.guardar_json(v.RUTA_PAUSA, {"hasta": AHORA + 60})
        for encendida, limite, avisa in ((True, 10, True), (True, 11, False), (False, 10, False)):
            with self.subTest(encendida=encendida, limite=limite):
                v.guardar_json(v.RUTA_CONFIG, {"reglas": {"codex": encendida}, "codex_min_minutos": limite,
                                              "codex_sin_presion": False})
                textos = liberar()
                self.assertEqual(nota in textos, avisa)
                self.assertEqual("No encontré nada seguro" in " ".join(textos), not avisa)
        v.guardar_json(v.RUTA_CONFIG, {})
        ficha, = estado["ayudantes_codex"].values()
        for uso, reintento in ((None, 0), (False, AHORA + 60), (False, AHORA)):
            ficha["muestra"]["en_uso"] = uso
            ficha["reintentar_desde"] = reintento
            v.guardar_json(v.RUTA_ESTADO, estado)
            self.assertEqual(nota in liberar(), uso is False and reintento <= AHORA)
        self.sis._procesos[50] = proc(50, QEMU_ANDROID + " @Pixel -port 5556")
        textos = liberar()
        self.assertIn("Durante la pausa no cierro emuladores", textos[0])
        self.assertIn(nota, textos)
        self.sis._procesos.clear()
        self.assertNotIn(nota, liberar())
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        self.assertFalse(self.sis.hizo("huellas_codex"))

    def test_con_el_interruptor_apagado_mide_sin_cerrar(self):
        self.sin_uso(30)
        self.orden("interruptor", "codex", "no")
        with patch.object(self.sis, "ahora", return_value=AHORA + 60):
            self.orden("tick")
            self.orden("liberar")
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        ficha, = v.cargar_json(v.RUTA_ESTADO, {})["ayudantes_codex"].values()
        self.assertEqual(ficha["sin_uso"], 1860)

    def test_estado_y_simulacros_predicen_sin_medir_ni_guardar(self):
        self.sin_uso(30)
        antes = v.RUTA_ESTADO.read_bytes()
        self.sis.llamadas.clear()
        for args in (("estado",), ("tick", "--simular"), ("liberar", "--simular")):
            self.assertIn("Cerraría un ayudante de Codex", self.orden(*args))
            self.assertEqual(v.RUTA_ESTADO.read_bytes(), antes)
        self.assertFalse(self.sis.hizo("sockets_codex"))
        self.assertFalse(self.sis.hizo("cerrar_codex"))

    def test_liberar_cierra_a_los_diez_minutos_y_retira_la_ficha(self):
        self.sin_uso(10)
        v.guardar_json(v.RUTA_PAUSA, {"hasta": AHORA - 1})
        self.assertNotIn("Cerraría", self.orden("estado"))
        resultado = json.loads(self.orden("liberar"))
        self.assertIn("Cerré un ayudante de Codex", resultado["lineas"][0]["texto"])
        self.assertFalse(any("Durante la pausa" in linea["texto"] for linea in resultado["lineas"]))
        self.assertEqual(resultado["liberado_mb"], 380)
        self.assertEqual(self.sis.hizo("cerrar_codex"), [("cerrar_codex", 40)])
        self.assertFalse(v.cargar_json(v.RUTA_ESTADO, {}).get("ayudantes_codex"))

    def test_liberar_guarda_el_uso_que_hubo_desde_la_ultima_revision(self):
        self.sis._procesos[41]["segundos_cpu"] = 100
        self.sin_uso(10)
        self.sis._procesos[41]["segundos_cpu"] = 100.9
        with patch.object(self.sis, "ahora", return_value=AHORA + 40):
            self.orden("liberar")
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        ficha, = v.cargar_json(v.RUTA_ESTADO, {})["ayudantes_codex"].values()
        self.assertEqual(ficha["sin_uso"], 0)
        self.assertEqual(ficha["muestra"], {"cuando": AHORA + 40, "en_uso": False, "cpu": {"40": None, "41": 100.9}})

    def test_dos_revisiones_conservan_el_uso_mas_reciente_y_la_espera_del_cierre_fallido(self):
        self.sis._procesos[40]["segundos_cpu"] = 10
        self.sis._procesos[41]["segundos_cpu"] = 20
        inicial = self.sin_uso(30)
        self.sis.cierre_funciona = False
        ciclo = v.ciclo

        def con_otra_revision(*args, **opciones):
            informe = ciclo(*args, **opciones)
            # La segunda ve un cliente nuevo y termina antes de que la primera guarde el reintento.
            self.sis.clientes_codex[40] = 1
            with patch.object(v, "ciclo", ciclo), patch.object(self.sis, "ahora", return_value=AHORA + 1):
                self.orden(segunda)
            return informe

        for primera, segunda in (("tick", "liberar"), ("liberar", "tick")):
            with self.subTest(primera=primera), patch.object(v, "ciclo", side_effect=con_otra_revision):
                self.sis.clientes_codex.clear()
                v.guardar_json(v.RUTA_ESTADO, inicial)
                self.orden(primera)
                ficha, = v.cargar_json(v.RUTA_ESTADO, {})["ayudantes_codex"].values()
                self.assertEqual(ficha["reintentar_desde"], AHORA + 1800)
                self.assertEqual(ficha["sin_uso"], 0)
                self.assertEqual(ficha["muestra"], {"cuando": AHORA + 1, "en_uso": True, "cpu": {"40": 10, "41": 20}})

    def test_con_config_danada_se_apaga_y_al_repararla_empieza_de_cero(self):
        self.sin_uso(30)
        v.RUTA_CONFIG.write_text("{")
        self.orden("tick")
        self.assertIs(json.loads(self.orden("panel"))["codex"], False)
        self.assertFalse(v.cargar_config()["codex_sin_presion"])
        v.RUTA_CONFIG.write_text("{}")
        self.orden("tick")
        self.assertFalse(self.sis.hizo("cerrar_codex"))
        ficha, = v.cargar_json(v.RUTA_ESTADO, {})["ayudantes_codex"].values()
        self.assertEqual(ficha["sin_uso"], 0)


class OrdenDiscoDelMotor(unittest.TestCase):
    def test_distingue_limpieza_simulacion_y_subordenes(self):
        self.assertEqual(v.modo_de_disco([]), "limpiar")
        self.assertEqual(v.modo_de_disco(["--simular"]), "simular")
        for orden in ("analizar", "informe", "aplicar", "ajustes", "ajuste", "carpeta"):
            self.assertEqual(v.modo_de_disco([orden, "--json"]), "suborden")

    def test_uso_incorrecto_devuelve_dos_antes_de_leer_archivos_o_limpiar(self):
        for argumentos in (["--help"], ["analziar"], ["--simular", "--x"], ["--simular", "--simular"]):
            with self.subTest(argumentos=argumentos), redirect_stdout(StringIO()) as salida:
                with patch.object(v, "cargar_config", side_effect=AssertionError("leyó la configuración")) as config, \
                        patch.object(v, "cargar_json") as leer, \
                        patch.object(v, "Sistema") as sistema, patch.object(v, "revision_de_disco") as limpieza:
                    self.assertEqual(v.principal(["vigilante.py", "disco"] + argumentos), 2)
                self.assertIn("Uso: disco", salida.getvalue())
                for colaborador in (config, leer, sistema, limpieza):
                    colaborador.assert_not_called()


class CierreTrasLaConsulta(unittest.TestCase):
    def test_liberar_explica_el_unico_cierre_omitido(self):
        fotos = app("Fotos", "fotos.id", 20)
        procesos = tabla(proc(20, fotos["ruta"] + "/Contents/MacOS/Fotos", 800))
        sis = SistemaFalso([MEM_MAL], procesos, [fotos])
        estado = {"ultimo_frente": {"fotos.id": AHORA - 90 * 60}, "uso": uso({"fotos.id": 90})}
        with patch.object(sis, "apps", side_effect=[[fotos], [dict(fotos, al_frente=True)]]):
            informe = v.ciclo(sis, cfg(), estado, forzar=True)
        resumen = v.resumen_amigable(informe)
        textos = [linea["texto"] for linea in resumen["lineas"]]
        self.assertIn("No cerré Fotos: la volviste a abrir o la estás usando.", textos)
        self.assertFalse(any("No encontré nada seguro" in texto for texto in textos))
        self.assertEqual(resumen["liberado_mb"], 0)
        self.assertEqual(sis.hizo("cerrar_app"), [])

    def test_relee_antes_de_cada_cierre_y_recuerda_el_ultimo_uso(self):
        apps = [app("Notas", "notas.id", 10), app("Fotos", "fotos.id", 20)]
        procesos = tabla(proc(10, apps[0]["ruta"] + "/Contents/MacOS/Notas", 900),
                         proc(20, apps[1]["ruta"] + "/Contents/MacOS/Fotos", 800))
        ajustes = cfg(apps={"max_por_revision": 2}, claude={"activo": False})
        en_uso = "No cerré Fotos: la volviste a abrir o la estás usando."
        cerrada = "No cerré Fotos: ya estaba cerrada."
        for cambio, nota in (([dict(apps[1], al_frente=True)], en_uso),
                             ([dict(apps[1], pid=21)], en_uso),
                             ([dict(apps[1], bundle="otra.id")], cerrada),
                             ([], cerrada)):
            with self.subTest(cambio=cambio):
                sis = SistemaFalso([MEM_MAL], procesos, apps)
                estado = {"ultimo_frente": {a["bundle"]: AHORA - 90 * 60 for a in apps},
                          "uso": uso({a["bundle"]: 90 for a in apps})}
                with patch.object(sis, "apps", side_effect=[apps, apps, cambio]):
                    informe = v.ciclo(sis, ajustes, estado)
                self.assertEqual(sis.hizo("cerrar_app"), [("cerrar_app", 10)])
                self.assertEqual([a["pid"] for a in informe["acciones"]], [10])
                self.assertEqual(estado["ultimo_frente"]["fotos.id"], AHORA)
                self.assertEqual(sis.notas[-1], "[regla] " + nota)
                self.assertIn({"tipo": "info", "texto": nota}, v.resumen_amigable(informe)["lineas"])


class EdadDeAppReabierta(unittest.TestCase):
    def test_el_tiempo_sin_uso_no_puede_venir_de_la_sesion_anterior(self):
        notas = app("Notas", "notas.id", 70)
        principal = proc(70, notas["ruta"] + "/Contents/MacOS/Notas", 20, minutos=2.8)
        ayudante = proc(71, notas["ruta"] + "/Contents/MacOS/Ayudante", 600, minutos=90)
        for procesos, esperado in ((tabla(principal, ayudante), 2), (tabla(ayudante), None)):
            with self.subTest(edad=esperado):
                candidatos = v.armar_candidatos(procesos, [notas], {"ultimo_frente": {"notas.id": AHORA - 7200}},
                                                cfg(), AHORA)
                self.assertEqual(candidatos[0]["minutos_sin_usar"], esperado)
                acciones = v.filtrar_decisiones([decision("c1", "cerrar")], candidatos, cfg())
                self.assertEqual(acciones[0]["tipo"], "avisar")


class MedidaDeMemoria(unittest.TestCase):
    def test_vm_stat_incompleto_o_fallido_solo_deja_decidir_al_nivel_de_macos(self):
        for codigo, texto in ((0, ""), (0, "Pages active: 100."), (1, "Pages free: 3.")):
            with self.subTest(codigo=codigo, texto=texto):
                def respuesta(args, **opciones):
                    if args == ["/usr/bin/vm_stat"]:
                        return SimpleNamespace(returncode=codigo, stdout=texto)
                    datos = {"hw.memsize": "17179869184", "kern.memorystatus_vm_pressure_level": "1",
                             "vm.swapusage": "used = 6000M"}
                    return SimpleNamespace(returncode=0, stdout=datos[args[-1]])

                with patch.object(v.subprocess, "run", side_effect=respuesta):
                    mem = v.Sistema().memoria()
                self.assertFalse(mem["medida_ok"])
                self.assertIsInstance(mem["libre_pct"], int)
                self.assertFalse(v.hay_presion(mem, cfg()))
                sis = SistemaFalso([mem], tabla(proc(501, "editor", 700)))
                self.assertFalse(v.ciclo(sis, cfg(), {}, crear=lambda: self.fail("consulta inesperada"))["revisado"])
                mem["nivel_presion"] = 2
                self.assertTrue(v.hay_presion(mem, cfg()))
                self.assertIsNone(v.contexto_para_claude({}, [], mem)["memoria_disponible_pct"])
        bien = v.interpretar_vm_stat("Pages free: 0.", 17179869184)
        self.assertTrue(bien["medida_ok"])  # cero páginas medidas sí es una lectura válida


class NombresPrivados(unittest.TestCase):
    def test_el_aviso_del_emulador_android_con_titulo_cambiado(self):
        # Con su regla apagada, Aligera solo avisa. Ni el registro ni el diario ni la API ven el título.
        qemu = proc(60, "servidor ClientePrivado contrato.pdf", 800, ejecutable=QEMU_ANDROID)
        sis = SistemaFalso([MEM_MAL], tabla(qemu))
        ajustes = cfg(reglas={"emulador": False})
        cliente = ClienteFalso()
        candidato = {"tipo": "proceso", "nombre": "Emulador de Android", "minutos_sin_usar": 45, "bundle": None,
                     "id": "c1", "pid": 60, "memoria_mb": 800, "cpu_pct": 12.0}
        with patch.dict(sys.modules, {"anthropic": SimpleNamespace()}):
            informe = v.ciclo(sis, ajustes, {}, simular=True, forzar=True, consultar=True, crear=lambda: cliente)
        self.assertEqual([(c["nombre"], d["regla"]) for c, d in zip(informe["candidatos"], informe["juicio"])],
                         [("Emulador de Android", "emulador")])
        enviado = cliente.pedidos[0][1]["messages"][0]["content"]
        self.assertEqual(json.loads(enviado)["candidatos"][0]["nombre"], "Emulador de Android")
        for privado in ("ClientePrivado", "contrato.pdf"):
            self.assertNotIn(privado, enviado)
            self.assertNotIn(privado, json.dumps(informe["juicio"]))
        aviso, = v.filtrar_decisiones(reglas.juzgar([candidato], ajustes, {}, AHORA), [candidato], ajustes)
        self.assertEqual((aviso["tipo"], aviso["motivo"]),
                         ("avisar", "Lleva 45 min sin uso. Puedes cerrarlo en Aligera, con el botón «Cerrar» de su fila."))

    def test_el_respaldo_del_emulador_android_distingue_otras_maquinas(self):
        corto = "qemu-system-aar"  # ucomm puede estar recortado
        titulo = "qemu-system-aarch64 -avd ClientePrivado"
        for ejecutable, comando, nombre in (
            (corto, titulo, "Emulador de Android"),
            (corto, "qemu-system-aarch64 -avd-otro", corto),
            ("/Applications/UTM.app/Contents/MacOS/qemu-system-aarch64", titulo, "qemu-system-aarch64"),
            ("/opt/homebrew/bin/qemu-system-x86_64", QEMU_ANDROID + " -avd ClientePrivado", "qemu-system-x86_64"),
            ("editor", titulo, "editor"),
        ):
            with self.subTest(ejecutable=ejecutable, comando=comando):
                procesos = tabla(proc(60, comando, 800, ejecutable=ejecutable))
                pedido = json.loads(self.pedido_de_prueba(procesos))
                self.assertEqual(pedido["candidatos"][0]["nombre"], nombre)
                fila = v.lo_que_ocupa(procesos, [], {}, cfg(), AHORA)[0]
                self.assertEqual(fila["nombre"], nombre)
                self.assertEqual(fila["nota"], "uso sin medir" if nombre == "Emulador de Android" else "en segundo plano")

    def pedido_de_prueba(self, procesos):
        cliente = ClienteFalso()
        candidatos = v.armar_candidatos(procesos, [], {}, cfg(), AHORA)
        with patch.dict(sys.modules, {"anthropic": SimpleNamespace()}):
            v.consultar_claude(cliente, cfg(), candidatos, v.contexto_para_claude(procesos, [], MEM_MAL))
        return cliente.pedidos[0][1]["messages"][0]["content"]

    def nombre(self, ejecutable, argv, entorno=()):
        datos = datos_de_argv(ejecutable, argv, entorno)
        return v.nombre_corto(ejecutable, v.argumento_del_guion(datos, ejecutable))

    def test_libproc_lee_la_ruta_en_su_buffer_y_admite_pid_inaccesible(self):
        def leer(pid, memoria, largo):
            self.assertEqual(largo, len(memoria))
            if pid == 42:
                memoria.value = b"/opt/bin/node"
                return len(memoria.value)
            return 0

        v.lector_de_rutas.cache_clear()
        self.addCleanup(v.lector_de_rutas.cache_clear)
        with patch.object(v.ctypes, "CDLL") as cargar:
            cargar.return_value.proc_pidpath.side_effect = leer
            self.assertEqual(v.ruta_del_pid(42), "/opt/bin/node")
            self.assertEqual(v.ruta_del_pid(55), "")
            cargar.assert_called_once_with("/usr/lib/libproc.dylib")

    def test_un_titulo_borrado_no_convierte_el_entorno_en_argumentos(self):
        ruta = "/opt/bin/node"
        entorno = ["EDITOR=/opt/bin/node", "RUTA=/privado/ClientePrivado.js"]
        for argumentos in (["", "node"], ["", ""], ["node", "-v"]):
            with self.subTest(argumentos=argumentos):
                self.assertEqual(self.nombre(ruta, argumentos, entorno), "node")
        # Si cambió el PID entre las dos lecturas, los argumentos pertenecen a otro ejecutable.
        datos = datos_de_argv("/opt/bin/editor", ["node", "ClientePrivado.js"])
        self.assertEqual(v.argumento_del_guion(datos, ruta), "")

    def test_un_enlace_al_interprete_conserva_el_nombre_del_guion(self):
        with tempfile.TemporaryDirectory() as carpeta:
            for destino in ("python3.12", "Python.app/Contents/MacOS/Python"):
                with self.subTest(destino=destino):
                    real = Path(carpeta).resolve() / destino
                    real.parent.mkdir(parents=True, exist_ok=True)
                    real.touch()
                    enlace = Path(carpeta) / ("entorno-" + real.name) / "bin" / "python3"
                    enlace.parent.mkdir(parents=True)
                    enlace.symlink_to(real)
                    datos = datos_de_argv(enlace, ["python3", "-u", "/equipo/lector.py"])
                    guion = v.argumento_del_guion(datos, str(real))
                    self.assertEqual(guion, "/equipo/lector.py")
                    self.assertEqual(v.nombre_corto(str(real), guion), real.name.lower() + " lector.py")

    def test_python_app_aparece_como_python_y_protege_el_guion(self):
        app = "/opt/Python.framework/Versions/3.9/Resources/Python.app/Contents/MacOS/Python"
        otra = "/opt/Otra.app/Contents/MacOS/Python"
        guion = "/equipo/lector.py"
        sis = v.Sistema()
        salidas = {"pid=,ppid=,etime=,command=": "88 1 30:00 python3 ClientePrivado.py",
                   "pid=,ucomm=": "88 Python", "pid,mem,cpu": "PID MEM %CPU\n88 800M 0.0"}
        sis.correr = lambda args, **kw: salidas[args[-1]]
        for real, titulo, archivo, esperado in (
            (app, app, guion, "python lector.py"),
            (app, "Python ClientePrivado", guion, "python"),
            (app, app, "/equipo/ClientePrivado!.py", "python"),
            (otra, otra, guion, "python lector.py"),
            ("", "Python", guion, "python lector.py"),
        ):
            with self.subTest(real=real, titulo=titulo, archivo=archivo):
                datos = datos_de_argv(real or app, [titulo, "-u", archivo, "ClientePrivado"])
                with patch.object(v, "ruta_del_pid", return_value=real), \
                        patch.object(v, "argumento_del_pid", side_effect=lambda pid, ej: v.argumento_del_guion(datos, ej)):
                    enviado = self.pedido_de_prueba(sis.procesos())
                self.assertEqual(json.loads(enviado)["candidatos"][0]["nombre"], esperado)
                self.assertNotIn("ClientePrivado", enviado)

    def test_solo_el_ejecutable_o_el_nombre_del_primer_guion(self):
        for ejecutable, argumentos, nombre in (
            ("convertidor", ["contrato.pdf"], "convertidor"),
            ("python3", ["informe.py", "ClientePrivado"], "python3 informe.py"),
            ("PyThOn3.12", ["informe.py"], "python3.12 informe.py"),
            ("NoDe", ["lector.js"], "node lector.js"),
            ("MiEditor", ["lector.js"], "MiEditor"),
            ("node", ["--inspect", "/equipo/lector.mjs", "ClientePrivado.js"], "node lector.mjs"),
            ("node", ["--trace-warnings", "./lector.cjs"], "node lector.cjs"),
            ("bun", ["run", "./cliente.ts"], "bun"),
            ("deno", ["run", "archivo.ts"], "deno"),
            ("ruby", ["--verbose", "registro.rb", "ClientePrivado"], "ruby registro.rb"),
            ("perl", ["-w", "./equipo/lector.pl"], "perl lector.pl"),
            ("python3.11", ["/equipo/lector.py", "contrato.pdf"], "python3.11 lector.py"),
            ("python", ["tarea.py", "/privado/segunda.py"], "python tarea.py"),
            ("node", ["/equipo/Cliente Privado.js", "--port", "3000"], "node"),
            ("node", ["parte.js privada", "secreto.js"], "node"),
            ("node", ["lector🙂.js"], "node"),
            ("node", ["lector'privado'.js"], "node"),
            ("node", ["datos", "/privado/otro.js"], "node"),
            ("node", ["-v"], "node"),
            ("python3", ["--archivo=ClientePrivado.py", "contrato.pdf"], "python3"),
            ("nodejs", ["contrato.js"], "nodejs"),
        ):
            with self.subTest(argumentos=argumentos):
                self.assertEqual(self.nombre(ejecutable, [ejecutable] + argumentos,
                                             entorno=["AUTOR=/privado/ClientePrivado.js"]), nombre)

    def test_sin_ejecutable_confirmado_oculta_el_nombre_y_los_argumentos(self):
        for ejecutable, argumentos, esperado in (
            ("/Clientes Privados/herramientas/convertidor", ["contrato.pdf"], "convertidor"),
            (JBR, ["ClientePrivado", "--informe", "contrato.pdf"], "java"),
            ("/opt/Equipo Privado/bin/python3.12", ["-u", "/Clientes Privados/informe.py"], "python3.12 informe.py"),
            ("/opt/homebrew/bin/node", ["--inspect", "/equipo/servidor.js", "ClientePrivado.js"], "node servidor.js"),
        ):
            with self.subTest(ejecutable=ejecutable):
                self.assertEqual(v.nombre_corto(None, "ClientePrivado.js"), "?")
                self.assertEqual(v.nombre_corto("", "ClientePrivado.js"), "?")
                self.assertEqual(self.nombre(ejecutable, [ejecutable] + argumentos), esperado)

    def test_un_titulo_reescrito_no_llega_a_la_api(self):
        for titulo in ("servidor ClientePrivado contrato.pdf", "node ClientePrivado", "node ClientePrivado.js"):
            for ruta in ("/opt/bin/node", ""):
                with self.subTest(titulo=titulo, ruta=ruta):
                    sis = v.Sistema()
                    salidas = {"pid=,ppid=,etime=,command=": "80 1 30:00 " + titulo,
                               "pid=,comm=": "80 " + titulo, "pid=,ucomm=": "80 node" + " " * 12,
                               "pid,mem,cpu": "PID MEM %CPU\n80 800M 1.0"}
                    sis.correr = lambda args, **kw: salidas[args[-1]]
                    # El título entero ocupa argv[0], incluso cuando contiene espacios.
                    datos = datos_de_argv("/opt/bin/node", [titulo, "secreto.js"])
                    with patch.object(v, "ruta_del_pid", return_value=ruta, create=True), \
                            patch.object(v, "argumento_del_pid", create=True,
                                         side_effect=lambda pid, ejecutable: v.argumento_del_guion(datos, ejecutable)):
                        procesos = sis.procesos()
                    self.assertEqual(procesos[80]["ejecutable"], ruta or "node")
                    enviado = self.pedido_de_prueba(procesos)
                    self.assertEqual(json.loads(enviado)["candidatos"][0]["nombre"], "node")
                    for privado in ("ClientePrivado", "contrato.pdf", "secreto.js"):
                        self.assertNotIn(privado, enviado)

    def test_el_ejecutable_se_une_por_pid_y_sus_argumentos_no_llegan_a_la_api(self):
        ruta = "/opt/Mis Programas/Motor local"
        sis = v.Sistema()
        salidas = {
            "pid=,ppid=,etime=,command=": "88 1 30:00 %s contrato.pdf\n89 1 40:00 python3 informe.py ClientePrivado\n"
                                        "90 1 40:00 %s diario.docx\n91 1 40:00 dato.conf argumento\n" % (ruta, JBR),
            "pid=,ucomm=": "90 java\n 89 python3\n",
            "pid,mem,cpu": "PID MEM %CPU\n88 800M 1.0\n89 750M 0.0\n90 700M 0.0\n91 650M 1.0\n",
        }
        sis.correr = lambda args, **kw: salidas[args[-1]]
        with patch.object(v, "ruta_del_pid", side_effect=lambda pid: {88: ruta, 90: JBR}.get(pid, "")), \
                patch.object(v, "argumento_del_pid", return_value="informe.py"):
            procesos = sis.procesos()
        cuerpo = json.loads(self.pedido_de_prueba(procesos))
        self.assertEqual([c["nombre"] for c in cuerpo["candidatos"]], ["Motor local", "python3 informe.py", "java", "?"])
        for privado in ("contrato.pdf", "ClientePrivado", "diario.docx", "dato.conf", "/opt/", "/Applications/"):
            self.assertNotIn(privado, str(cuerpo))


class CompilacionDeAndroid(unittest.TestCase):
    def test_pgrep_busca_el_jar_y_distingue_al_cliente_de_los_daemons(self):
        sis = v.Sistema()
        for comando, hay_cliente in ((CLIENTE_GRADLE_9, True), (JBR + " -jar /p/gradle-wrapper.jar build", True),
                                    (DAEMON_GRADLE_9, False), (DAEMON_GRADLE_9 + " -Dorg.gradle.appname=gradlew", False),
                                    (DAEMON_GRADLE_9.replace(" -cp ", " -cp gradle-wrapper.jar:"), False),
                                    (KOTLIN + " gradle-wrapper.jar", False)):
            with self.subTest(comando=comando), patch.object(sis, "correr", return_value="42 " + comando) as correr:
                self.assertEqual(sis.actividad_de_desarrollo()["gradle"], hay_cliente)
                args = correr.call_args.args[0]
                self.assertEqual(args[:2], ["/usr/bin/pgrep", "-fl"])
                self.assertIn(r"gradle-wrapper\.jar", args[2])

    def test_java_enlazado_con_espacios_reconoce_y_revalida_la_clase_principal(self):
        with tempfile.TemporaryDirectory() as carpeta:
            real = Path(carpeta).resolve() / "JDK real/bin/java"
            real.parent.mkdir(parents=True)
            real.touch()
            enlace = real.parents[2] / "java de prueba"
            enlace.symlink_to(real.parents[1])
            java = str(enlace / "bin/java")
            gradle = "org.gradle.launcher.daemon.bootstrap.GradleDaemon"
            kotlin = "org.jetbrains.kotlin.daemon.KotlinCompileDaemon"
            for clase, esperado in ((gradle, "Ayudante de Gradle"), (kotlin, "Ayudante de Kotlin"),
                                    ("Editor", None)):
                with self.subTest(clase=clase):
                    # El nombre de la clase también puede aparecer en el classpath o después de la clase real.
                    argv = [java, "-cp", "/Mi proyecto/" + gradle, clase, gradle]
                    datos = datos_de_argv(real, argv)
                    comando = " ".join(argv)
                    salidas = {"pid=,ppid=,etime=,command=": "42 1 02:00:00 " + comando,
                               "pid,mem,cpu": "PID MEM %CPU\n42 400M 0.0", "command=": comando}
                    sis = v.Sistema()
                    sis.correr = lambda args, **kw: salidas[args[-1]]
                    with patch.object(v, "ruta_del_pid", return_value=str(real)), \
                            patch.object(v, "datos_de_argumentos_del_pid", create=True, return_value=datos) as leer, \
                            patch.object(v.os, "kill") as detener:
                        acciones = v.regla_gradle(sis.procesos(), cfg())
                        self.assertEqual([a["nombre"] for a in acciones], [esperado] if esperado else [])
                        self.assertEqual(sis.terminar_pid(42), bool(esperado))
                        if esperado:
                            detener.assert_called_once_with(42, v.signal.SIGTERM)
                        else:
                            detener.assert_not_called()
                        detener.reset_mock()
                        leer.return_value = b""  # Si ya no se puede verificar, descarta la identificación anterior.
                        self.assertFalse(sis.terminar_pid(42))
                        detener.assert_not_called()

    def test_la_suma_de_cpu_o_un_ejecutor_de_pruebas_renuevan_el_margen(self):
        trabajador = "java worker.org.gradle.process.internal.worker.GradleWorkerMain"
        persistente = trabajador + " Gradle Worker Daemon 3"
        for cpu, comando in ((1.0, "proceso hijo"), (1.0, persistente), (0.0, trabajador + " Gradle Test Executor 2")):
            with self.subTest(comando=comando):
                procesos = tabla(proc(22, KOTLIN), proc(23, GRADLE, cpu=0.8),
                                 proc(24, "java", cpu=0.7, ppid=23), proc(25, comando, cpu=cpu, ppid=24))
                estado = {}
                self.assertEqual(v.regla_gradle(procesos, cfg(), estado, AHORA - 60), [])
                self.assertEqual(v.regla_gradle(procesos, cfg(), estado, AHORA), [])
                self.assertEqual(estado["ultima_compilacion_gradle"], AHORA)
                # Termina el trabajo, pero queda el ayudante a la espera de otra compilación.
                procesos[25].update(comando=persistente, cpu=0.0)
                self.assertEqual(v.regla_gradle(procesos, cfg(), estado, AHORA + 9 * 60), [])
                acciones = v.regla_gradle(procesos, cfg(), estado, AHORA + 10 * 60)
                self.assertEqual([a["pid"] for a in acciones], [22, 23])
                self.assertEqual(estado["ultima_compilacion_gradle"], AHORA)
                procesos[25]["medido"] = False
                acciones = v.regla_gradle(procesos, cfg(), estado, AHORA + 11 * 60)
                self.assertEqual([a["pid"] for a in acciones], [22])

    def test_trabajador_persistente_en_el_umbral_no_prolonga_la_espera(self):
        procesos = tabla(proc(23, GRADLE, cpu=0.7),
                         proc(24, "java worker.org.gradle.process.internal.worker.GradleWorkerMain Gradle Worker Daemon",
                              cpu=1.0, ppid=23),
                         proc(25, "proceso hijo", cpu=0.3, ppid=24))
        estado = {}
        acciones = v.regla_gradle(procesos, cfg(), estado, AHORA)
        self.assertEqual([a["pid"] for a in acciones], [23])
        self.assertNotIn("ultima_compilacion_gradle", estado)
        procesos[25]["cpu"] += 0.1
        self.assertEqual(v.regla_gradle(procesos, cfg(), estado, AHORA), [])
        self.assertEqual(estado["ultima_compilacion_gradle"], AHORA)

    def test_pide_java_y_la_clase_completa_como_palabra(self):
        clase = "org.gradle.launcher.daemon.bootstrap.GradleDaemon"
        procesos = tabla(proc(20, GRADLE), proc(21, KOTLIN),
                         proc(22, "editor /docs/GradleDaemon.java"),
                         proc(23, "editor java " + clase),
                         proc(24, JBR + " -Darchivo=" + clase),
                         proc(25, JBR + " " + clase + ".java"),
                         proc(26, JBR + " KotlinCompileDaemon"),
                         proc(27, JBR + " editor.Main " + clase),
                         proc(28, JBR + " -jar editor.jar " + clase),
                         proc(29, JBR + " -cp " + clase + " editor.Main"))
        acciones = v.regla_gradle(procesos, cfg())
        self.assertEqual([(a["pid"], a["nombre"]) for a in acciones],
                         [(20, "Ayudante de Gradle"), (21, "Ayudante de Kotlin")])

    def test_se_comprueba_de_nuevo_antes_de_pararlo(self):
        sis = v.Sistema()
        for ruta, comando, esperado in (("/opt/editor", "editor java " + GRADLE, False),
                                        (JBR, JBR + " -Darchivo=GradleDaemon.java", False),
                                        (JBR, KOTLIN, True)):
            with self.subTest(comando=comando), patch.object(v.os, "kill") as detener:
                salidas = {"ucomm=": os.path.basename(ruta), "command=": comando}
                sis.correr = lambda args, **kw: salidas[args[-1]]
                with patch.object(v, "ruta_del_pid", return_value=ruta):
                    self.assertEqual(sis.terminar_pid(20), esperado)
                if esperado:
                    detener.assert_called_once_with(20, v.signal.SIGTERM)
                else:
                    detener.assert_not_called()


class ProcesosSinMedir(unittest.TestCase):
    def test_una_muestra_parcial_protege_solo_al_arbol_con_cpu_desconocida(self):
        sims = [{"udid": UDID, "nombre": "iPad"}]
        for padre, daemons, simuladores in ((22, [], [UDID]), (23, [22], [])):
            with self.subTest(padre=padre):
                procesos = tabla(proc(22, GRADLE), proc(23, LAUNCHD_SIM),
                                 dict(proc(24, "ayudante", ppid=padre), medido=False))
                self.assertEqual([a["pid"] for a in v.regla_gradle(procesos, cfg())], daemons)
                self.assertEqual([a["udid"] for a in v.regla_simulador(procesos, sims, {}, cfg(), AHORA)],
                                 simuladores)

    def test_sin_muestra_de_cpu_no_detiene_gradle_ni_apaga_simuladores(self):
        sis = v.Sistema()
        salidas = {
            "pid=,ppid=,etime=,command=": "22 1 01:30:00 %s\n23 1 01:30:00 %s\n" % (GRADLE, LAUNCHD_SIM),
            "pid=,ucomm=": "",
            "pid,mem,cpu": "",
        }
        sis.correr = lambda args, **kw: salidas[args[-1]]
        rutas = patch.object(v, "ruta_del_pid", side_effect={22: JBR, 23: "launchd_sim"}.__getitem__)
        rutas.start()
        self.addCleanup(rutas.stop)
        sims = [{"udid": UDID, "nombre": "iPad"}]
        procesos = sis.procesos()
        self.assertEqual(v.regla_gradle(procesos, cfg()), [])
        self.assertEqual(v.regla_simulador(procesos, sims, {}, cfg(), AHORA), [])
        self.assertFalse(any(p["medido"] for p in procesos.values()))
        salidas["pid,mem,cpu"] = "PID MEM %CPU\n22 500M 0.0\n23 200M 0.0\n"
        procesos = sis.procesos()
        self.assertEqual([a["pid"] for a in v.regla_gradle(procesos, cfg())], [22])
        self.assertEqual([a["udid"] for a in v.regla_simulador(procesos, sims, {}, cfg(), AHORA)], [UDID])


class ConfigConError(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        raiz = Path(carpeta.name)
        self.config = raiz / "config.json"
        self.estado = raiz / "estado.json"
        self.pausa = raiz / "pausa.json"
        self.sis = SistemaFalso([MEM_BIEN], apps=[app("Notas", "notas.id", 7, al_frente=True)])
        cambios = patch.multiple(v, RUTA_CONFIG=self.config, RUTA_ESTADO=self.estado,
                                 RUTA_PAUSA=self.pausa, RUTA_LOG=raiz / "registro",
                                 Sistema=lambda: self.sis, hay_credencial=lambda: False)
        cambios.start()
        self.addCleanup(cambios.stop)

    def orden(self, *args):
        salida = StringIO()
        with redirect_stdout(salida):
            codigo = v.principal(["vigilante.py"] + list(args))
        return codigo, salida.getvalue().strip()

    def test_tras_reparar_la_config_los_simuladores_recuperan_el_margen_de_uso(self):
        prueba = "xcodebuild test -scheme Musica -destination id=" + UDID
        raiz = proc(100, LAUNCHD_SIM, minutos=200)
        otra_raiz = proc(101, LAUNCHD_SIM.replace(UDID, OTRO_UDID), minutos=200)
        self.sis._sims = [{"udid": UDID, "nombre": "iPad"}, {"udid": OTRO_UDID, "nombre": "iPhone"}]
        self.sis._procesos = tabla(raiz, otra_raiz, proc(200, prueba))
        self.sis.actividad = {"pruebas_ios": True, "comandos_pruebas": [prueba], "gradle": False}
        self.estado.write_text(json.dumps({"sim_ultimo_uso": {u: AHORA - 90 * 60 for u in (UDID, OTRO_UDID)}}))
        self.config.write_text("{")
        self.assertEqual(self.orden("tick")[0], 0)
        self.sis._procesos = tabla(raiz, otra_raiz)
        self.sis.actividad = {"pruebas_ios": False, "gradle": False}
        self.config.write_text("{}")
        recuperado = AHORA + 60
        with patch.object(self.sis, "ahora", return_value=recuperado) as reloj:
            self.assertEqual(self.orden("tick")[0], 0)
            self.assertEqual(self.sis.hizo("apagar_simulador"), [])
            reloj.return_value = recuperado + 29 * 60
            self.assertEqual(self.orden("tick")[0], 0)
            self.assertEqual(self.sis.hizo("apagar_simulador"), [])
            reloj.return_value = recuperado + 30 * 60
            self.assertEqual(self.orden("tick")[0], 0)
            self.assertCountEqual([u for _, u in self.sis.hizo("apagar_simulador")], [UDID, OTRO_UDID])

    def test_tras_reparar_la_config_se_respetan_los_margenes_de_gradle_y_pruebas_sin_destino(self):
        self.sis.memorias = [MEM_MAL]
        self.sis._procesos = tabla(proc(40, GRADLE, minutos=90))
        self.sis.actividad = {"pruebas_ios": True, "comandos_pruebas": ["xcodebuild test"], "gradle": True}
        self.config.write_text("{")
        self.assertEqual(self.orden("tick")[0], 0)
        self.sis.actividad = {"pruebas_ios": False, "gradle": False}
        self.config.write_text('{"claude": {"activo": false}, "minutos_entre_revisiones": 0}')
        recuperado = AHORA + 60
        with patch.object(self.sis, "ahora", return_value=recuperado) as reloj:
            self.assertEqual(self.orden("tick")[0], 0)
            reloj.return_value = recuperado + 9 * 60
            self.assertEqual(self.orden("tick")[0], 0)
            self.assertEqual(self.sis.hizo("terminar_pid"), [])
            reloj.return_value = recuperado + 10 * 60
            self.assertEqual(self.orden("tick")[0], 0)
            self.assertEqual(self.sis.hizo("terminar_pid"), [("terminar_pid", 40)])
            reloj.return_value = recuperado + 14 * 60
            self.sis._procesos = {}
            self.assertEqual(self.orden("tick")[0], 0)
            self.assertEqual(self.sis.mediciones_de_disco, 0)
            reloj.return_value = recuperado + 15 * 60
            self.assertEqual(self.orden("tick")[0], 0)
            self.assertEqual(self.sis.mediciones_de_disco, 1)

    def test_solo_el_archivo_ausente_usa_los_ajustes_de_fabrica(self):
        self.assertEqual(v.cargar_config(self.config), v.CONFIG_BASE)
        for contenido in ('{\n"claude": {},\n}', '{"claude": {"activo": NaN}}', "[]", "null", '""'):
            with self.subTest(contenido=contenido):
                self.config.write_text(contenido)
                ajustes = v.cargar_config(self.config)
                self.assertTrue(ajustes["_error_config"])
                if "\n" in contenido:
                    self.assertIn("sobra una coma al final de la línea 2", ajustes["_error_config"])
                self.assertFalse(ajustes["claude"]["activo"])
                self.assertFalse(ajustes["apps"]["cerrar"])
                self.assertFalse(any(ajustes["reglas"].values()))
                self.assertFalse(ajustes["simulador_sin_presion"])
        self.config.write_text("{}")
        self.assertTrue(v.cargar_config(self.config)["claude"]["activo"])

    def test_tick_anota_una_vez_cada_error_y_se_recupera(self):
        with patch.object(v, "ciclo", side_effect=AssertionError("revisó con ajustes dañados")):
            for contenido in ("{", "{", "[]", "[]"):
                self.config.write_text(contenido)
                self.assertEqual(self.orden("tick")[0], 0)
        self.assertEqual(len(self.sis.notas), 2)
        self.assertNotEqual(self.sis.notas[0], self.sis.notas[1])
        for nota in self.sis.notas:
            self.assertIn("Tu config.json tiene un error", nota)
            self.assertIn("No hago nada hasta que lo arregles.", nota)
        self.assertEqual(json.loads(self.estado.read_text())["ultimo_frente"]["notas.id"], AHORA)
        self.config.write_text("{}")
        with patch.object(v, "ciclo", wraps=v.ciclo) as revision:
            self.assertEqual(self.orden("tick")[0], 0)
            revision.assert_called_once()
        self.config.write_text("[]")
        self.assertEqual(self.orden("tick")[0], 0)
        self.assertEqual(self.sis.notas[-1], self.sis.notas[-2])
        self.assertEqual(len(self.sis.notas), 3)

    def test_ninguna_orden_de_ajustes_pisa_el_archivo_danado(self):
        contenido = '{\n  "mi_ajuste": true,\n}'
        self.config.write_text(contenido)
        with patch.object(dk, "principal", side_effect=AssertionError("intentó cambiar el disco")):
            for args in (("interruptor", "claude"), ("interruptor", "claude", "si"),
                         ("disco", "ajuste", "dias_proyecto", "45", "--json"),
                         ("disco", "carpeta", "agregar", "/prueba", "--json")):
                with self.subTest(args=args):
                    codigo, salida = self.orden(*args)
                    self.assertEqual(codigo, 1)
                    mensaje = json.loads(salida)["error"] if "--json" in args else salida
                    self.assertIn("config.json", mensaje)
                    self.assertIn("sobra una coma al final de la línea 2", mensaje)
                    self.assertEqual(self.config.read_text(), contenido)

    def test_panel_informa_el_error_y_lo_quita_al_corregirlo(self):
        self.sis.total_gb = lambda: 16
        self.sis.procesos = lambda con_cpu=False: {}
        self.config.write_text("[1]")
        codigo, salida = self.orden("panel")
        self.assertEqual(codigo, 0)
        panel = json.loads(salida)
        self.assertEqual(panel["error_config"], v.cargar_config(self.config)["_error_config"])
        self.assertFalse(panel["consulta"])
        self.assertFalse(panel["cierre"])
        self.config.write_text("{}")
        self.assertIsNone(json.loads(self.orden("panel")[1])["error_config"])

    def test_cargar_json_respeta_el_tipo_y_reanudar_admite_archivos_de_otro_tipo(self):
        self.pausa.write_text('["hasta"]')
        self.estado.write_text("null")
        self.assertEqual(v.cargar_json(self.pausa, {}), {})
        self.assertEqual(v.cargar_json(self.pausa, []), ["hasta"])
        self.assertEqual(v.cargar_json(self.estado, {}), {})
        self.assertEqual(self.orden("reanudar")[0], 0)
        self.assertFalse(self.pausa.exists())

    def test_la_coma_sobrante_se_identifica_en_objetos_y_listas(self):
        for texto, linea, tipo in (('{\n "claude": {},\n}', 2, "object"),
                                   ('{\n "lista": [\n  1,\n ]\n}', 3, "array")):
            with self.subTest(texto=texto):
                self.config.write_text(texto)
                error = v.cargar_config(self.config)["_error_config"]
                self.assertEqual(error, "sobra una coma al final de la línea %d" % linea)
                # En Python 3.13 el lector apunta directamente a la coma.
                en_la_coma = json.JSONDecodeError("Illegal trailing comma before end of " + tipo, texto, texto.index(","))
                with patch.object(v.json, "loads", side_effect=en_la_coma):
                    self.assertEqual(v.cargar_config(self.config)["_error_config"], error)

    def test_lee_config_con_bom_y_explica_vacios_y_mayusculas(self):
        self.config.write_text('{"notificaciones": false}', encoding="utf-8-sig")
        self.assertIs(v.cargar_config(self.config)["notificaciones"], False)
        for texto, motivo in (("", "está vacío"), (" \n ", "está vacío"),
                              ('{"x": True}', "escribe true en minúsculas"),
                              ('{"x": [False]}', "escribe false en minúsculas"),
                              ('{"x": None}', "escribe null en minúsculas")):
            with self.subTest(texto=texto):
                self.config.write_text(texto)
                self.assertIn(motivo, v.cargar_config(self.config)["_error_config"])
        self.config.write_text('{"ejemplo": "True o None"}')
        self.assertEqual(v.leer_ajustes_propios(self.config)["ejemplo"], "True o None")

    def test_doble_coma_y_errores_junto_a_comas_validas(self):
        for texto, lugar, motivo in (
            ('{"a":1,\n  ,"b":2}', "línea 2, columna 3", "sobra la coma"),
            ('{"lista":[1,\n  ,2]}', "línea 2, columna 3", "sobra la coma"),
            ('{"nombre":"a,b", sin_comillas:1}', "línea 1, columna 18", "se esperaba un nombre entre comillas"),
            ('{"a":1 "b":2}', "línea 1, columna 8", "falta una coma entre los valores"),
            ('{"lista":[1, }', "línea 1, columna 14", "falta un valor"),
        ):
            with self.subTest(texto=texto):
                self.config.write_text(texto)
                error = v.cargar_config(self.config)["_error_config"]
                self.assertIn(lugar, error)
                self.assertIn(motivo, error)

    def test_liberar_estado_y_revisar_explican_por_que_no_actuan(self):
        self.config.write_text("{")
        with patch.object(v, "ciclo", side_effect=AssertionError("hizo una revisión")):
            for args in (("estado",), ("revisar", "--consultar"), ("liberar",), ("liberar", "--simular")):
                with self.subTest(args=args):
                    codigo, salida = self.orden(*args)
                    self.assertEqual(codigo, 1)
                    if args[0] == "liberar":
                        datos = json.loads(salida)
                        self.assertEqual((datos["liberado_mb"], datos["disco_mb"]), (0, 0))
                        self.assertEqual([l["tipo"] for l in datos["lineas"]], ["error"])
                        salida = datos["lineas"][0]["texto"]
                    self.assertIn("config.json", salida)
                    self.assertIn("línea", salida)

    def test_disco_con_config_danada_no_analiza_no_borra_y_permite_leer_el_informe(self):
        self.config.write_text("{")
        with patch.object(dk, "principal", return_value=0) as delegado, \
                patch.object(v, "revision_de_disco", side_effect=AssertionError("inició una limpieza")):
            for args in ((), ("--simular",), ("analizar",), ("analizar", "--json"),
                         ("aplicar", "seguro"), ("aplicar", "seguro", "--json")):
                with self.subTest(args=args):
                    codigo, salida = self.orden("disco", *args)
                    self.assertEqual(codigo, 1)
                    if "--json" in args:
                        datos = json.loads(salida)
                        if args[0] == "analizar":
                            salida = datos["error"]
                        else:
                            self.assertEqual((datos["liberado_mb"], datos["papelera_mb"]), (0, 0))
                            self.assertEqual([l["tipo"] for l in datos["lineas"]], ["error"])
                            salida = datos["lineas"][0]["texto"]
                    self.assertIn("config.json", salida)
                    delegado.assert_not_called()
            self.assertEqual(self.orden("disco", "informe", "--json")[0], 0)
            delegado.assert_called_once()
            self.assertEqual(delegado.call_args.args[0], ["informe", "--json"])

    def test_ajustes_de_disco_entregan_el_error_con_el_formato_de_la_ventana(self):
        self.config.write_text("[42]")
        with patch.object(dk, "Disco", return_value=SimpleNamespace(carpeta=self.config.parent)):
            for args in (("ajustes",), ("ajuste", "dias_proyecto", "45"), ("carpeta", "quitar", "~/Documents")):
                with self.subTest(args=args):
                    codigo, salida = self.orden("disco", *args, "--json")
                    self.assertEqual(codigo, 0 if args[0] == "ajustes" else 1)
                    datos = json.loads(salida)
                    self.assertIn("config.json", datos["error"])
                    self.assertEqual(datos["numeros"], {})
                    self.assertEqual(datos["de_fabrica"], {k: dk.CONFIG_DISCO[k] for k in dk.AJUSTABLES})
                    self.assertIs(datos["comprobar_en_linea"], False)
                    self.assertIs(datos["cambiado"], False)
                    self.assertEqual(datos["carpetas"], [])
            codigo, salida = self.orden("disco", "ajustes")
            self.assertEqual(codigo, 0)
            self.assertIn("config.json", salida)


class EscrituraAtomica(unittest.TestCase):
    def test_dos_escrituras_solapadas_tienen_temporales_independientes(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "estado.json"
            reemplazar = os.replace
            temporales = []

            def solapar(temporal, destino):
                temporales.append(Path(temporal))
                if len(temporales) == 1:
                    v.guardar_json(ruta, {"turno": 2})
                    self.assertEqual(json.loads(ruta.read_text()), {"turno": 2})
                reemplazar(temporal, destino)

            with patch.object(os, "replace", side_effect=solapar), \
                    patch.object(Path, "replace", autospec=True, side_effect=solapar):
                v.guardar_json(ruta, {"turno": 1})
            self.assertEqual(len(set(temporales)), 2)
            self.assertTrue(all(t.parent == ruta.parent for t in temporales))
            self.assertEqual(json.loads(ruta.read_text()), {"turno": 1})
            self.assertEqual(list(ruta.parent.iterdir()), [ruta])

    def test_un_fallo_conserva_el_original_y_quita_el_temporal(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "estado.json"
            ruta.write_text('{"original": true}')
            with patch.object(os, "replace", side_effect=OSError("sin espacio")), \
                    patch.object(Path, "replace", side_effect=OSError("sin espacio")):
                with self.assertRaises(OSError):
                    v.guardar_json(ruta, {"nuevo": True})
            with self.assertRaises(TypeError):
                v.guardar_json(ruta, {"no_serializable": object()})
            self.assertEqual(ruta.read_text(), '{"original": true}')
            self.assertEqual(list(ruta.parent.iterdir()), [ruta])


class DestinosDePruebas(unittest.TestCase):
    def test_todos_los_destinos_y_rutas_quedan_protegidos_y_tienen_proyecto(self):
        for comando in (
            "xcodebuild test -scheme Musica -destination id=%s -destination=id=%s -destination-timeout 60",
            "/Devices/%s/Musica-Runner.app/XCTRunner -scheme Musica /Devices/%s/data/",
            "/Devices/%s/Musica-Runner.app/XCTRunner -scheme Musica -destination id=%s",
        ):
            comando = comando % (UDID.lower(), OTRO_UDID)
            with self.subTest(comando=comando):
                self.assertEqual(v.simuladores_con_pruebas([comando]), ({UDID, OTRO_UDID}, False))
                procesos = tabla(proc(10, comando))
                for identificador in (UDID, OTRO_UDID):
                    self.assertEqual(v.proyecto_de_simulador(procesos, identificador), "Musica")

    def test_un_destino_sin_id_protege_a_todos(self):
        comando = ("xcodebuild test -destination platform=iOS,id=%s -destination platform=iOS,name=iPhone "
                   "-resultBundlePath /Devices/%s/Resultados") % (UDID, UDID)
        self.assertEqual(v.simuladores_con_pruebas([comando]), ({UDID}, True))


class ApagadoComprobado(unittest.TestCase):
    def test_solo_confirma_el_udid_pedido_en_estado_apagado(self):
        def lista(identificador, estado):
            return json.dumps({"devices": {"iOS": [{"udid": identificador, "state": estado}]}})

        for salida, esperado in (
            ("", False), ("error", False), ("{}", False), ('{"devices": {}}', False),
            (lista(OTRO_UDID, "Shutdown"), False), (lista(UDID, "Booted"), False),
            (lista(UDID, "Shutting Down"), False), (lista(UDID.lower(), "Shutdown"), True),
        ):
            with self.subTest(salida=salida):
                sis = v.Sistema()
                llamadas = []

                def correr(args, timeout):
                    llamadas.append(args[2])
                    return salida if args[2] == "list" else ""

                sis.correr = correr
                self.assertEqual(sis.apagar_simulador(UDID), esperado)
                self.assertEqual(llamadas, ["shutdown", "list"])

    def test_registro_aviso_y_panel_explican_que_falta_confirmacion(self):
        sis = SistemaFalso([MEM_BIEN], tabla(proc(100, LAUNCHD_SIM, mem=500)),
                           sims=[{"udid": UDID, "nombre": "iPad"}])
        sis.apagar_simulador = lambda udid: False
        estado = {"sim_ultimo_uso": {UDID: AHORA - 90 * 60}}
        informe = v.ciclo(sis, cfg(), estado)
        v.informar(sis, cfg(), informe, estado)
        resumen = v.resumen_amigable(informe)
        self.assertFalse(informe["acciones"][0]["hecho"])
        self.assertEqual(resumen["liberado_mb"], 0)
        mensaje = "No pude confirmar que se apagara el simulador «iPad»."
        self.assertEqual(sis.notas[0], "[regla] " + mensaje)
        self.assertEqual(sis.avisos[0], ("Aligera", mensaje))
        self.assertEqual(resumen["lineas"][0], {"tipo": "aviso", "texto": mensaje})


class LimpiezaDeSimuladoresDisco(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        raiz = Path(tmp.name)
        for clave, ruta in (("CARPETA_SIMULADORES", raiz / "Devices"), ("RUTA_PAUSA", raiz / "pausa.json")):
            self.addCleanup(setattr, v, clave, getattr(v, clave))
            setattr(v, clave, ruta)
        self.carpeta = v.CARPETA_SIMULADORES / UDID
        self.fondos, self.registros = [self.carpeta.joinpath("data", *partes) for partes in v.BASURA_DE_SIMULADOR]
        for ruta in (self.fondos, self.registros):
            ruta.mkdir(parents=True)
            (ruta / "archivo").write_bytes(b"datos")
        self.sis = SistemaConDisco()
        self.sis.tam_carpeta_mb = lambda ruta: 1.0
        self.escribir_estado(v.SIMULADOR_APAGADO)

    def escribir_estado(self, estado):
        (self.carpeta / "device.plist").write_bytes(plistlib.dumps({"UDID": UDID, "state": estado}))

    def test_salta_el_enlace_en_devices_tanto_al_medir_como_al_limpiar(self):
        fuera = self.carpeta.parent.parent / "ajeno"
        self.carpeta.rename(fuera)
        self.carpeta.symlink_to(fuera, target_is_directory=True)
        lista = self.sis.simuladores_apagados()
        liberado = self.sis.limpiar_simulador(UDID)
        self.assertEqual((lista, liberado), ([], 0))
        self.assertTrue((self.fondos / "archivo").exists())
        self.assertTrue((self.registros / "archivo").exists())

    def comprobar_cambio_durante_medicion(self, ruta_del_cambio, cambiar):
        def medir(ruta):
            if ruta == ruta_del_cambio:
                cambiar()
            return 1.0

        self.sis.tam_carpeta_mb = medir
        liberado = self.sis.limpiar_simulador(UDID)
        self.assertEqual(liberado, 0 if ruta_del_cambio == self.fondos else 1)
        self.assertEqual((self.fondos / "archivo").exists(), ruta_del_cambio == self.fondos)
        self.assertTrue((self.registros / "archivo").exists())

    def test_una_pausa_durante_la_primera_medicion_impide_ambos_borrados(self):
        self.comprobar_cambio_durante_medicion(
            self.fondos, lambda: v.RUTA_PAUSA.write_text(json.dumps({"hasta": AHORA + 60})))

    def test_se_detiene_si_el_plist_cambia_antes_del_segundo_borrado(self):
        self.comprobar_cambio_durante_medicion(self.registros, lambda: self.escribir_estado(3))

    def test_se_detiene_si_aparece_el_proceso_antes_del_segundo_borrado(self):
        self.comprobar_cambio_durante_medicion(self.registros, lambda: self.sis.encendidos.add(UDID))


class MedicionParcialYPausaDisco(unittest.TestCase):
    def test_du_con_una_carpeta_ilegible_conserva_el_tamano_que_si_pudo_medir(self):
        parcial = SimpleNamespace(returncode=1, stdout="3072\t/carpeta\n")
        with patch.object(v.subprocess, "run", return_value=parcial):
            self.assertEqual(v.Sistema().tam_carpeta_mb("/carpeta"), 3.0)

    def test_la_orden_en_pausa_avisa_antes_de_medir_o_limpiar(self):
        with tempfile.TemporaryDirectory() as base:
            base = Path(base)
            pausa = base / "pausa.json"
            pausa.write_text(json.dumps({"hasta": AHORA + 60}))
            for opciones in ([], ["--simular"]):
                with self.subTest(opciones=opciones):
                    sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
                    with patch.object(v, "Sistema", return_value=sis), patch.object(v, "cargar_config", return_value=cfg()), \
                            patch.object(v, "RUTA_ESTADO", base / "estado.json"), patch.object(v, "RUTA_PAUSA", pausa), \
                            patch.object(sis, "memoria", wraps=sis.memoria) as memoria, redirect_stdout(StringIO()) as salida:
                        self.assertEqual(v.principal(["vigilante.py", "disco"] + opciones), 0)
                    self.assertIn("en pausa", salida.getvalue())
                    self.assertEqual((sis.mediciones_de_disco, sis.hizo("limpiar_simulador")), (0, []))
                    memoria.assert_not_called()


# ------------------------------------------------- disco de los simuladores

def apagado(udid=UDID, nombre="Finanzas iPad Air 11 M", minutos=120.0, basura=22_500.0):
    return {"udid": udid, "nombre": nombre, "minutos_apagado": minutos, "basura_mb": basura}


class ReglaDiscoSimuladores(unittest.TestCase):
    def test_limpia_el_apagado_con_mucha_basura(self):
        acciones = v.regla_disco_simuladores([apagado()], set(), cfg())
        self.assertEqual(len(acciones), 1)
        a = acciones[0]
        self.assertEqual((a["tipo"], a["udid"], a["disco_mb"], a["mem_mb"], a["origen"]),
                         ("limpiar_simulador", UDID, 22_500, 0, "regla"))
        self.assertEqual(a["nombre"], "Simulador «Finanzas iPad Air 11 M»")
        self.assertEqual(a["motivo"], "apagado hace 2 h: fondos de pantalla y registros acumulados")

    def test_no_toca_el_recien_apagado(self):
        # 29 min: puede ser la pausa entre dos corridas de pruebas de un chat
        self.assertEqual(v.regla_disco_simuladores([apagado(minutos=29)], set(), cfg()), [])
        self.assertEqual(len(v.regla_disco_simuladores([apagado(minutos=30)], set(), cfg())), 1)

    def test_no_toca_el_que_tiene_poca_basura(self):
        self.assertEqual(v.regla_disco_simuladores([apagado(basura=1023)], set(), cfg()), [])
        self.assertEqual(len(v.regla_disco_simuladores([apagado(basura=1024)], set(), cfg())), 1)
        self.assertEqual(len(v.regla_disco_simuladores([apagado(basura=300)], set(), cfg(disco_sim_min_mb=200))), 1)

    def test_no_toca_el_que_xcode_esta_por_encender(self):
        # xcodebuild ya corre con -destination id=<este>: está apagado solo un instante más
        otro = apagado(udid=OTRO_UDID, nombre="iPhone 17")
        acciones = v.regla_disco_simuladores([apagado(), otro], {UDID}, cfg())
        self.assertEqual([a["udid"] for a in acciones], [OTRO_UDID])
        self.assertEqual(v.regla_disco_simuladores([apagado(udid=UDID.lower())], {UDID}, cfg()), [])

    def test_regla_apagada(self):
        self.assertEqual(v.regla_disco_simuladores([apagado()], set(), cfg(reglas={"disco_simuladores": False})), [])

    def test_de_fabrica_viene_encendida_y_con_umbrales_prudentes(self):
        self.assertTrue(v.CONFIG_BASE["reglas"]["disco_simuladores"])
        self.assertGreaterEqual(v.CONFIG_BASE["disco_sim_min_mb"], 1024)
        self.assertGreaterEqual(v.CONFIG_BASE["disco_sim_minutos_apagado"], 30)
        # los 30 min apagado cubren de sobra la pausa que protege a los simuladores encendidos
        self.assertGreaterEqual(v.CONFIG_BASE["disco_sim_minutos_apagado"], v.CONFIG_BASE["simulador_minutos_sin_pruebas"])

    def test_solo_se_borran_fondos_y_registros(self):
        # Ni las apps y sus datos (Containers) ni los recursos descargados (MobileAsset).
        self.assertEqual(v.BASURA_DE_SIMULADOR, (("Library", "Application Support", "PRBPosterExtensionDataStore"),
                                                 ("var", "db", "diagnostics")))


class LimpiezaDeDisco(unittest.TestCase):
    """El paso de disco dentro de la revisión de cada minuto."""

    def nunca(self):
        self.fail("no debía consultar a Claude")

    def test_limpia_aunque_sobre_memoria_y_no_vuelve_a_medir_enseguida(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado(), apagado(OTRO_UDID, "iPhone 17", basura=40)])
        estado = {}
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.hizo("limpiar_simulador"), [("limpiar_simulador", UDID)])   # el de 40 MB no
        self.assertEqual(estado["ultima_limpieza_disco"], AHORA)
        self.assertTrue(informe["revisado"])
        self.assertEqual([(a["tipo"], a["hecho"], a["disco_mb"]) for a in informe["acciones"]],
                         [("limpiar_simulador", True, 22_500)])
        self.assertNotIn(("procesos",), sis.llamadas)   # sin presión sigue sin pagar las muestras de top
        # un minuto después no vuelve a medir
        v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.mediciones_de_disco, 1)
        # pasadas las horas, sí
        estado["ultima_limpieza_disco"] = AHORA - 6 * 3600
        v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.mediciones_de_disco, 2)

    def test_anota_lo_que_de_verdad_se_libero(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        sis.limpieza_libera = 21_000.4
        informe = v.ciclo(sis, cfg(), {}, crear=self.nunca)
        self.assertEqual(informe["acciones"][0]["disco_mb"], 21_000)

    def test_con_pruebas_sin_destino_ni_mide_ni_da_la_revision_por_hecha(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        sis.actividad = {"pruebas_ios": True, "gradle": False,
                         "comandos_pruebas": ["/usr/bin/xcodebuild test -scheme Finanzas"]}
        estado = {}
        v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual((sis.mediciones_de_disco, sis.hizo("limpiar_simulador")), (0, []))
        self.assertNotIn("ultima_limpieza_disco", estado)
        # y tampoco en los minutos que siguen a esas pruebas
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        estado = {"ultima_prueba_ios": AHORA - 5 * 60}
        v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.mediciones_de_disco, 0)
        self.assertNotIn("ultima_limpieza_disco", estado)
        # 20 minutos después de las pruebas, ya sí
        v.ciclo(sis, cfg(), {"ultima_prueba_ios": AHORA - 20 * 60}, crear=self.nunca)
        self.assertEqual(sis.hizo("limpiar_simulador"), [("limpiar_simulador", UDID)])

    def test_las_pruebas_en_un_simulador_solo_protegen_a_ese(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado(), apagado(OTRO_UDID, "iPhone 17")])
        sis.actividad = {"pruebas_ios": True, "gradle": False, "comandos_pruebas": [
            "/usr/bin/xcodebuild test -scheme Finanzas -destination platform=iOS Simulator,id=%s" % OTRO_UDID]}
        v.ciclo(sis, cfg(), {}, crear=self.nunca)
        self.assertEqual(sis.hizo("limpiar_simulador"), [("limpiar_simulador", UDID)])

    def test_en_pausa_no_limpia(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        estado = {"pausado_hasta": AHORA + 60}
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual((sis.mediciones_de_disco, sis.hizo("limpiar_simulador")), (0, []))
        self.assertEqual(informe["notas"], ["en pausa"])

    def test_simular_no_borra_ni_da_la_revision_por_hecha(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        estado = {}
        informe = v.ciclo(sis, cfg(), estado, simular=True, crear=self.nunca)
        self.assertEqual(sis.hizo("limpiar_simulador"), [])
        self.assertNotIn("ultima_limpieza_disco", estado)
        self.assertEqual([(a["tipo"], a["hecho"]) for a in informe["acciones"]], [("limpiar_simulador", True)])
        self.assertEqual(v.resumen_amigable(informe)["lineas"][0]["texto"],
                         "Limpiaría Simulador «Finanzas iPad Air 11 M» (22,0 GB de disco): "
                         "apagado hace 2 h: fondos de pantalla y registros acumulados")

    def test_liberar_ahora_no_se_pone_a_medir_el_disco(self):
        # «Liberar ahora» y «Ver antes» fuerzan la revisión de memoria; el disco sigue su horario.
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        estado = {"ultima_limpieza_disco": AHORA - 60}
        informe = v.ciclo(sis, cfg(), estado, forzar=True)
        self.assertEqual((sis.mediciones_de_disco, sis.hizo("limpiar_simulador")), (0, []))
        self.assertEqual([a["tipo"] for a in informe["acciones"]], [])
        # pero si ya tocaba, la hace en esa misma revisión
        informe = v.ciclo(sis, cfg(), {}, forzar=True)
        self.assertEqual(sis.hizo("limpiar_simulador"), [("limpiar_simulador", UDID)])

    def test_la_orden_disco_no_espera_las_horas_pero_respeta_las_protecciones(self):
        reciente = {"ultima_limpieza_disco": AHORA - 60}
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        self.assertEqual(v.limpieza_de_disco(sis, cfg(), dict(reciente), AHORA, False, False, set(), False), [])
        self.assertEqual(len(v.limpieza_de_disco(sis, cfg(), dict(reciente), AHORA, False, True, set(), False)), 1)
        self.assertEqual(v.limpieza_de_disco(sis, cfg(), dict(reciente), AHORA, False, True, set(), True), [])
        self.assertEqual(v.limpieza_de_disco(sis, cfg(), dict(reciente), AHORA, False, True, {UDID}, False), [])

    def test_la_orden_disco_limpia_ya_aunque_la_automatica_este_apagada(self):
        apagada = cfg(reglas={"disco_simuladores": False})
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado(), apagado(OTRO_UDID, "iPhone 17", minutos=5)])
        estado = {"ultima_limpieza_disco": AHORA - 60}
        informe = v.revision_de_disco(sis, apagada, estado)
        self.assertEqual(sis.hizo("limpiar_simulador"), [("limpiar_simulador", UDID)])   # el recién apagado, no
        self.assertEqual((informe["simulacion"], informe["acciones"][0]["hecho"]), (False, True))
        self.assertEqual(estado["ultima_limpieza_disco"], AHORA)
        v.informar(sis, apagada, informe, estado)   # deja registro y aviso como la automática
        self.assertEqual(len(sis.notas), 1)
        self.assertEqual(sis.avisos[0][0], "Aligera: liberé 22,0 GB de disco")
        self.assertFalse(apagada["reglas"]["disco_simuladores"])   # no cambia el ajuste

    def test_el_simulacro_de_la_orden_disco_no_borra_nada(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        estado = {}
        informe = v.revision_de_disco(sis, cfg(reglas={"disco_simuladores": False}), estado, simular=True)
        self.assertEqual(sis.hizo("limpiar_simulador"), [])
        self.assertEqual(estado, {})
        self.assertEqual([(a["udid"], a["disco_mb"]) for a in informe["acciones"]], [(UDID, 22_500)])

    def test_la_orden_disco_tampoco_limpia_con_pruebas_sin_simulador_conocido(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        sis.actividad = {"pruebas_ios": True, "gradle": False,
                         "comandos_pruebas": ["/usr/bin/xcodebuild test -scheme Finanzas"]}
        estado = {}
        informe = v.revision_de_disco(sis, cfg(), estado)
        self.assertEqual((sis.mediciones_de_disco, sis.hizo("limpiar_simulador"), informe["acciones"]), (0, [], []))
        self.assertIn("no se limpia ningún simulador por ahora", informe["notas"][0])
        self.assertEqual(estado["ultima_prueba_ios"], AHORA)   # y protege también a los encendidos
        v.informar(sis, cfg(), informe, estado)
        self.assertEqual((sis.notas, sis.avisos), ([], []))   # nada que anotar: no dice «poca memoria»

    def test_lo_que_imprime_la_orden_disco(self):
        import contextlib, io
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado(OTRO_UDID, "iPhone 17", basura=2048), apagado()])
        apagada = cfg(reglas={"disco_simuladores": False})
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            v.imprimir_disco(v.revision_de_disco(sis, apagada, {}, simular=True), apagada)
        lineas = salida.getvalue().splitlines()
        self.assertEqual(lineas[0], "Simulacro: limpiaría 2 simuladores apagados, 24,0 GB en total.")
        self.assertEqual(lineas[1].strip(), "22,0 GB  Simulador «Finanzas iPad Air 11 M» (apagado hace 2 h)")   # el mayor primero
        self.assertEqual(lineas[-1], "La limpieza automática está apagada. Para encenderla: vigilante-ram interruptor disco si")
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            v.imprimir_disco(v.revision_de_disco(sis, cfg(), {}), cfg())
        self.assertEqual(salida.getvalue().splitlines()[0], "Limpié 2 simuladores apagados: 24,0 GB de disco liberados.")
        self.assertNotIn("automática está apagada", salida.getvalue())
        # frenada por pruebas sin simulador conocido: dice por qué y nada más
        sis.actividad = {"pruebas_ios": True, "gradle": False, "comandos_pruebas": ["/usr/bin/xcodebuild test -scheme X"]}
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            v.imprimir_disco(v.revision_de_disco(sis, cfg(), {}, simular=True), cfg())
        self.assertEqual(salida.getvalue().splitlines(), [
            "No limpié nada: hay pruebas de Xcode que no dicen en qué simulador corren, o las hubo hace poco: "
            "no se limpia ningún simulador por ahora."])

    def test_interruptor_apagado_ni_mide(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        estado = {}
        informe = v.ciclo(sis, cfg(reglas={"disco_simuladores": False}), estado, crear=self.nunca)
        self.assertEqual((sis.mediciones_de_disco, sis.hizo("limpiar_simulador"), informe["acciones"]), (0, [], []))
        self.assertFalse(informe["revisado"])

    def test_con_falta_de_memoria_tambien_limpia_y_las_reglas_de_memoria_siguen(self):
        sis = SistemaFalso([MEM_MAL, MEM_BIEN], tabla(proc(1, GRADLE, 1800, 0.1, 45)), apagados=[apagado()])
        informe = v.ciclo(sis, cfg(), {}, crear=self.nunca)
        self.assertEqual([a["tipo"] for a in informe["acciones"]], ["limpiar_simulador", "terminar_pid"])
        self.assertEqual(sis.hizo("terminar_pid"), [("terminar_pid", 1)])

    def test_registro_y_notificacion_hablan_de_disco_no_de_memoria(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado(), apagado(OTRO_UDID, "iPhone 17", basura=2048)])
        estado = {}
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        v.informar(sis, cfg(), informe, estado)
        self.assertEqual(sis.notas, [
            "[regla] Limpié el disco de Simulador «Finanzas iPad Air 11 M» (22,0 GB): "
            "apagado hace 2 h: fondos de pantalla y registros acumulados",
            "[regla] Limpié el disco de Simulador «iPhone 17» (2,0 GB): "
            "apagado hace 2 h: fondos de pantalla y registros acumulados"])
        self.assertEqual(sis.avisos, [("Aligera: liberé 24,0 GB de disco", "Fondos y registros de 2 simuladores apagados")])
        # y «Lo último» del panel lo lee del registro tal cual
        hechos = v.hechos_del_registro("2026-12-10 18:00:00  %s\n" % sis.notas[0])
        self.assertEqual((hechos[0]["origen"], hechos[0]["texto"][:19]), ("regla", "Limpié el disco de "))
        # uno solo: en singular
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        v.informar(sis, cfg(), v.ciclo(sis, cfg(), {}, crear=self.nunca), {})
        self.assertEqual(sis.avisos, [("Aligera: liberé 22,0 GB de disco", "Fondos y registros de 1 simulador apagado")])

    def test_si_no_se_pudo_limpiar_queda_anotado_y_no_dice_que_libero(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        sis.limpieza_libera = 0.0   # p. ej. se encendió justo antes de borrar
        estado = {}
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        v.informar(sis, cfg(), informe, estado)
        self.assertFalse(informe["acciones"][0]["hecho"])
        self.assertTrue(sis.notas[0].startswith("[regla] No pude limpiar el disco de Simulador «Finanzas iPad Air 11 M»"))
        self.assertEqual(sis.avisos, [])
        r = v.resumen_amigable(informe)
        self.assertEqual((r["lineas"][0]["tipo"], r["disco_mb"], r["liberado_mb"]), ("aviso", 0, 0))

    def test_resumen_de_una_limpieza_hecha(self):
        sis = SistemaFalso([MEM_BIEN], apagados=[apagado()])
        r = v.resumen_amigable(v.ciclo(sis, cfg(), {}, crear=self.nunca))
        self.assertEqual(r, {"lineas": [{"tipo": "ok", "texto": "Limpié Simulador «Finanzas iPad Air 11 M» (22,0 GB de disco)"}],
                             "liberado_mb": 0, "disco_mb": 22_500})


class SistemaConDisco(v.Sistema):
    """El Sistema de verdad, pero con la hora fija y los «encendidos» que diga la prueba."""

    def __init__(self):
        self.encendidos = set()

    def ahora(self):
        return AHORA

    def udids_encendidos(self):
        return set(self.encendidos)


class DiscoDeVerdad(unittest.TestCase):
    """Mide y borra de verdad, dentro de una carpeta temporal que hace de «Devices»."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.raiz = Path(self._tmp.name) / "Devices"
        self.raiz.mkdir()
        original = v.CARPETA_SIMULADORES
        v.CARPETA_SIMULADORES = self.raiz
        self.addCleanup(setattr, v, "CARPETA_SIMULADORES", original)
        self.sis = SistemaConDisco()

    def simulador(self, udid=UDID, estado=1, minutos_apagado=120, nombre="Finanzas iPad Air 11 M", mb=2):
        carpeta = self.raiz / udid
        fondos = carpeta / "data" / "Library" / "Application Support" / "PRBPosterExtensionDataStore" / "61" / "Extensions"
        registros = carpeta / "data" / "var" / "db" / "diagnostics" / "Persist"
        for d in (fondos, registros, carpeta / "data" / "Containers" / "Data" / "Application" / "A",
                  carpeta / "data" / "private" / "var" / "MobileAsset" / "AssetsV2",
                  carpeta / "data" / "var" / "db" / "uuidtext"):
            d.mkdir(parents=True)
        (fondos / "textura.atx").write_bytes(b"x" * (mb * 1024 * 1024))
        (registros / "0001.tracev3").write_bytes(b"y" * (mb * 1024 * 1024))
        (carpeta / "data" / "Containers" / "Data" / "Application" / "A" / "datos-de-la-app.sqlite").write_bytes(b"app")
        (carpeta / "data" / "private" / "var" / "MobileAsset" / "AssetsV2" / "modelo").write_bytes(b"m" * 4096)
        (carpeta / "data" / "var" / "db" / "uuidtext" / "u").write_bytes(b"u")
        plist = carpeta / "device.plist"
        with plist.open("wb") as f:
            plistlib.dump({"UDID": udid, "name": nombre, "state": estado, "isDeleted": False}, f)
        cuando = AHORA - minutos_apagado * 60
        os.utime(plist, (cuando, cuando))
        return carpeta

    def quedan(self, carpeta):
        return sorted(str(p.relative_to(carpeta)) for p in carpeta.rglob("*") if p.is_file())

    def test_lista_los_apagados_con_su_basura_y_su_tiempo(self):
        self.simulador()
        self.simulador(OTRO_UDID, minutos_apagado=10, nombre="iPhone 17")
        (self.raiz / "device_set.plist").write_bytes(b"no es un simulador")
        (self.raiz / "no-es-un-udid").mkdir()
        lista = self.sis.simuladores_apagados()
        self.assertEqual([(s["udid"], s["nombre"], round(s["minutos_apagado"])) for s in lista],
                         [(UDID, "Finanzas iPad Air 11 M", 120), (OTRO_UDID, "iPhone 17", 10)])
        self.assertTrue(4.0 <= lista[0]["basura_mb"] < 4.5, lista[0]["basura_mb"])   # 2 MB de fondos + 2 MB de registros
        # con mínimo de 30 min apagado, el recién apagado ni se mide
        self.assertEqual([s["udid"] for s in self.sis.simuladores_apagados(30)], [UDID])

    def test_borra_solo_fondos_y_registros(self):
        carpeta = self.simulador()
        liberado = self.sis.limpiar_simulador(UDID)
        self.assertTrue(4.0 <= liberado < 4.5, liberado)
        self.assertEqual(self.quedan(carpeta), [
            "data/Containers/Data/Application/A/datos-de-la-app.sqlite",
            "data/private/var/MobileAsset/AssetsV2/modelo",
            "data/var/db/uuidtext/u",
            "device.plist"])
        self.assertFalse((carpeta / "data" / "Library" / "Application Support" / "PRBPosterExtensionDataStore").exists())
        self.assertFalse((carpeta / "data" / "var" / "db" / "diagnostics").exists())
        self.assertTrue((carpeta / "data" / "Library" / "Application Support").is_dir())
        # una segunda vez no hay nada que borrar
        self.assertEqual(self.sis.limpiar_simulador(UDID), 0.0)

    def test_no_toca_un_simulador_encendido(self):
        carpeta = self.simulador(estado=3)
        antes = self.quedan(carpeta)
        self.assertEqual(self.sis.simuladores_apagados(), [])
        self.assertEqual(self.sis.limpiar_simulador(UDID), 0.0)
        self.assertEqual(self.quedan(carpeta), antes)
        for de_paso in (2, 4):   # encendiéndose o apagándose
            with (carpeta / "device.plist").open("wb") as f:
                plistlib.dump({"UDID": UDID, "name": "x", "state": de_paso}, f)
            self.assertEqual(self.sis.limpiar_simulador(UDID), 0.0)
        self.assertEqual(self.quedan(carpeta), antes)

    def test_no_toca_uno_con_su_proceso_corriendo_aunque_el_archivo_diga_apagado(self):
        carpeta = self.simulador()
        antes = self.quedan(carpeta)
        self.sis.encendidos = {UDID}
        self.assertEqual(self.sis.simuladores_apagados(), [])
        self.assertEqual(self.sis.limpiar_simulador(UDID), 0.0)
        self.assertEqual(self.quedan(carpeta), antes)

    def test_si_se_enciende_entre_medir_y_borrar_no_lo_toca(self):
        carpeta = self.simulador()
        antes = self.quedan(carpeta)
        accion = v.regla_disco_simuladores(self.sis.simuladores_apagados(30), set(), cfg(disco_sim_min_mb=1))[0]
        self.sis.encendidos = {UDID}   # un chat lo encendió justo ahora
        self.assertFalse(v.ejecutar(self.sis, accion, simular=False))
        self.assertEqual(self.quedan(carpeta), antes)

    def test_no_sigue_enlaces_ni_sale_de_la_carpeta_del_simulador(self):
        carpeta = self.simulador()
        afuera = Path(self._tmp.name) / "afuera"
        afuera.mkdir()
        (afuera / "importante.txt").write_bytes(b"z" * (1024 * 1024))
        fondos = carpeta / "data" / "Library" / "Application Support" / "PRBPosterExtensionDataStore"
        v.shutil.rmtree(fondos)
        fondos.symlink_to(afuera, target_is_directory=True)
        lista = self.sis.simuladores_apagados()
        self.assertTrue(2.0 <= lista[0]["basura_mb"] < 2.5, lista[0]["basura_mb"])   # solo los registros
        self.sis.limpiar_simulador(UDID)
        self.assertTrue((afuera / "importante.txt").exists())
        self.assertTrue(fondos.is_symlink())

    def test_no_sale_por_un_enlace_a_mitad_de_camino(self):
        # `data/var` es un enlace a otra parte: `var/db/diagnostics` existe, pero fuera del simulador.
        carpeta = self.simulador(OTRO_UDID)
        ajeno = Path(self._tmp.name) / "ajeno" / "db" / "diagnostics"
        ajeno.mkdir(parents=True)
        (ajeno / "no-es-del-simulador.log").write_bytes(b"z" * (3 * 1024 * 1024))
        v.shutil.rmtree(carpeta / "data" / "var")
        (carpeta / "data" / "var").symlink_to(ajeno.parent.parent, target_is_directory=True)
        self.assertTrue((carpeta / "data" / "var" / "db" / "diagnostics").is_dir())
        lista = self.sis.simuladores_apagados()
        self.assertTrue(2.0 <= lista[0]["basura_mb"] < 2.5, lista[0]["basura_mb"])   # solo los fondos
        liberado = self.sis.limpiar_simulador(OTRO_UDID)
        self.assertTrue(2.0 <= liberado < 2.5, liberado)
        self.assertTrue((ajeno / "no-es-del-simulador.log").exists())

    def test_ignora_udid_raros_y_archivos_rotos(self):
        carpeta = self.simulador()
        for raro in ("../" + UDID, UDID + "/..", "", "no-es-un-udid", None):
            self.assertEqual(self.sis.limpiar_simulador(raro), 0.0)
        # una carpeta con pinta de simulador pero sin nombre de UDID (una copia a mano): ni se lista ni se toca
        copia = self.raiz / "copia-a-mano"
        v.shutil.copytree(carpeta, copia)
        self.assertEqual([s["udid"] for s in self.sis.simuladores_apagados()], [UDID])
        self.assertEqual(self.sis.limpiar_simulador("copia-a-mano"), 0.0)
        self.assertEqual(self.sis.limpiar_simulador("x/../" + UDID), 0.0)
        self.assertEqual(len(self.quedan(copia)), 6)   # intacta: 5 archivos y su device.plist
        v.shutil.rmtree(copia)
        (carpeta / "device.plist").write_bytes(b"esto no es un plist")
        self.assertEqual(self.sis.simuladores_apagados(), [])
        self.assertEqual(self.sis.limpiar_simulador(UDID), 0.0)
        (carpeta / "device.plist").unlink()
        self.assertEqual(self.sis.simuladores_apagados(), [])
        self.assertEqual(self.sis.limpiar_simulador(UDID), 0.0)
        self.assertEqual(len(self.quedan(carpeta)), 5)   # no se borró nada

    def test_sin_carpeta_de_simuladores_no_falla(self):
        v.CARPETA_SIMULADORES = self.raiz / "no-existe"
        self.assertEqual(self.sis.simuladores_apagados(), [])
        self.assertEqual(self.sis.limpiar_simulador(UDID), 0.0)

    def test_lee_los_encendidos_de_la_lista_de_procesos(self):
        sis = v.Sistema()
        sis.correr = lambda args, timeout=25: ("812 /Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/Resources/bin/launchd_sim "
                                               "/Users/x/Library/Developer/CoreSimulator/Devices/%s/data/var/run/launchd_bootstrap.plist\n" % UDID.lower())
        self.assertEqual(sis.udids_encendidos(), {UDID})
        sis.correr = lambda args, timeout=25: ""
        self.assertEqual(sis.udids_encendidos(), set())


class Ajustes(unittest.TestCase):
    def test_los_ajustes_del_usuario_se_mezclan_con_los_de_fabrica(self):
        c = v.mezclar(v.CONFIG_BASE, {"umbral_libre_pct": 30, "claude": {"modelo": "claude-haiku-5-5"}})
        self.assertEqual(c["umbral_libre_pct"], 30)
        self.assertEqual(c["claude"]["modelo"], "claude-haiku-5-5")
        self.assertEqual(c["claude"]["esfuerzo"], "low")
        self.assertEqual(v.CONFIG_BASE["claude"]["modelo"], "claude-opus-5-5")

    def test_protegidos_de_fabrica(self):
        for bundle in ("com.anthropic.claudefordesktop", "de.appgineers.energiza", "com.apple.finder"):
            self.assertIn(bundle, v.CONFIG_BASE["nunca_tocar"])


# ------------------------------------------------------- análisis del disco
# Sobre una carpeta personal de mentira, en una carpeta temporal: git, du y los borrados son de verdad,
# pero nada sale de ahí. Los «remotos» son repositorios de git en otra carpeta temporal.

DIA = 86400.0


def git_de_prueba(carpeta, *args, dias=None):
    """git para armar los casos: sin los ajustes de quien corre las pruebas y con fecha a elección."""
    entorno = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    entorno.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="Prueba", GIT_AUTHOR_EMAIL="prueba@example.com",
                   GIT_COMMITTER_NAME="Prueba", GIT_COMMITTER_EMAIL="prueba@example.com")
    if dias is not None:
        fecha = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - dias * DIA))
        entorno.update(GIT_AUTHOR_DATE=fecha, GIT_COMMITTER_DATE=fecha)
    r = subprocess.run(["/usr/bin/git", "-C", str(carpeta)] + list(args), env=entorno,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return r.stdout.decode("utf-8", "replace")


def envejecer(ruta, dias):
    """Deja una carpeta entera (o un archivo) como si nadie la tocara desde hace `dias`."""
    cuando = time.time() - dias * DIA
    ruta = Path(ruta)
    if ruta.is_dir() and not ruta.is_symlink():
        for carpeta, subcarpetas, archivos in os.walk(ruta, topdown=False):
            for nombre in archivos + subcarpetas:
                os.utime(os.path.join(carpeta, nombre), (cuando, cuando), follow_symlinks=False)
    os.utime(ruta, (cuando, cuando), follow_symlinks=False)


class DiscoDePrueba(dk.Disco):
    """El Disco de verdad sobre una carpeta temporal; solo se finge lo que no se puede tener ahí."""

    def __init__(self, casa):
        super().__init__(casa=casa, carpeta=Path(casa) / "aligera")
        self.tamanos = {}            # ruta -> MB, para fingir que algo pesa
        self.compilando = False
        self.depurando = False
        self.gradle_abierto = False
        self.encendidos = set()
        self.usos = {}               # ruta -> cuándo se abrió por última vez
        self.remotos_son_internet = True
        self.simuladores_borrados = []
        self.dispositivos_conocidos = []     # los iPhone o iPad reales que Xcode diría que conoce

    def dispositivos(self):
        return list(self.dispositivos_conocidos)

    def du(self, ruta, niveles=0, timeout=900):
        medidas = super().du(ruta, niveles, timeout)
        return {donde: self.tamanos.get(donde, mb) for donde, mb in medidas.items()}

    def tam_archivo_mb(self, ruta):
        return self.tamanos.get(str(ruta), super().tam_archivo_mb(ruta))

    def hay_compilacion(self):
        return self.compilando

    def hay_gradle(self):
        return self.gradle_abierto

    def hay_depuracion(self):
        return self.depurando

    def udids_encendidos(self):
        return set(self.encendidos)

    def ultimo_uso(self, ruta):
        return self.usos.get(str(ruta), 0.0)

    def uso_de_app(self, ruta):
        return self.usos.get(str(ruta), 0.0)

    def carpetas_de_apps(self):
        return [self.casa / "Applications"]

    def remoto_en_internet(self, url):
        return bool(url) if self.remotos_son_internet else super().remoto_en_internet(url)

    def borrar_simulador(self, udid):
        self.simuladores_borrados.append(udid)
        return True


class CasoDeDisco(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name).resolve()
        self.casa = self.raiz / "casa"
        (self.casa / "Developer").mkdir(parents=True)
        self.d = DiscoDePrueba(self.casa)

    def cfg(self, **cambios):
        base = {"min_mb": 0, "min_chats_mb": 0, "min_app_mb": 0, "min_cache_mb": 0, "min_carpeta_sin_git_mb": 0,
                "min_proyecto_viejo_mb": 0, "carpetas_proyectos": ["~/Developer"]}
        base.update(cambios)
        return {"disco": base}

    def ajustes(self, **cambios):
        return dk.ajustes(self.cfg(**cambios))

    def proyecto(self, nombre="Finanzas", dias=60, remoto=True, subir=True):
        ruta = self.casa / "Developer" / nombre
        ruta.mkdir(parents=True)
        git_de_prueba(ruta, "init", "-q", "-b", "main")
        (ruta / "codigo.swift").write_text("let a = 1\n")
        git_de_prueba(ruta, "add", ".")
        git_de_prueba(ruta, "commit", "-q", "-m", "primero", dias=dias)
        if remoto:
            lejos = self.raiz / "remotos" / (nombre + ".git")
            lejos.mkdir(parents=True)
            git_de_prueba(lejos, "init", "-q", "--bare", "-b", "main")
            git_de_prueba(ruta, "remote", "add", "origin", "file://%s" % lejos)
            if subir:
                git_de_prueba(ruta, "push", "-q", "origin", "main")
        envejecer(ruta, dias)
        return ruta

    def hallazgos(self, funcion, **cambios):
        return funcion(self.d, self.ajustes(**cambios))[1]

    def uno(self, hallazgos, tipo):
        lista = [h for h in hallazgos if h["tipo"] == tipo]
        self.assertEqual(len(lista), 1, [h["id"] for h in hallazgos])
        return lista[0]


class DiscoProyectos(CasoDeDisco):
    def test_proyecto_sin_ningun_commit_se_queda_en_cuidado(self):
        ruta = self.casa / "Developer" / "Nuevo"
        ruta.mkdir()
        git_de_prueba(ruta, "init", "-q", "-b", "main")
        (ruta / "pendiente.txt").write_text("Por guardar")
        for dias in (0, 60):
            with self.subTest(dias=dias):
                envejecer(ruta, dias)
                h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
                self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
                self.assertEqual(h["consejo"], "No lo borres: no tiene ningún commit todavía.")

    def test_viejo_y_todo_subido_se_recomienda_borrar(self):
        ruta = self.proyecto()
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual((h["clase"], h["accion"], h["ruta"]), ("contigo", "papelera", str(ruta)))
        self.assertIn("comprobado ahora", h["consejo"])
        self.assertIn("no pierdes nada", h["consejo"])
        self.assertTrue(h["detalle"].startswith("sin tocar hace 2 meses"))
        self.assertTrue(ruta.exists())      # analizar no borra nada

    def test_tocado_hace_poco_es_activo(self):
        self.proyecto(dias=5)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual((h["clase"], h["accion"]), ("activo", None))
        self.assertIn("se tocó hace 5 días", h["consejo"])
        self.assertTrue(h["detalle"].startswith("sin tocar hace 5 días"))
        ruta = Path(h["ruta"])
        os.utime(ruta / "codigo.swift")
        os.utime(ruta)
        self.assertTrue(self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")["detalle"].startswith("tocado hoy"))

    def test_un_cambio_reciente_sin_commit_lo_vuelve_activo(self):
        ruta = self.proyecto()
        (ruta / "Fuentes").mkdir()
        (ruta / "Fuentes" / "hondo.swift").write_text("let b = 1\n")
        git_de_prueba(ruta, "add", ".")
        git_de_prueba(ruta, "commit", "-q", "-m", "hondo", dias=60)
        git_de_prueba(ruta, "push", "-q", "origin", "main")
        envejecer(ruta, 60)
        self.assertEqual(self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")["clase"], "contigo")
        (ruta / "Fuentes" / "hondo.swift").write_text("let b = 2\n")       # hoy; no cambia la fecha de nada del primer nivel
        self.assertLess(os.stat(ruta / "Fuentes").st_mtime, time.time() - 59 * DIA)
        self.assertEqual(self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")["clase"], "activo")

    def test_commits_sin_subir(self):
        ruta = self.proyecto()
        (ruta / "codigo.swift").write_text("let a = 2\n")
        git_de_prueba(ruta, "commit", "-q", "-am", "segundo", dias=60)
        (ruta / "otro.swift").write_text("let c = 3\n")
        git_de_prueba(ruta, "add", ".")
        git_de_prueba(ruta, "commit", "-q", "-m", "tercero", dias=60)
        envejecer(ruta, 60)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
        self.assertEqual(h["consejo"], "No lo borres todavía: 2 commits sin subir.")

    def test_una_rama_local_sin_subir_tambien_cuenta(self):
        ruta = self.proyecto()
        git_de_prueba(ruta, "switch", "-q", "-c", "idea")
        (ruta / "idea.swift").write_text("let i = 1\n")
        git_de_prueba(ruta, "add", ".")
        git_de_prueba(ruta, "commit", "-q", "-m", "idea", dias=60)
        git_de_prueba(ruta, "switch", "-q", "main")
        envejecer(ruta, 60)
        self.assertIn("1 commit sin subir", self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")["consejo"])

    def test_cambios_sin_guardar_y_archivos_nuevos(self):
        ruta = self.proyecto()
        (ruta / "codigo.swift").write_text("let a = 99\n")
        (ruta / "nota con espacios.txt").write_text("pendiente\n")
        envejecer(ruta, 60)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("2 archivos con cambios sin guardar en git", h["consejo"])

    def test_sin_remoto(self):
        self.proyecto(remoto=False)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("no tiene copia fuera de esta Mac", h["consejo"])

    def test_un_remoto_en_esta_misma_mac_no_es_copia_en_internet(self):
        self.proyecto()
        self.d.remotos_son_internet = False
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("otra carpeta de esta misma Mac", h["consejo"])

    def test_cambios_apartados_con_stash(self):
        ruta = self.proyecto()
        (ruta / "codigo.swift").write_text("let a = 5\n")
        git_de_prueba(ruta, "stash", "-q")
        envejecer(ruta, 60)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("1 cambio apartado con «stash»", h["consejo"])

    def test_el_remoto_ya_no_tiene_lo_que_git_cree_subido(self):
        self.proyecto()
        git_de_prueba(self.raiz / "remotos" / "Finanzas.git", "update-ref", "-d", "refs/heads/main")
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
        self.assertIn("ya no tiene todo lo que hay aquí", h["consejo"])

    def como_esta(self, ruta):
        """Todo lo que git tiene guardado de un proyecto, para comprobar que nadie lo cambió."""
        return (git_de_prueba(ruta, "for-each-ref"), git_de_prueba(ruta, "count-objects", "-v"), git_de_prueba(ruta, "config", "--local", "--list"),
                sorted(p.name for p in (ruta / ".git").iterdir()), os.stat(ruta / ".git").st_mtime)

    def test_el_remoto_avanzo_desde_otra_mac_y_contiene_lo_local(self):
        ruta = self.proyecto()
        otra = self.raiz / "otra-copia"
        git_de_prueba(self.raiz, "clone", "-q", "file://%s" % (self.raiz / "remotos" / "Finanzas.git"), str(otra))
        (otra / "mas.swift").write_text("let m = 1\n")
        git_de_prueba(otra, "add", ".")
        git_de_prueba(otra, "commit", "-q", "-m", "desde otra Mac")
        git_de_prueba(otra, "push", "-q", "origin", "main")
        antes = self.como_esta(ruta)
        propia = self.raiz / "temporales"       # una carpeta temporal solo de esta prueba: otra tanda a la vez no estorba
        propia.mkdir()
        self.addCleanup(setattr, tempfile, "tempdir", tempfile.tempdir)
        tempfile.tempdir = str(propia)
        # Esta copia no conoce el commit nuevo. Aligera lo baja a una carpeta temporal para comparar…
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual(h["clase"], "contigo")
        self.assertIn("comprobado ahora", h["consejo"])
        # …sin cambiar nada en el proyecto ni dejar la carpeta temporal.
        self.assertEqual(self.como_esta(ruta), antes)
        self.assertEqual(list(propia.iterdir()), [])

    def test_el_remoto_fue_reescrito_y_ya_no_contiene_lo_local(self):
        ruta = self.proyecto()
        otra = self.raiz / "otra-historia"
        otra.mkdir()
        git_de_prueba(otra, "init", "-q", "-b", "main")
        (otra / "nada.txt").write_text("otra cosa\n")
        git_de_prueba(otra, "add", ".")
        git_de_prueba(otra, "commit", "-q", "-m", "historia distinta")
        git_de_prueba(otra, "push", "-q", "--force", "file://%s" % (self.raiz / "remotos" / "Finanzas.git"), "main")
        antes = self.como_esta(ruta)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
        self.assertIn("ya no tiene todo lo que hay aquí", h["consejo"])
        self.assertEqual(self.como_esta(ruta), antes)

    def test_el_remoto_retrocedio_a_un_commit_anterior(self):
        ruta = self.proyecto()
        primero = git_de_prueba(ruta, "rev-parse", "HEAD").strip()
        (ruta / "codigo.swift").write_text("let a = 2\n")
        git_de_prueba(ruta, "commit", "-q", "-am", "segundo", dias=60)
        git_de_prueba(ruta, "push", "-q", "origin", "main")
        envejecer(ruta, 60)
        self.assertEqual(self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")["clase"], "contigo")
        git_de_prueba(self.raiz / "remotos" / "Finanzas.git", "update-ref", "refs/heads/main", primero)
        # Esta copia cree que subió el segundo commit, y conoce todo lo que el remoto tiene ahora: le falta, seguro.
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("ya no tiene todo lo que hay aquí", h["consejo"])

    def test_si_no_se_pueden_bajar_los_commits_nuevos_no_se_afirma_nada(self):
        self.proyecto()
        estado = dk.estado_de_proyecto(self.d, self.casa / "Developer" / "Finanzas")
        self.assertIsNone(self.d.contiene_el_remoto(estado["ruta"], "file://%s" % (self.raiz / "no-existe.git"), estado["puntas"]))
        self.assertIsNone(self.d.contiene_el_remoto(estado["ruta"], "", estado["puntas"]))
        self.assertIsNone(self.d.contiene_el_remoto(estado["ruta"], estado["url"], ["1" * 40]))      # un commit que no existe

    def test_sin_poder_preguntar_al_remoto_no_se_recomienda(self):
        self.proyecto()
        shutil.rmtree(self.raiz / "remotos" / "Finanzas.git")
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("no pude comprobarlo en internet", h["consejo"])

    def test_sin_comprobar_en_linea_se_dice_que_es_segun_git(self):
        self.proyecto()
        h = self.uno(self.hallazgos(dk.analizar_proyectos, comprobar_en_linea=False), "proyecto")
        self.assertEqual(h["clase"], "contigo")
        self.assertIn("Según git", h["consejo"])
        self.assertNotIn("comprobado ahora", h["consejo"])

    def test_archivos_locales_que_git_ignora_se_avisan(self):
        ruta = self.proyecto()
        (ruta / ".gitignore").write_text(".env\nnode_modules/\n")
        git_de_prueba(ruta, "add", ".gitignore")
        git_de_prueba(ruta, "commit", "-q", "-m", "ignorar", dias=60)
        git_de_prueba(ruta, "push", "-q", "origin", "main")
        (ruta / ".env").write_text("CLAVE=1\n")
        (ruta / "node_modules").mkdir()
        (ruta / "node_modules" / "x.js").write_text("1\n")
        envejecer(ruta, 60)
        hallazgos = self.hallazgos(dk.analizar_proyectos)
        h = self.uno(hallazgos, "proyecto")
        self.assertEqual(h["clase"], "contigo")
        self.assertIn("tiene 1 archivo local que no está en git (por ejemplo «.env»)", h["consejo"])
        self.assertEqual([x for x in hallazgos if x["tipo"] == "compilacion"], [])     # ya va dentro del proyecto

    def test_la_url_del_remoto_nunca_guarda_usuario_ni_clave(self):
        ruta = self.proyecto(remoto=False)
        git_de_prueba(ruta, "remote", "add", "origin", "https://fulano:clave-secreta@github.com/fulano/finanzas.git")
        envejecer(ruta, 60)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertIn("github.com/fulano/finanzas", h["detalle"])
        self.assertNotIn("clave-secreta", json.dumps(h))
        self.assertNotIn("fulano:", json.dumps(h))

    def test_los_proyectos_chicos_solo_se_listan_si_son_viejos(self):
        self.proyecto("Viejo", dias=60)
        self.proyecto("Reciente", dias=5)
        area, hallazgos = dk.analizar_proyectos(self.d, self.ajustes(min_mb=200))
        self.assertEqual([h["titulo"] for h in hallazgos], ["Proyecto «Viejo»"])       # interesa saber si está subido
        self.assertEqual(area["detalle"], "2 carpetas con git; 1 lleva más de 30 días sin tocarse.")
        self.assertEqual(self.hallazgos(dk.analizar_proyectos, min_mb=200, min_proyecto_viejo_mb=1), [])

    def test_busca_hasta_tres_niveles_y_no_entra_en_los_proyectos(self):
        self.proyecto("clientes/acme/web")
        self.proyecto("muy/hondo/de/verdad/app")
        dentro = self.casa / "Developer" / "clientes" / "acme" / "web" / "vendor" / "lib"
        dentro.mkdir(parents=True)
        git_de_prueba(dentro, "init", "-q")
        nombres = [Path(p).name for p in map(str, dk.buscar_proyectos(self.d, self.casa / "Developer", 3))]
        self.assertEqual(nombres, ["web"])


class DiscoCarpetasDeTrabajo(CasoDeDisco):
    def arbol(self, cambios=False):
        principal = self.proyecto()
        arbol = self.casa / "Developer" / "Finanzas-rama"
        git_de_prueba(principal, "worktree", "add", "-q", "-b", "ipad", str(arbol))
        (arbol / "ipad.swift").write_text("let p = 1\n")
        git_de_prueba(arbol, "add", ".")
        git_de_prueba(arbol, "commit", "-q", "-m", "ipad", dias=60)      # sin subir: vive en el principal
        if cambios:
            (arbol / "ipad.swift").write_text("let p = 2\n")
        envejecer(principal, 60)
        envejecer(arbol, 60)
        return principal, arbol

    def test_limpia_se_recomienda_aunque_su_rama_no_este_subida(self):
        principal, arbol = self.arbol()
        hallazgos = {Path(h["ruta"]).name: h for h in self.hallazgos(dk.analizar_proyectos) if h["tipo"] == "proyecto"}
        h = hallazgos["Finanzas-rama"]
        self.assertEqual((h["clase"], h["accion"], h["titulo"]), ("contigo", "papelera", "Carpeta de trabajo «Finanzas-rama»"))
        self.assertIn("su rama «ipad» con todos sus commits sigue en el proyecto principal «Finanzas»", h["consejo"])
        self.assertIn("git worktree", h["que_es"])
        # y el principal no se puede borrar: de él depende la carpeta de trabajo, y tiene esa rama sin subir
        self.assertEqual(hallazgos["Finanzas"]["clase"], "cuidado")
        self.assertIn("1 carpeta de trabajo depende de ella", hallazgos["Finanzas"]["consejo"])
        self.assertIn("1 commit sin subir", hallazgos["Finanzas"]["consejo"])

    def test_con_cambios_sin_guardar_no(self):
        _, arbol = self.arbol(cambios=True)
        h = [x for x in self.hallazgos(dk.analizar_proyectos) if x["ruta"] == str(arbol)][0]
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("1 archivo con cambios sin guardar en git", h["consejo"])

    def test_en_un_commit_suelto_no(self):
        _, arbol = self.arbol()
        git_de_prueba(arbol, "checkout", "-q", "--detach")
        (arbol / "suelto.swift").write_text("let s = 1\n")
        git_de_prueba(arbol, "add", ".")
        git_de_prueba(arbol, "commit", "-q", "-m", "suelto", dias=60)
        envejecer(arbol, 60)
        envejecer(self.casa / "Developer" / "Finanzas", 60)
        h = [x for x in self.hallazgos(dk.analizar_proyectos) if x["ruta"] == str(arbol)][0]
        self.assertEqual(h["clase"], "cuidado")
        self.assertIn("commit suelto", h["consejo"])

    def test_aplicar_la_lleva_a_la_papelera_y_el_principal_la_olvida(self):
        principal, arbol = self.arbol()
        informe = dk.analizar(self.d, self.cfg())
        h = [x for x in informe["hallazgos"] if x["ruta"] == str(arbol)][0]
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertEqual(r["lineas"][0]["tipo"], "ok", r)
        self.assertFalse(arbol.exists())
        self.assertTrue((self.casa / ".Trash" / "Finanzas-rama" / "ipad.swift").exists())
        self.assertNotIn("Finanzas-rama", git_de_prueba(principal, "worktree", "list"))
        self.assertIn("ipad", git_de_prueba(principal, "branch", "--list", "ipad"))      # la rama y su commit siguen


class DiscoCompilaciones(CasoDeDisco):
    def con_build(self, dias=20, subir=False):
        ruta = self.proyecto(dias=dias, subir=subir)
        (ruta / ".gitignore").write_text("build/\n")
        git_de_prueba(ruta, "add", ".gitignore")
        git_de_prueba(ruta, "commit", "-q", "-m", "ignorar", dias=dias)
        (ruta / "build" / "Productos").mkdir(parents=True)
        (ruta / "build" / "Productos" / "app.o").write_text("x" * 100)
        envejecer(ruta, dias)
        return ruta

    def test_la_compilacion_de_un_proyecto_quieto_se_recomienda(self):
        ruta = self.con_build()
        self.d.tamanos[str(ruta / "build")] = 5000.0
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "compilacion")
        self.assertEqual((h["clase"], h["accion"], h["tam_mb"]), ("contigo", "papelera", 5000.0))
        self.assertEqual(h["titulo"], "«build» de Finanzas")
        self.assertIn("Se vuelve a crear al compilar", h["que_es"])
        self.assertNotIn("nota", h["consejo"])

    def test_avisa_si_dentro_hay_notas_o_capturas(self):
        ruta = self.con_build()
        (ruta / "build" / "notas.md").write_text("# apuntes\n")
        (ruta / "build" / "Productos" / "captura.PNG").write_text("png")
        (ruta / "build" / "Productos" / "Demo.app").mkdir()
        (ruta / "build" / "Productos" / "Demo.app" / "icono.png").write_text("png")       # es de la app compilada: no cuenta
        (ruta / "build" / "checkouts" / "libreria").mkdir(parents=True)
        (ruta / "build" / "checkouts" / "libreria" / "README.md").write_text("# de otros\n")
        envejecer(ruta, 20)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "compilacion")
        self.assertIn("Dentro hay 2 notas o capturas (por ejemplo en «Productos»): si quieres conservar alguna, sácala antes.", h["consejo"])
        self.assertEqual(h["extra"]["notas"], 2)

    def test_la_de_un_proyecto_en_uso_no(self):
        self.con_build(dias=5)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "compilacion")
        self.assertEqual((h["clase"], h["accion"], h["detalle"]), ("activo", None, "sin usar hace 5 días"))
        self.assertEqual(self.uno(self.hallazgos(dk.analizar_proyectos, dias_compilacion_de_proyecto=3), "compilacion")["clase"], "contigo")

    def test_si_la_compilacion_se_uso_hace_poco_tampoco_aunque_el_proyecto_este_quieto(self):
        ruta = self.con_build(dias=20)
        honda = ruta / "Paquetes" / "Core" / "build"
        (honda / "Productos").mkdir(parents=True)
        (honda / "Productos" / "core.o").write_text("x")
        envejecer(ruta, 20)
        (honda / "Nuevo").mkdir()        # alguien compiló hoy ese paquete; en el primer nivel del proyecto no cambia nada
        por = {h["titulo"]: h for h in self.hallazgos(dk.analizar_proyectos)}
        self.assertTrue(por["Proyecto «Finanzas»"]["detalle"].startswith("sin tocar hace 20 días"))
        self.assertEqual(por["«build» de Finanzas"]["clase"], "contigo")
        h = por["«Paquetes/Core/build» de Finanzas"]
        self.assertEqual((h["clase"], h["detalle"], h["consejo"]), ("activo", "usada hoy", "Se usó hoy: mejor no tocarla ahora."))

    def test_aplicar_no_la_toca_si_se_uso_despues_del_analisis(self):
        ruta = self.con_build()
        informe = dk.analizar(self.d, self.cfg())
        (ruta / "build" / "Nuevo").mkdir()
        r = dk.aplicar(self.d, self.cfg(), informe, [self.uno(informe["hallazgos"], "compilacion")["id"]])
        self.assertIn("se usó después del análisis", r["lineas"][0]["texto"])
        self.assertTrue((ruta / "build" / "Productos" / "app.o").exists())

    def test_una_carpeta_build_que_git_no_ignora_no_cuenta(self):
        ruta = self.proyecto(dias=20)
        (ruta / "build").mkdir()
        (ruta / "build" / "guion.sh").write_text("echo\n")
        git_de_prueba(ruta, "add", ".")
        git_de_prueba(ruta, "commit", "-q", "-m", "build es código aquí", dias=20)
        envejecer(ruta, 20)
        self.assertEqual([h for h in self.hallazgos(dk.analizar_proyectos) if h["tipo"] == "compilacion"], [])

    def test_aplicar_la_lleva_a_la_papelera_con_el_nombre_del_proyecto(self):
        ruta = self.con_build()
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "compilacion")
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertEqual(r["lineas"][0]["tipo"], "ok", r)
        self.assertFalse((ruta / "build").exists())
        self.assertTrue((ruta / "codigo.swift").exists())
        self.assertTrue((self.casa / ".Trash" / "build de Finanzas" / "Productos" / "app.o").exists())
        self.assertIn("libera su espacio cuando la vacíes", r["lineas"][-1]["texto"])

    def test_aplicar_no_la_toca_con_una_compilacion_en_marcha_ni_si_git_ya_no_la_ignora(self):
        ruta = self.con_build()
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "compilacion")
        self.d.compilando = True
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertEqual(r["lineas"][0]["tipo"], "aviso")
        self.assertIn("hay una compilación en marcha", r["lineas"][0]["texto"])
        self.d.compilando = False
        (ruta / ".gitignore").write_text("")
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertIn("git ya no la ignora", r["lineas"][0]["texto"])
        self.assertTrue((ruta / "build" / "Productos" / "app.o").exists())


class DiscoXcodeYSimuladores(CasoDeDisco):
    def derivada(self, nombre, dias, proyecto=None):
        ruta = self.casa / "Library" / "Developer" / "Xcode" / "DerivedData" / nombre
        (ruta / "Build").mkdir(parents=True)
        (ruta / "Build" / "a.o").write_text("x")
        if proyecto is not None:
            with open(ruta / "info.plist", "wb") as f:
                plistlib.dump({"WorkspacePath": str(proyecto)}, f)
        envejecer(ruta, dias)
        return ruta

    def test_compilaciones_viejas_huerfanas_y_en_uso(self):
        existe = self.casa / "Developer" / "Finanzas" / "Finanzas.xcodeproj"
        existe.mkdir(parents=True)
        vieja = self.derivada("Finanzas-abcdefghijklmnopqrstuvwxyzab", 20, existe)
        self.derivada("Pianissimo-abcdefghijklmnopqrstuvwxyzab", 2, existe)
        self.derivada("Borrado-abcdefghijklmnopqrstuvwxyzab", 3, self.casa / "Developer" / "YaNoEsta" / "X.xcodeproj")
        por = {h["id"].split(":")[1].split("-")[0]: h for h in self.hallazgos(dk.analizar_xcode)}
        self.assertEqual({k: h["clase"] for k, h in por.items()}, {"Finanzas": "sola", "Pianissimo": "activo", "Borrado": "sola"})
        self.assertEqual((por["Finanzas"]["accion"], por["Finanzas"]["ruta"]), ("borrar", str(vieja)))
        self.assertEqual(por["Finanzas"]["titulo"], "Compilación de Xcode de «Finanzas»")
        self.assertIn("ya no está en el disco", por["Borrado"]["consejo"])
        self.assertIsNone(por["Pianissimo"]["accion"])
        self.assertEqual(por["Borrado"]["detalle"], "sin usar hace 3 días · proyecto en ~/Developer/YaNoEsta")
        self.assertEqual(por["Pianissimo"]["detalle"], "sin usar hace 2 días · proyecto en ~/Developer/Finanzas")

    def test_la_cache_compartida_de_xcode_se_llama_por_su_nombre(self):
        self.derivada("ModuleCache.noindex", 20)
        self.derivada("Finanzas-dos", 0.5)          # una carpeta con nombre propio, usada hoy
        por = {h["ruta"].split("/")[-1]: h for h in self.hallazgos(dk.analizar_xcode)}
        cache = por["ModuleCache.noindex"]
        self.assertEqual((cache["titulo"], cache["clase"]), ("Caché compartida de Xcode «ModuleCache»", "sola"))
        self.assertIn("comparten todos tus proyectos", cache["que_es"])
        self.assertEqual((por["Finanzas-dos"]["titulo"], por["Finanzas-dos"]["clase"], por["Finanzas-dos"]["detalle"]),
                         ("Compilación de Xcode de «Finanzas-dos»", "activo", "usada hoy"))
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [cache]}, ["seguro"])
        self.assertEqual(r["lineas"][0]["texto"], "Borré la caché compartida de Xcode «ModuleCache» (0 MB).")

    def test_simbolos_de_dispositivo_se_queda_la_version_mas_nueva(self):
        base = self.casa / "Library" / "Developer" / "Xcode" / "iOS DeviceSupport"
        for nombre, dias in (("iPhone18,1 27.0 (24A300)", 80), ("iPhone18,1 27.1 (24B80)", 45), ("iPhone18,1 27.2 (24C10)", 10),
                             ("iPad14,5 27.0 (24A300)", 50), ("iPad14,5 27.0.1 (24A310)", 48), ("iPad14,5 27.2 (24C10)", 45),
                             ("Reloj7,1 12.10 (23S50)", 400), ("Reloj7,1 12.9 (23S10)", 35)):
            (base / nombre / "Symbols").mkdir(parents=True)
            envejecer(base / nombre, dias)
        hallazgos = self.hallazgos(dk.analizar_xcode)
        clases = {h["titulo"][len("Símbolos de "):].split(" (")[0]: h["clase"] for h in hallazgos}
        self.assertEqual(clases, {
            "iPhone18,1 27.0": "sola", "iPhone18,1 27.1": "sola", "iPhone18,1 27.2": "activo",
            # La más nueva de cada dispositivo no es «una versión anterior», aunque otro dispositivo se haya usado después:
            "iPad14,5 27.0": "sola", "iPad14,5 27.0.1": "sola", "iPad14,5 27.2": "contigo",
            # …y es la más nueva por número de versión (12.10 > 12.9), no por fecha.
            "Reloj7,1 12.9": "sola", "Reloj7,1 12.10": "contigo"})
        por = {h["titulo"]: h for h in hallazgos}
        self.assertIn("Hay una versión más nueva para ese dispositivo", por["Símbolos de iPad14,5 27.0.1 (24A310)"]["consejo"])
        self.assertIn("Es la versión más reciente de ese dispositivo, pero no lo conectas hace 45 días", por["Símbolos de iPad14,5 27.2 (24C10)"]["consejo"])
        self.assertEqual(por["Símbolos de iPad14,5 27.2 (24C10)"]["accion"], "borrar")
        # Los símbolos solo los lee un depurador: con uno abierto no se tocan; con unas pruebas corriendo, sí.
        self.d.depurando = True
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": list(hallazgos)}, ["seguro"])
        self.assertEqual({l["tipo"] for l in r["lineas"]}, {"aviso"})
        self.assertIn("hay una sesión de depuración abierta", r["lineas"][0]["texto"])
        self.assertEqual(len(list(base.iterdir())), 8)
        self.d.depurando, self.d.compilando = False, True
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": hallazgos}, ["seguro"])
        self.assertEqual(sorted(l["texto"] for l in r["lineas"])[0], "Borré los símbolos de Reloj7,1 12.9 (23S10) (0 MB).")
        self.assertEqual(sorted(p.name for p in base.iterdir()),         # «seguro» deja la más nueva de cada dispositivo
                         ["Reloj7,1 12.10 (23S50)", "iPad14,5 27.2 (24C10)", "iPhone18,1 27.2 (24C10)"])

    def test_simbolos_de_un_dispositivo_que_ya_se_actualizo(self):
        base = self.casa / "Library" / "Developer" / "Xcode" / "iOS DeviceSupport"
        for nombre, dias in (("iPhone18,1 27.2 (24C10)", 10), ("iPad14,5 27.2 (24C10)", 45), ("iPad14,5 27.1 (24B80)", 5),
                             ("Reloj7,1 12.9 (23S10)", 10), ("iPhone15,2 27.2.0 (24C10)", 10)):
            (base / nombre / "Symbols").mkdir(parents=True)
            envejecer(base / nombre, dias)
        telefono = {"modelo": "iPhone18,1", "nombre": "iPhone 17 Pro", "version": (27, 2, 1), "version_texto": "27.2.1"}
        self.d.dispositivos_conocidos = [
            telefono, {"modelo": "iPad14,5", "nombre": "iPad Pro", "version": (27, 3), "version_texto": "27.3"},
            {"modelo": "iPhone15,2", "nombre": "iPhone 14 Pro", "version": (27, 2), "version_texto": "27.2"}]
        por = {h["titulo"][len("Símbolos de "):].split(" (")[0]: h for h in self.hallazgos(dk.analizar_xcode)}
        # Se usaron hace 10 días, pero el teléfono ya pasó a 27.2.1: no le sirven. Se pregunta; no se borran solos.
        h = por["iPhone18,1 27.2"]
        self.assertEqual((h["clase"], h["accion"], h["detalle"]), ("contigo", "borrar", "sin usar hace 10 días"))
        self.assertEqual(h["consejo"], "Tu iPhone 17 Pro ya está en iOS 27.2.1, así que estos símbolos de la versión 27.2 ya no le "
                                       "sirven para depurar. Solo harían falta para leer informes de fallos de esa versión.")
        self.assertIn("Tu iPad Pro ya está en iOS 27.3", por["iPad14,5 27.2"]["consejo"])     # y no «no lo conectas hace…»
        self.assertEqual(por["iPad14,5 27.1"]["clase"], "contigo")      # ni es la más nueva ni lleva 30 días, pero ya está superada
        # Sin saber nada del dispositivo, o si sigue en esa versión (27.2.0 es 27.2), vale la regla de siempre.
        self.assertEqual((por["Reloj7,1 12.9"]["clase"], por["iPhone15,2 27.2.0"]["clase"]), ("activo", "activo"))
        # Dos dispositivos del mismo modelo: si uno sigue en esa versión, a ese todavía le sirven.
        self.d.dispositivos_conocidos = [telefono, dict(telefono, version=(27, 2), version_texto="27.2")]
        por = {h["titulo"]: h for h in self.hallazgos(dk.analizar_xcode)}
        self.assertEqual(por["Símbolos de iPhone18,1 27.2 (24C10)"]["clase"], "activo")
        self.d.dispositivos_conocidos = [dict(telefono, version=(27, 4), version_texto="27.4"), telefono]
        por = {h["titulo"]: h for h in self.hallazgos(dk.analizar_xcode)}
        self.assertIn("Tus 2 dispositivos de ese modelo ya están en iOS 27.2.1, así que estos símbolos de la versión 27.2 ya no les sirven",
                      por["Símbolos de iPhone18,1 27.2 (24C10)"]["consejo"])

    def test_los_dispositivos_reales_que_conoce_xcode(self):
        respuesta = {"result": {"devices": [
            {"hardwareProperties": {"reality": "physical", "productType": "iPhone18,1", "marketingName": "iPhone 17 Pro"},
             "deviceProperties": {"osVersionNumber": "27.2.1", "name": "El teléfono de alguien"}},
            {"hardwareProperties": {"reality": "simulated", "productType": "iPad16,9", "marketingName": "iPad Air"},
             "deviceProperties": {"osVersionNumber": "27.2"}},
            {"hardwareProperties": {"reality": "physical", "productType": "iPad14,5"}, "deviceProperties": {"osVersionNumber": "27.2.0"}},
            {"hardwareProperties": {"reality": "physical", "productType": "Raro1,1"}, "deviceProperties": {}}]}}
        llamadas = []

        def correr(args, timeout=60, entorno=None):
            llamadas.append(args)
            Path(args[-1]).write_text(json.dumps(respuesta))
            return 0, ""
        self.d.correr = correr
        self.assertEqual(dk.Disco.dispositivos(self.d), [       # solo los reales, con el nombre del modelo y no el que les puso su dueño
            {"modelo": "iPhone18,1", "nombre": "iPhone 17 Pro", "version": (27, 2, 1), "version_texto": "27.2.1"},
            {"modelo": "iPad14,5", "nombre": "iPad14,5", "version": (27, 2), "version_texto": "27.2.0"}])
        self.assertEqual(llamadas[0][:5], ["/usr/bin/xcrun", "devicectl", "list", "devices", "--json-output"])
        self.assertFalse(Path(llamadas[0][-1]).parent.exists())         # no deja nada temporal
        respuesta["result"]["devices"].append("basura")
        self.assertEqual(dk.Disco.dispositivos(self.d), [])             # ante algo raro, no afirma nada
        self.d.correr = lambda args, timeout=60, entorno=None: (1, "")  # sin Xcode
        self.assertEqual(dk.Disco.dispositivos(self.d), [])

    def test_la_version_de_una_carpeta_de_simbolos(self):
        self.assertEqual(dk.version_de("iPhone15,2 27.2.0 (24C10)"), ("iPhone15,2", (27, 2)))     # 27.2.0 es 27.2
        self.assertEqual(dk.version_de("iPad14,5 27.0.1 (24A446)"), ("iPad14,5", (27, 0, 1)))
        self.assertEqual(dk.version_de("16.4 (20F66)"), ("", (16, 4)))            # las de Xcode antiguos no dicen el modelo
        self.assertEqual(dk.version_de("iPhone18,1 27.2 (24C10)"), ("iPhone18,1", (27, 2)))
        self.assertEqual(dk.version_de("cosa rara"), ("cosa rara", ()))

    def test_aplicar_seguro_borra_solo_lo_que_aligera_puede_limpiar_sola(self):
        vieja = self.derivada("Finanzas-abcdefghijklmnopqrstuvwxyzab", 20)
        nueva = self.derivada("Pianissimo-abcdefghijklmnopqrstuvwxyzab", 2)
        proyecto = self.proyecto()
        informe = dk.analizar(self.d, self.cfg())
        anotado = []
        r = dk.aplicar(self.d, self.cfg(), informe, ["seguro"], anotado.append)
        self.assertEqual([l["tipo"] for l in r["lineas"]], ["ok"])
        self.assertEqual(r["lineas"][0]["texto"], "Borré la compilación de Xcode de «Finanzas» (0 MB).")
        self.assertEqual(anotado, ["[disco] Borré la compilación de Xcode de «Finanzas» (0 MB)."])
        self.assertFalse(vieja.exists())
        self.assertTrue(nueva.exists() and proyecto.exists())
        self.assertEqual([h["clase"] for h in informe["hallazgos"] if h["tipo"] == "derived"], ["activo"])    # el informe queda al día
        self.assertEqual(informe["sola_mb"], 0)

    def test_aplicar_no_borra_compilaciones_con_una_compilacion_en_marcha_ni_usadas_hoy(self):
        vieja = self.derivada("Finanzas-abcdefghijklmnopqrstuvwxyzab", 20)
        informe = dk.analizar(self.d, self.cfg())
        self.d.compilando = True
        self.assertIn("hay una compilación en marcha", dk.aplicar(self.d, self.cfg(), informe, ["seguro"])["lineas"][0]["texto"])
        self.d.compilando = False
        (vieja / "Build" / "b.o").write_text("recién")
        self.assertIn("se usó hoy", dk.aplicar(self.d, self.cfg(), informe, ["seguro"])["lineas"][0]["texto"])
        self.assertTrue(vieja.exists())

    def simulador(self, udid, nombre, dias, estado=1):
        ruta = self.casa / "Library" / "Developer" / "CoreSimulator" / "Devices" / udid
        (ruta / "data").mkdir(parents=True)
        with open(ruta / "device.plist", "wb") as f:
            plistlib.dump({"name": nombre, "state": estado, "UDID": udid}, f)
        envejecer(ruta, dias)
        return ruta

    def test_simuladores_sin_uso_desde_hace_un_mes(self):
        self.simulador(UDID, "iPad viejo", 45)
        self.simulador(OTRO_UDID, "iPhone de esta semana", 4)
        h = self.uno(self.hallazgos(dk.analizar_simuladores), "sim")
        self.assertEqual((h["titulo"], h["clase"], h["accion"], h["extra"]["udid"]),
                         ("Simulador «iPad viejo»", "contigo", "simulador", UDID))
        self.d.encendidos = {UDID}
        self.assertEqual(self.hallazgos(dk.analizar_simuladores), [])

    def test_aplicar_borra_el_simulador_solo_si_sigue_apagado_y_sin_uso(self):
        ruta = self.simulador(UDID, "iPad viejo", 45)
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "sim")
        self.d.encendidos = {UDID}
        self.assertIn("está encendido", dk.aplicar(self.d, self.cfg(), informe, [h["id"]])["lineas"][0]["texto"])
        self.d.encendidos = set()
        os.utime(ruta / "device.plist")       # se usó después del análisis
        self.assertIn("se usó después del análisis", dk.aplicar(self.d, self.cfg(), informe, [h["id"]])["lineas"][0]["texto"])
        self.assertEqual(self.d.simuladores_borrados, [])
        envejecer(ruta, 45)
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertEqual((self.d.simuladores_borrados, r["lineas"][0]["tipo"]), ([UDID], "ok"))


class DiscoChatsDescargasAppsYCaches(CasoDeDisco):
    VIEJO, NUEVO = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"

    def chats(self):
        carpeta = self.casa / ".claude" / "projects" / "-Users-x-Developer-Finanzas"
        (carpeta / "memory").mkdir(parents=True)
        (carpeta / "memory" / "MEMORY.md").write_text("- recuerdo\n")
        proyecto = self.casa / "Developer" / "Finanzas"
        proyecto.mkdir(parents=True, exist_ok=True)
        for chat in (self.VIEJO, self.NUEVO):
            (carpeta / (chat + ".jsonl")).write_text(json.dumps({"type": "user", "cwd": str(proyecto)}) + "\n")
            (carpeta / chat / "subagents").mkdir(parents=True)
            (carpeta / chat / "subagents" / "a.jsonl").write_text("{}\n")
        envejecer(carpeta, 50)
        for nombre in (self.NUEVO + ".jsonl", self.NUEVO):
            os.utime(carpeta / nombre)
        return carpeta

    def test_chats_viejos_de_un_proyecto(self):
        carpeta = self.chats()
        area, hallazgos = dk.analizar_chats(self.d, self.ajustes())
        self.assertEqual(area["detalle"], "2 chats guardados de Claude Code ocupan 0 MB; 1 lleva más de 30 días sin abrirse (0 MB).")
        self.assertEqual(dk.analizar_chats(self.d, self.ajustes(dias_chats=90))[0]["detalle"],
                         "2 chats guardados de Claude Code ocupan 0 MB; ninguno lleva más de 90 días sin abrirse.")
        h = self.uno(hallazgos, "chats")
        self.assertEqual((h["titulo"], h["clase"], h["accion"]), ("1 chat viejo de «Finanzas»", "contigo", "papelera"))
        self.assertEqual(h["extra"]["archivos"], [self.VIEJO, self.VIEJO + ".jsonl"])       # ni el nuevo ni «memory»
        self.assertEqual(h["detalle"], "1 chat de 2 · el más reciente, hace 50 días")
        self.assertEqual(h["consejo"], "No se abre hace 50 días. Va a la Papelera; después ya no se puede reabrir.")
        self.assertTrue((carpeta / (self.VIEJO + ".jsonl")).exists())
        envejecer(carpeta, 50)                                              # ahora los dos son viejos
        area, hallazgos = dk.analizar_chats(self.d, self.ajustes())
        self.assertEqual(self.uno(hallazgos, "chats")["consejo"],
                         "No se abren hace 50 días. Van a la Papelera; después ya no se pueden reabrir.")
        (carpeta / (self.NUEVO + ".jsonl")).unlink()
        shutil.rmtree(carpeta / self.NUEVO)
        self.assertTrue(dk.analizar_chats(self.d, self.ajustes())[0]["detalle"].startswith("1 chat guardado de Claude Code ocupa 0 MB; 1 lleva"))

    def test_aplicar_se_lleva_solo_los_viejos_y_nunca_la_memoria(self):
        carpeta = self.chats()
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "chats")
        h["extra"]["archivos"] += ["memory", "../../settings.json", self.NUEVO + ".jsonl.bak"]     # aunque el informe venga manipulado
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertEqual(r["lineas"][0]["tipo"], "ok", r)
        self.assertEqual(sorted(p.name for p in carpeta.iterdir()), sorted([self.NUEVO, self.NUEVO + ".jsonl", "memory"]))
        cajas = list((self.casa / ".Trash").iterdir())
        self.assertEqual(len(cajas), 1)
        self.assertTrue(cajas[0].name.startswith("Chats de Claude - Finanzas - "))
        self.assertEqual(sorted(p.name for p in cajas[0].iterdir()), [self.VIEJO, self.VIEJO + ".jsonl"])

    def test_aplicar_no_toca_los_chats_si_alguno_se_abrio_despues(self):
        carpeta = self.chats()
        informe = dk.analizar(self.d, self.cfg())
        os.utime(carpeta / (self.VIEJO + ".jsonl"))
        r = dk.aplicar(self.d, self.cfg(), informe, [self.uno(informe["hallazgos"], "chats")["id"]])
        self.assertIn("alguno se abrió después del análisis", r["lineas"][0]["texto"])
        self.assertTrue((carpeta / self.VIEJO).exists())

    def test_descargas_grandes_y_viejas(self):
        bajadas = self.casa / "Downloads"
        bajadas.mkdir()
        for nombre, dias in (("Xcode_27.dmg", 90), ("fotos.zip", 10), ("apuntes.pdf", 90)):
            (bajadas / nombre).write_text("x")
            envejecer(bajadas / nombre, dias)
        self.d.tamanos.update({str(bajadas / "Xcode_27.dmg"): 9000.0, str(bajadas / "fotos.zip"): 9000.0})
        h = self.uno(self.hallazgos(dk.analizar_descargas, min_mb=200), "descarga")
        self.assertEqual((h["titulo"], h["clase"], h["accion"]), ("Descarga «Xcode_27.dmg»", "contigo", "papelera"))
        self.assertIn("instalador", h["que_es"])
        informe = {"hallazgos": [h]}
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertEqual((r["lineas"][0]["tipo"], r["papelera_mb"], r["liberado_mb"]), ("ok", 9000.0, 0))
        self.assertTrue((self.casa / ".Trash" / "Xcode_27.dmg").exists())
        self.assertEqual(informe["hallazgos"], [])

    def app(self, nombre, identidad=None):
        ruta = self.casa / "Applications" / nombre
        (ruta / "Contents").mkdir(parents=True)
        if identidad:
            with open(ruta / "Contents" / "Info.plist", "wb") as f:
                plistlib.dump({"CFBundleIdentifier": identidad}, f)
        return ruta

    def test_apps_grandes_sin_abrir(self):
        apps = self.casa / "Applications"
        for nombre in ("Juego.app", "Editor.app", "Misterio.app", "Enorme.app"):
            self.app(nombre)
        (apps / "Estudio" / "2025" / "Dibujo.app" / "Contents").mkdir(parents=True)      # una carpeta con apps dentro
        self.app("Xcode.app", "com.apple.dt.Xcode")
        self.app("Aligera.app", dk.IDENTIDAD_PROPIA)
        self.d.usos = {str(apps / "Juego.app"): time.time() - 200 * DIA, str(apps / "Editor.app"): time.time() - 3 * DIA}
        self.d.tamanos = {str(apps / "Juego.app"): 5000.0, str(apps / "Misterio.app"): 5000.0, str(apps / "Enorme.app"): 20000.0,
                          str(apps / "Estudio"): 12000.0, str(apps / "Xcode.app"): 30000.0, str(apps / "Aligera.app"): 15000.0}
        area, hallazgos = dk.analizar_apps(self.d, dk.ajustes(dict(self.cfg(), solo_avisar=["com.apple.dt.Xcode"])))
        self.assertEqual(area["detalle"], "Las más grandes: Xcode (31,5 GB), Enorme (21,0 GB), Aligera (15,7 GB).")
        por = {h["titulo"]: h for h in hallazgos}
        # «Editor» se usa; de «Misterio» no hay pistas y no es enorme: no se recomienda nada sin saber.
        self.assertEqual(sorted(por), ["App «Aligera»", "App «Enorme»", "App «Juego»", "App «Xcode»", "Carpeta de apps «Estudio»"])
        self.assertIn("No sé cuándo la abriste por última vez", por["App «Enorme»"]["consejo"])
        h = por["App «Juego»"]
        self.assertEqual((h["clase"], h["accion"], h["detalle"]), ("contigo", "papelera", "sin señales de uso hace 7 meses"))
        self.assertIn("desde hace 7 meses (macOS no anota la fecha exacta)", h["consejo"])
        self.assertIn("puedes llevarla a la Papelera desde aquí", h["consejo"])
        # Una carpeta de apps, una app de la lista «solo avisar» y la propia Aligera solo se señalan.
        self.assertEqual([por[t]["accion"] for t in ("Carpeta de apps «Estudio»", "App «Xcode»", "App «Aligera»")], [None, None, None])
        self.assertIn("ábrela en el Finder", por["Carpeta de apps «Estudio»"]["consejo"])
        self.assertIn("arrástrala a la Papelera desde Aplicaciones", por["App «Xcode»"]["consejo"])
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [por["App «Xcode»"]]}, [por["App «Xcode»"]["id"]])
        self.assertIn("esto no lo borra Aligera", r["lineas"][0]["texto"])
        self.assertTrue((apps / "Xcode.app").exists())

    def test_una_app_va_a_la_papelera_solo_si_sigue_sin_usarse(self):
        juego = self.app("Juego.app", "com.ejemplo.juego")
        self.d.usos = {str(juego): time.time() - 200 * DIA}
        self.d.tamanos = {str(juego): 5000.0}
        h = self.uno(dk.analizar_apps(self.d, self.ajustes())[1], "app")

        def probar(cfg=None):
            return dk.aplicar(self.d, cfg or self.cfg(), {"hallazgos": [dict(h)]}, [h["id"]])["lineas"][0]["texto"]
        self.d.usos[str(juego)] = time.time()                    # abierta ahora, o usada después del análisis
        self.assertIn("está abierta o hay señales de que la usaste hace poco", probar())
        self.d.usos[str(juego)] = time.time() - 200 * DIA
        self.assertIn("está en tu lista de apps que no se tocan", probar(dict(self.cfg(), nunca_tocar=["com.ejemplo.juego"])))
        self.assertTrue(juego.exists())
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
        self.assertEqual([l["texto"] for l in r["lineas"]], ["Llevé a la Papelera la app «Juego» (5,2 GB).",
                                                             "Lo que fue a la Papelera libera su espacio cuando la vacíes (5,2 GB)."])
        self.assertEqual((r["liberado_mb"], r["papelera_mb"]), (0, 5000.0))
        self.assertFalse(juego.exists())
        self.assertTrue((self.casa / ".Trash" / "Juego.app" / "Contents" / "Info.plist").exists())      # entera, y se puede recuperar

    def test_una_app_solo_se_toca_si_esta_suelta_en_la_carpeta_de_apps(self):
        juego = self.app("Juego.app")
        otra = self.casa / "Developer" / "Otra.app"
        (otra / "Contents").mkdir(parents=True)
        enlace = self.casa / "Applications" / "Enlace.app"
        enlace.symlink_to(otra)
        dentro = self.casa / "Applications" / "Estudio" / "Dibujo.app"
        (dentro / "Contents").mkdir(parents=True)
        carpeta = self.casa / "Applications" / "Carpeta"
        carpeta.mkdir()

        def probar(ruta):
            h = dk.hallazgo("app", str(ruta), "App «X»", "x", 5000.0, "contigo", "x", accion="papelera", ruta=ruta)
            return dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])["lineas"][0]["texto"]
        for ruta in (otra, enlace, dentro, carpeta):
            self.assertIn("la ruta no es la esperada; no la toco", probar(ruta), ruta)
            self.assertTrue(os.path.lexists(ruta))
        self.assertFalse((self.casa / ".Trash").exists())
        self.d.a_la_papelera = lambda ruta, nombre=None: None      # macOS no deja moverla: es del sistema o pide contraseña
        self.assertIn("macOS no me deja moverla (suele pedir tu contraseña). Arrástrala tú a la Papelera desde el Finder", probar(juego))
        self.assertTrue(juego.exists())

    def test_las_pistas_de_uso_de_una_app(self):
        app = self.casa / "Applications" / "Juego.app"
        (app / "Contents").mkdir(parents=True)
        with open(app / "Contents" / "Info.plist", "wb") as f:
            plistlib.dump({"CFBundleIdentifier": "com.ejemplo.juego"}, f)
        real = lambda ruta: dk.Disco.uso_de_app(self.d, ruta)
        self.assertEqual(real(app), 0.0)                                    # ninguna pista
        biblioteca = self.casa / "Library"
        (biblioteca / "Preferences").mkdir(parents=True)
        (biblioteca / "Preferences" / "com.ejemplo.juego.plist").write_text("x")
        (biblioteca / "Caches" / "com.ejemplo.juego").mkdir(parents=True)
        envejecer(biblioteca / "Preferences" / "com.ejemplo.juego.plist", 200)
        envejecer(biblioteca / "Caches" / "com.ejemplo.juego", 120)
        self.assertAlmostEqual((time.time() - real(app)) / DIA, 120, delta=0.01)       # manda la más reciente
        self.d.usos[str(app)] = time.time() - 40 * DIA                      # Spotlight
        self.assertAlmostEqual((time.time() - real(app)) / DIA, 40, delta=0.01)
        dk.guardar_json(self.d.carpeta / "estado.json", {"ultimo_frente": {"com.ejemplo.juego": time.time() - 2 * DIA}})
        self.assertAlmostEqual((time.time() - real(app)) / DIA, 2, delta=0.01)         # lo que anota Aligera
        carpeta = self.casa / "Applications" / "Estudio"                    # una carpeta con apps dentro
        (carpeta / "2025").mkdir(parents=True)
        os.rename(app, carpeta / "2025" / "Juego.app")
        self.assertAlmostEqual((time.time() - real(carpeta)) / DIA, 2, delta=0.01)

    def test_caches_grandes_menos_las_del_sistema(self):
        caches = self.casa / "Library" / "Caches"
        for nombre in ("com.ejemplo.editor", "com.apple.Safari", "chica"):
            (caches / nombre).mkdir(parents=True)
            (caches / nombre / "dato").write_text("x")
        (self.casa / ".npm" / "_cacache").mkdir(parents=True)
        self.d.tamanos.update({str(caches / "com.ejemplo.editor"): 3000.0, str(caches / "com.apple.Safari"): 3000.0,
                               str(self.casa / ".npm"): 2000.0})
        hallazgos = self.hallazgos(dk.analizar_caches, min_cache_mb=1024)
        self.assertEqual(sorted(h["titulo"] for h in hallazgos), ["Caché de npm", "Caché de «com.ejemplo.editor»"])
        self.assertEqual({h["accion"] for h in hallazgos}, {"borrar"})
        informe = {"hallazgos": list(hallazgos)}
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"] for h in hallazgos])
        self.assertEqual([l["tipo"] for l in r["lineas"]], ["ok", "ok"])
        self.assertFalse((caches / "com.ejemplo.editor").exists() or (self.casa / ".npm").exists())
        self.assertTrue((caches / "com.apple.Safari").exists() and caches.exists())

    def test_la_cache_de_herramientas_va_a_la_papelera_y_la_de_gradle_espera_a_gradle(self):
        for relativa in (".cache/modelos", ".gradle/caches/modules-2"):
            (self.casa / relativa).mkdir(parents=True)
            (self.casa / relativa / "dato").write_text("x")
        (self.casa / ".gradle" / "gradle.properties").write_text("ajuste=1\n")
        por = {h["titulo"]: h for h in self.hallazgos(dk.analizar_caches)}
        self.assertEqual((por["Caché de herramientas"]["accion"], por["Caché de Gradle"]["accion"]), ("papelera", "borrar"))
        varias = por["Caché de herramientas"]
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [varias]}, [varias["id"]])
        self.assertEqual(r["lineas"][0]["texto"], "Llevé a la Papelera la caché de herramientas (0 MB).")
        self.assertEqual((self.casa / ".Trash" / "Cache de herramientas" / "modelos" / "dato").read_text(), "x")
        self.assertFalse((self.casa / ".cache").exists())
        gradle = por["Caché de Gradle"]
        self.d.gradle_abierto = True
        self.assertIn("Gradle está abierto", dk.aplicar(self.d, self.cfg(), {"hallazgos": [gradle]}, [gradle["id"]])["lineas"][0]["texto"])
        self.d.gradle_abierto, self.d.compilando = False, True
        self.assertIn("hay una compilación en marcha", dk.aplicar(self.d, self.cfg(), {"hallazgos": [gradle]}, [gradle["id"]])["lineas"][0]["texto"])
        self.assertTrue((self.casa / ".gradle" / "caches" / "modules-2" / "dato").exists())
        self.d.compilando = False
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [gradle]}, [gradle["id"]])
        self.assertEqual(r["lineas"][0]["texto"], "Borré la caché de Gradle (0 MB).")
        self.assertFalse((self.casa / ".gradle" / "caches").exists())
        self.assertTrue((self.casa / ".gradle" / "gradle.properties").exists())       # solo la caché, no los ajustes de Gradle

    def test_una_carpeta_grande_sin_git_solo_se_avisa(self):
        vieja = self.casa / "Developer" / "Apuntes de 2024"
        vieja.mkdir()
        (vieja / "tesis.txt").write_text("x")
        envejecer(vieja, 200)
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "carpeta")
        self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
        self.assertIn("No tiene copia en git", h["consejo"])


class DiscoAplicarConCuidado(CasoDeDisco):
    def test_una_cache_activa_o_de_cuidado_no_se_borra_ni_pidiendola_por_id(self):
        for clase in ("activo", "cuidado"):
            with self.subTest(clase=clase):
                ruta = self.casa / "Library" / "Caches" / clase
                ruta.mkdir(parents=True)
                archivo = ruta / "datos"
                archivo.write_text("conservar")
                h = dk.hallazgo("cache", str(ruta), "Caché de prueba", "", 1, clase, "", ruta=ruta)
                h["accion"] = "borrar"   # el informe pide el borrado pese a la clase
                r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
                self.assertTrue(archivo.is_file())
                self.assertEqual(archivo.read_text(), "conservar")
                self.assertEqual(r["lineas"], [{"tipo": "aviso", "texto": "Caché de prueba: esto no lo borra Aligera; decide tú."}])

    def test_el_proyecto_va_a_la_papelera_entero(self):
        ruta = self.proyecto()
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "proyecto")
        anotado = []
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]], anotado.append)
        self.assertEqual(r["lineas"][0], {"tipo": "ok", "texto": "Llevé a la Papelera el proyecto «Finanzas» (0 MB)."})
        self.assertEqual(len(anotado), 1)
        self.assertFalse(ruta.exists())
        self.assertTrue((self.casa / ".Trash" / "Finanzas" / ".git").is_dir())      # con su historial: se puede devolver
        self.assertEqual(informe["hallazgos"], [])

    def test_un_proyecto_fuera_de_la_carpeta_personal_no_se_toca(self):
        fuera = self.raiz / "otro-disco" / "Proyectos"       # alguien lo puso a mano en config.json
        fuera.mkdir(parents=True)
        os.rename(self.proyecto(), fuera / "Finanzas")
        cfg = self.cfg(carpetas_proyectos=[str(fuera)])
        informe = dk.analizar(self.d, cfg)
        h = self.uno(informe["hallazgos"], "proyecto")
        self.assertEqual((h["clase"], h["ruta"]), ("contigo", str(fuera / "Finanzas")))     # el análisis sí lo ve…
        r = dk.aplicar(self.d, cfg, informe, [h["id"]])
        self.assertEqual(r["lineas"][0], {"tipo": "aviso", "texto": "Proyecto «Finanzas»: está fuera de tu carpeta personal; no lo toco."})
        self.assertTrue((fuera / "Finanzas" / ".git").is_dir())                             # …pero al borrar no lo toca
        self.assertFalse((self.casa / ".Trash").exists())

    def test_no_pisa_lo_que_ya_hay_en_la_papelera_con_ese_nombre(self):
        (self.casa / ".Trash" / "Finanzas").mkdir(parents=True)
        self.proyecto()
        informe = dk.analizar(self.d, self.cfg())
        dk.aplicar(self.d, self.cfg(), informe, [self.uno(informe["hallazgos"], "proyecto")["id"]])
        self.assertEqual(len(list((self.casa / ".Trash").iterdir())), 2)

    def test_si_cambio_despues_del_analisis_no_se_borra(self):
        ruta = self.proyecto()
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "proyecto")
        (ruta / "codigo.swift").write_text("let a = 7\n")
        git_de_prueba(ruta, "commit", "-q", "-am", "trabajo nuevo", dias=60)
        envejecer(ruta, 60)
        r = dk.aplicar(self.d, self.cfg(), informe, [h["id"]])
        self.assertEqual(r["lineas"][0]["tipo"], "aviso")
        self.assertIn("cambió desde el análisis", r["lineas"][0]["texto"])
        self.assertIn("1 commit sin subir", r["lineas"][0]["texto"])
        self.assertTrue(ruta.exists())
        self.assertEqual(len(informe["hallazgos"]), 1)

    def test_al_borrar_siempre_se_pregunta_al_remoto_aunque_el_analisis_no_lo_hiciera(self):
        ruta = self.proyecto()
        sin_linea = self.cfg(comprobar_en_linea=False)
        informe = dk.analizar(self.d, sin_linea)
        git_de_prueba(self.raiz / "remotos" / "Finanzas.git", "update-ref", "-d", "refs/heads/main")
        r = dk.aplicar(self.d, sin_linea, informe, [self.uno(informe["hallazgos"], "proyecto")["id"]])
        self.assertIn("ya no tiene todo lo que hay aquí", r["lineas"][0]["texto"])
        self.assertTrue(ruta.exists())

    def test_un_informe_manipulado_no_hace_borrar_otra_cosa(self):
        ruta = self.proyecto()
        valioso = self.casa / "Documents" / "Tesis"
        valioso.mkdir(parents=True)
        (valioso / "tesis.docx").write_text("años de trabajo")
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "proyecto")
        casos = [
            dict(h, ruta=str(valioso)),                                                   # fuera de las carpetas de proyectos
            dict(h, ruta=str(self.casa)),                                                 # la carpeta personal
            dict(h, ruta=str(ruta / ".." / ".." / "Documents" / "Tesis")),                # con «..»
            dict(h, tipo="derived", accion="borrar", clase="sola", ruta=str(valioso)),    # haciéndola pasar por compilación
            dict(h, tipo="cache", accion="borrar", ruta=str(self.casa / "Library" / "Caches")),
            dict(h, tipo="cache", accion="borrar", ruta=str(valioso)),
            dict(h, tipo="descarga", ruta=str(valioso)),
            dict(h, tipo="compilacion", ruta=str(valioso), extra={"proyecto": str(self.casa / "Documents"), "ignorado": "Tesis"}),
            dict(h, tipo="chats", ruta=str(valioso), extra={"archivos": ["tesis.docx"]}),
            dict(h, tipo="sim", accion="simulador", ruta=str(valioso), extra={"udid": UDID}),
            dict(h, tipo="inventado", ruta=str(valioso)),
        ]
        (self.casa / "Library" / "Caches").mkdir(parents=True)
        for caso in casos:
            caso = dict(caso, id="x:1")
            r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [caso]}, ["x:1"])
            self.assertEqual(r["lineas"][0]["tipo"], "aviso", caso)
            self.assertEqual((r["liberado_mb"], r["papelera_mb"]), (0, 0))
        self.assertEqual((valioso / "tesis.docx").read_text(), "años de trabajo")
        self.assertTrue(ruta.exists() and (self.casa / "Library" / "Caches").exists())
        self.assertFalse((self.casa / ".Trash").exists())
        self.assertEqual(self.d.simuladores_borrados, [])

    def test_un_repositorio_fuera_de_las_carpetas_de_proyectos_no_se_toca(self):
        ruta = self.proyecto()
        informe = dk.analizar(self.d, self.cfg())
        h = self.uno(informe["hallazgos"], "proyecto")
        (self.casa / "Otros").mkdir()
        otro = self.casa / "Otros" / "Finanzas"
        os.rename(ruta, otro)
        envejecer(otro, 60)
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [dict(h, ruta=str(otro))]}, [h["id"]])
        self.assertIn("no está en tus carpetas de proyectos", r["lineas"][0]["texto"])
        self.assertTrue((otro / "codigo.swift").exists())

    def test_de_xcode_solo_borra_compilaciones_y_simbolos(self):
        xcode = self.casa / "Library" / "Developer" / "Xcode"
        archivada = xcode / "Archives" / "2026-01-01"
        compilacion = xcode / "DerivedData" / "Vieja-abcdefghijklmnopqrstuvwxyzab"
        for carpeta in (archivada, compilacion):
            carpeta.mkdir(parents=True)
            envejecer(carpeta, 90)
        casos = [dk.hallazgo("derived", "a", "Compilación de Xcode de «X»", "", 500, "sola", "", accion="borrar", ruta=archivada),
                 dk.hallazgo("soporte", "b", "Símbolos de X", "", 500, "sola", "", accion="borrar", ruta=compilacion),
                 dk.hallazgo("derived", "c", "Compilación de Xcode de «X»", "", 500, "sola", "", accion="borrar", ruta=xcode / "DerivedData")]
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": casos}, ["seguro"])
        self.assertEqual([l["tipo"] for l in r["lineas"]], ["aviso"] * 3)
        self.assertTrue(all("la ruta no es la esperada" in l["texto"] for l in r["lineas"]))
        self.assertTrue(archivada.exists() and compilacion.exists())

    def test_aligera_no_se_propone_ni_se_borra_a_si_misma(self):
        ruta = self.proyecto("aligera")
        self.addCleanup(setattr, dk, "DIR", dk.DIR)
        dk.DIR = ruta
        self.assertEqual([h for h in self.hallazgos(dk.analizar_proyectos) if h["tipo"] == "proyecto"], [])
        h = dk.hallazgo("proyecto", str(ruta), "Proyecto «aligera»", "", 500, "contigo", "", accion="papelera", ruta=ruta)
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
        self.assertEqual(r["lineas"][0]["texto"], "Proyecto «aligera»: no se toca.")
        self.assertTrue(ruta.exists())

    def test_no_sigue_enlaces(self):
        valioso = self.raiz / "fuera" / "Tesis"
        valioso.mkdir(parents=True)
        bajadas = self.casa / "Downloads"
        bajadas.mkdir()
        os.symlink(valioso, bajadas / "enlace")
        os.symlink(self.raiz / "fuera", self.casa / "Developer" / "atajo")
        self.assertFalse(dk.dentro_de(bajadas / "enlace", bajadas))
        self.assertFalse(dk.dentro_de(self.casa / "Developer" / "atajo" / "Tesis", self.casa / "Developer"))
        self.assertFalse(dk.dentro_de(bajadas, bajadas))
        self.assertFalse(dk.dentro_de(bajadas / ".." / "Developer", bajadas))
        (bajadas / "real.zip").write_text("x")
        self.assertTrue(dk.dentro_de(bajadas / "real.zip", bajadas))
        h = dk.hallazgo("descarga", "enlace", "Descarga «enlace»", "", 500, "contigo", "", accion="papelera", ruta=bajadas / "enlace")
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
        self.assertEqual(r["lineas"][0]["tipo"], "aviso")
        self.assertTrue(valioso.exists() and os.path.islink(bajadas / "enlace"))

    def test_pedir_algo_que_no_esta_en_el_analisis_no_hace_nada(self):
        ruta = self.proyecto()
        informe = dk.analizar(self.d, self.cfg())
        r = dk.aplicar(self.d, self.cfg(), informe, ["proyecto:/otra/cosa"])
        self.assertEqual(r["lineas"][0]["tipo"], "error")
        self.assertTrue(ruta.exists())
        self.assertEqual(dk.aplicar(self.d, self.cfg(), {"hallazgos": []}, ["seguro"])["lineas"][0]["texto"], "No hay nada que limpiar.")

    def test_descarga_solo_se_mueve_desde_el_primer_nivel_de_descargas(self):
        for relativa in ("Documents/contrato.pdf", "Downloads/sub/x.dmg"):
            with self.subTest(ruta=relativa):
                ruta = self.casa / relativa
                ruta.parent.mkdir(parents=True)
                ruta.write_bytes(b"guardar")
                envejecer(ruta, 120)
                datos = ruta.stat()
                titulo = "Descarga «%s»" % ruta.name
                h = dk.hallazgo("descarga", ruta.name, titulo, "", self.d.tam_archivo_mb(ruta), "contigo", "",
                                accion="papelera", ruta=ruta, inodo=datos.st_ino, tam_bytes=datos.st_size)
                r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
                self.assertTrue(ruta.is_file())
                self.assertEqual(ruta.read_bytes(), b"guardar")
                self.assertEqual(r["lineas"][0], {"tipo": "aviso", "texto": titulo + ": la ruta no es la esperada; no la toco."})


class DiscoInformeYOrdenes(CasoDeDisco):
    def test_ordenes_directas_del_disco_con_ajustes_danados(self):
        self.d.carpeta.mkdir()
        ruta = self.d.carpeta / "config.json"
        contenido = '{"disco": null,}'
        ruta.write_text(contenido)
        informe = '{"cuando": 7}'
        self.d.ruta_informe.write_text(informe)
        error = v.mensaje_de_config(v.cargar_config(ruta)["_error_config"])
        ordenes = (["analizar"], ["aplicar", "seguro"], ["ajuste", "dias_proyecto", "45"],
                   ["carpeta", "quitar", "~/Documents"], ["ajustes"], ["informe"])
        with patch.object(dk, "analizar", side_effect=AssertionError("empezó a analizar")), \
                patch.object(dk, "aplicar", side_effect=AssertionError("intentó borrar")), patch.object(os, "nice"):
            for orden in ordenes:
                with self.subTest(orden=orden):
                    salida = StringIO()
                    with redirect_stdout(salida):
                        codigo = dk.principal(orden + ["--json"], d=self.d)
                    datos = json.loads(salida.getvalue())
                    self.assertEqual(codigo, 0 if orden[0] in ("informe", "ajustes") else 1)
                    if orden[0] == "informe":
                        self.assertEqual(datos, {"cuando": 7})
                    elif orden[0] == "aplicar":
                        self.assertEqual(datos, {"lineas": [{"tipo": "error", "texto": error}],
                                                 "liberado_mb": 0, "papelera_mb": 0})
                    else:
                        self.assertEqual(datos["error"], error)
                        if orden[0] in ("ajustes", "ajuste", "carpeta"):
                            self.assertEqual(datos["numeros"], {})
                    self.assertEqual(ruta.read_text(), contenido)
                    self.assertEqual(self.d.ruta_informe.read_text(), informe)
                    self.assertFalse(self.d.ruta_progreso.exists())

    def test_disco_py_ajustes_json_entrega_lo_que_lee_la_app(self):
        motor = self.d.carpeta
        motor.mkdir()
        for modulo in (v, dk, reglas):
            shutil.copy(modulo.__file__, motor)
        (motor / "config.json").write_text(json.dumps({"disco": {
            "dias_proyecto": 47, "comprobar_en_linea": False, "carpetas_proyectos": ["~/Developer", "~/Otra"]
        }}), encoding="utf-8-sig")
        ejecucion = subprocess.run([sys.executable, str(motor / "disco.py"), "ajustes", "--json"],
                                   cwd=motor, env=dict(os.environ, HOME=str(self.casa)),
                                   capture_output=True, text=True, timeout=15)
        self.assertEqual(ejecucion.returncode, 0, ejecucion.stderr)
        datos = json.loads(ejecucion.stdout)
        fabrica = {k: dk.CONFIG_DISCO[k] for k in dk.AJUSTABLES}
        self.assertEqual(datos["de_fabrica"], fabrica)
        self.assertEqual(datos["numeros"], dict(fabrica, dias_proyecto=47))
        self.assertIs(datos["comprobar_en_linea"], False)
        self.assertIs(datos["cambiado"], True)
        self.assertIsNone(datos["error"])
        self.assertEqual(datos["carpetas"], [{"ruta": "~/Developer", "existe": True}, {"ruta": "~/Otra", "existe": False}])

    def test_el_informe_ordena_suma_y_explica(self):
        self.proyecto()
        ruta = self.casa / "Library" / "Developer" / "Xcode" / "DerivedData" / "Vieja-abcdefghijklmnopqrstuvwxyzab"
        (ruta / "Build").mkdir(parents=True)
        envejecer(ruta, 30)
        bajadas = self.casa / "Downloads"
        bajadas.mkdir()
        (bajadas / "peli.mkv").write_text("x")
        envejecer(bajadas / "peli.mkv", 100)
        (self.casa / "Applications" / "Juego.app").mkdir(parents=True)
        en_uso = ruta.parent / "Nueva-abcdefghijklmnopqrstuvwxyzab"        # compilada hoy: se muestra, pero no se suma
        (en_uso / "Build").mkdir(parents=True)
        self.d.tamanos.update({str(ruta): 4000.0, str(self.casa / "Developer" / "Finanzas"): 700.0, str(en_uso): 2000.0,
                               str(bajadas / "peli.mkv"): 300.0, str(self.casa / "Applications" / "Juego.app"): 60000.0})
        informe = dk.analizar(self.d, self.cfg())
        self.assertEqual([(h["tipo"], h["clase"]) for h in informe["hallazgos"]],
                         [("derived", "sola"), ("app", "contigo"), ("proyecto", "contigo"), ("descarga", "contigo"), ("derived", "activo")])
        self.assertEqual((informe["sola_mb"], informe["contigo_mb"]), (4000.0, 61000.0))    # lo mismo que suma la lista «decides tú»
        self.assertEqual([h["area"] for h in informe["hallazgos"]], ["xcode", "apps", "proyectos", "descargas", "xcode"])
        self.assertEqual({a["clave"] for a in informe["areas"]} >= {"xcode", "simuladores", "proyectos", "claude", "descargas", "apps", "caches"}, True)
        self.assertTrue(all(a["que_es"] and h["que_es"] for a in informe["areas"] for h in informe["hallazgos"]))
        self.assertGreater(informe["disco"]["total_mb"], informe["disco"]["libre_mb"])
        json.dumps(informe)       # todo se puede guardar

    def test_una_parte_que_falla_no_tumba_el_analisis(self):
        self.proyecto()
        original = dk.FASES
        self.addCleanup(setattr, dk, "FASES", original)

        def rota(d, a):
            raise RuntimeError("se rompió")
        dk.FASES = (("Rota", rota),) + tuple(f for f in original if f[0] == "Proyectos")
        informe = dk.analizar(self.d, self.cfg())
        self.assertEqual([h["tipo"] for h in informe["hallazgos"]], ["proyecto"])
        self.assertIn("No pude analizar esta parte", " ".join(a["que_es"] for a in informe["areas"]))

    def correr(self, *args):
        import contextlib, io
        salida = io.StringIO()
        anotado = []
        with contextlib.redirect_stdout(salida):
            codigo = dk.principal(list(args), self.cfg(), anotado.append, self.d)
        return codigo, salida.getvalue(), anotado

    def test_las_ordenes_analizar_informe_y_aplicar(self):
        ruta = self.proyecto()
        self.assertIn("Todavía no hay ningún análisis", self.correr("informe")[1])
        self.assertEqual(self.correr("aplicar", "seguro", "--json")[0], 1)
        codigo, texto, anotado = self.correr("analizar")
        self.assertEqual(codigo, 0)
        self.assertIn("Recomiendo borrarlo, pero decides tú", texto)
        self.assertIn("Proyecto «Finanzas»", texto)
        self.assertIn("Qué ocupa:", texto)
        self.assertEqual(len(anotado), 1)
        self.assertTrue(anotado[0].startswith("[disco] Análisis del disco: "))
        self.assertTrue(self.d.ruta_informe.exists())
        self.assertFalse(self.d.ruta_progreso.exists())
        guardado = json.loads(self.correr("informe", "--json")[1])
        self.assertEqual([h["tipo"] for h in guardado["hallazgos"]], ["proyecto"])
        self.assertIn("id: proyecto:%s" % ruta, self.correr("informe", "--todo")[1])
        codigo, texto, anotado = self.correr("aplicar", guardado["hallazgos"][0]["id"], "--json")
        self.assertEqual(json.loads(texto)["lineas"][0]["tipo"], "ok")
        self.assertFalse(ruta.exists())
        self.assertEqual(json.loads(self.d.ruta_informe.read_text())["hallazgos"], [])      # el informe guardado queda al día

    def test_los_ajustes_se_ven_y_se_cambian_con_ordenes(self):
        config = self.d.carpeta / "config.json"
        original = json.dumps({"umbral_libre_pct": 10, "reglas": {"gradle": True}, "nunca_tocar": ["com.apple.finder"]},
                              ensure_ascii=False, indent=2) + "\n"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(original)
        datos = json.loads(self.correr("ajustes", "--json")[1])
        self.assertEqual((datos["numeros"]["dias_proyecto"], datos["de_fabrica"]["dias_proyecto"], datos["comprobar_en_linea"],
                          datos["cambiado"], datos["error"]), (30, 30, True, False, None))
        self.assertEqual(datos["carpetas"][:2], [{"ruta": "~/Developer", "existe": True}, {"ruta": "~/Documents", "existe": False}])
        codigo, texto, anotado = self.correr("ajuste", "dias_proyecto", "45", "--json")
        datos = json.loads(texto)
        self.assertEqual((codigo, datos["numeros"]["dias_proyecto"], datos["de_fabrica"]["dias_proyecto"], datos["cambiado"]), (0, 45, 30, True))
        self.assertEqual(anotado, ["Ajuste cambiado por el usuario: disco: dias_proyecto = 45"])
        self.assertEqual(json.loads(config.read_text())["disco"], {"dias_proyecto": 45})
        self.assertEqual(dk.ajustes(json.loads(config.read_text()))["dias_proyecto"], 45)       # y el análisis lo usa
        for mal in (("dias_proyecto", "0"), ("dias_proyecto", "cien"), ("dias_proyecto", "99999"), ("dias_proyecto", "-5"),
                    ("min_app_mb", "5"), ("carpetas_proyectos", "/"), ("comprobar_en_linea", "quizá"), ("dias_proyecto",)):
            codigo, texto, anotado = self.correr("ajuste", *mal, "--json")
            self.assertEqual((codigo, anotado), (1, []), mal)
            self.assertTrue(json.loads(texto)["error"], mal)
        self.assertEqual(json.loads(config.read_text())["disco"], {"dias_proyecto": 45})
        self.correr("ajuste", "comprobar_en_linea", "no")
        self.assertEqual(json.loads(config.read_text())["disco"], {"dias_proyecto": 45, "comprobar_en_linea": False})
        self.assertFalse(json.loads(self.correr("ajustes", "--json")[1])["comprobar_en_linea"])
        self.correr("ajuste", "comprobar_en_linea", "si")           # el de fábrica no se guarda: se quita la línea
        self.correr("ajuste", "dias_proyecto", "fabrica")
        self.assertEqual(config.read_text(), original)                # config.json queda como estaba, letra por letra
        self.correr("ajuste", "min_mb", "500")
        self.correr("ajuste", "dias_app", "120")
        texto = self.correr("ajustes")[1]
        self.assertIn("dias_app                       120   (de fábrica: 90)", texto)
        self.correr("ajuste", "fabrica")
        self.assertEqual(config.read_text(), original)

    def test_las_carpetas_donde_se_buscan_proyectos(self):
        (self.casa / "Trabajo").mkdir()
        (self.casa / "Library" / "Cosas").mkdir(parents=True)
        fuera = self.raiz / "fuera"
        fuera.mkdir()
        config = self.d.carpeta / "config.json"
        codigo, texto, anotado = self.correr("carpeta", "agregar", str(self.casa / "Trabajo"), "--json")
        self.assertEqual(codigo, 0)
        self.assertEqual(anotado, ["Ajuste cambiado por el usuario: disco: ahora también se buscan proyectos en ~/Trabajo"])
        self.assertIn({"ruta": "~/Trabajo", "existe": True}, json.loads(texto)["carpetas"])
        self.assertEqual(self.correr("carpeta", "agregar", str(self.casa / "Trabajo"))[2], [])       # dos veces no la repite
        lista = json.loads(config.read_text())["disco"]["carpetas_proyectos"]
        self.assertEqual(lista, dk.CONFIG_DISCO["carpetas_proyectos"] + ["~/Trabajo"])
        for mala in (str(self.casa), str(self.casa.parent), "/", str(fuera), str(self.casa / "Library" / "Cosas"),
                     str(self.casa / "NoExiste"), "relativa"):
            codigo, texto, anotado = self.correr("carpeta", "agregar", mala, "--json")
            self.assertEqual((codigo, anotado), (1, []), mala)
            self.assertTrue(json.loads(texto)["error"])
        porque = lambda mala: json.loads(self.correr("carpeta", "agregar", mala, "--json")[1])["error"]
        self.assertEqual(porque(str(self.casa)), "Elige una carpeta más concreta que tu carpeta personal entera.")
        self.assertEqual(porque(str(fuera)), "Solo busco proyectos dentro de tu carpeta personal.")
        self.assertEqual(json.loads(config.read_text())["disco"]["carpetas_proyectos"], lista)
        self.assertEqual(self.correr("carpeta", "quitar", "~/NoEstaba")[0], 1)
        self.correr("carpeta", "quitar", "~/Trabajo")
        self.assertNotIn("disco", json.loads(config.read_text()))     # de vuelta a las de fábrica: no queda nada guardado
        self.correr("carpeta", "quitar", "~/Developer")             # y el análisis busca donde dice la lista
        raices = dk.raices_de_proyectos(self.d, dk.ajustes(json.loads(config.read_text())))
        self.assertNotIn(self.casa / "Developer", raices)
        self.assertIn(self.casa / "Documents", raices)

    def test_no_arranca_dos_analisis_a_la_vez(self):
        pid = os.getpid() + 1
        dk.guardar_json(self.d.ruta_progreso, {"pid": pid, "fase": "Proyectos", "paso": 3, "de": 7, "cuando": time.time()})
        with patch.object(dk.os, "kill", return_value=None) as comprobar:
            codigo, texto, _ = self.correr("analizar")
            self.assertEqual((codigo, texto.strip()), (1, "Ya hay un análisis en marcha."))
            comprobar.assert_called_once_with(pid, 0)
        with patch.object(dk.os, "kill", side_effect=ProcessLookupError) as comprobar:
            self.assertEqual(self.correr("analizar")[0], 0)
            comprobar.assert_called_once_with(pid, 0)

    def test_palabras(self):
        self.assertEqual([dk.quieto(n, "tocado", "sin tocar") for n in (0.2, 1.5, 16)], ["tocado hoy", "tocado ayer", "sin tocar hace 16 días"])
        self.assertEqual([dk.hace(n) for n in (0.2, 1.5, 12, 59, 75, 400, 900)],
                         ["hoy", "ayer", "hace 12 días", "hace 59 días", "hace 2 meses", "hace 13 meses", "hace 2 años"])
        self.assertEqual((dk.tam(100), dk.tam(954), dk.tam(1843)), ("105 MB", "1,0 GB", "1,9 GB"))    # como el Finder
        self.assertEqual(dk.remoto_legible("git@github.com:fulano/app.git"), "github.com/fulano/app")
        self.assertEqual(dk.remoto_legible("https://x:y@gitlab.com/grupo/sub/app.git"), "gitlab.com/grupo/sub/app")
        self.assertEqual(dk.remoto_legible("/Users/x/copias/app.git"), "")
        self.assertTrue(dk.sin_valor("node_modules/") and dk.sin_valor("ios/build/") and dk.sin_valor("App.xcodeproj/xcuserdata/"))
        self.assertFalse(dk.sin_valor(".env") or dk.sin_valor("datos/local.sqlite"))


class DiscoSeguridadGit(CasoDeDisco):
    def test_cualquier_fallo_al_leer_git_deja_el_proyecto_en_cuidado(self):
        from unittest.mock import patch

        ruta = self.proyecto()
        git = self.d.git
        consultas = [("rev-parse", "--git-dir"), ("status",), ("rev-parse", "--verify"),
                     ("rev-parse", "--abbrev-ref"), ("for-each-ref",), ("stash",), ("worktree",),
                     ("rev-list",), ("remote",), ("remote", "get-url"), ("log",), ("rev-parse", "--git-path")]
        for consulta in consultas:
            def con_fallo(carpeta, *args, **opciones):
                if args[:len(consulta)] == consulta:
                    return 128, ""
                return git(carpeta, *args, **opciones)

            with self.subTest(consulta=consulta), patch.object(self.d, "git", side_effect=con_fallo):
                h = self.uno(self.hallazgos(dk.analizar_proyectos, comprobar_en_linea=False), "proyecto")
                self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
                self.assertIn("no pude leer su estado con git", h["consejo"])
                self.assertTrue(ruta.exists())

    def test_revisa_el_estado_local_despues_de_preguntar_al_remoto(self):
        from unittest.mock import patch

        for cambio in ("archivo", "rama", "stash", "fecha"):
            with self.subTest(cambio=cambio), patch.object(time, "time", return_value=time.time()):
                ruta = self.proyecto(cambio)
                h = dk.hallazgo("proyecto", str(ruta), cambio, "", 1, "contigo", "", accion="papelera", ruta=ruta)
                comprobar = dk.comprobar_en_linea

                def mientras_se_comprueba(d, estado):
                    confirmado = comprobar(d, estado)
                    self.assertIs(confirmado, True)
                    if cambio == "fecha":
                        envejecer(ruta / "codigo.swift", 50)      # sigue siendo viejo, pero ya cambió
                    else:
                        if cambio == "rama":
                            git_de_prueba(ruta, "branch", "respaldo")
                        else:
                            (ruta / "codigo.swift").write_text("un cambio sin guardar\n")
                            if cambio == "stash":
                                git_de_prueba(ruta, "stash", "-q")
                        envejecer(ruta, 60)                      # la misma fecha que antes de preguntar
                    return confirmado

                with patch.object(dk, "comprobar_en_linea", side_effect=mientras_se_comprueba):
                    r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
                self.assertEqual(r["lineas"][0]["tipo"], "aviso")
                self.assertTrue(ruta.exists())

    def test_submodulos_e_indicaciones_de_lfs_pasan_a_cuidado(self):
        ruta = self.proyecto()
        (ruta / ".git" / "info" / "exclude").write_text(".gitmodules\n.gitattributes\n")
        for senal in (".gitmodules", ".git/modules", ".gitattributes"):
            with self.subTest(senal=senal):
                marca = ruta / senal
                if senal == ".git/modules":
                    marca.mkdir()
                else:
                    marca.write_text("*.grande filter=lfs diff=lfs merge=lfs -text\n" if senal == ".gitattributes" else "")
                envejecer(ruta, 60)
                h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
                if marca.is_dir():
                    marca.rmdir()
                else:
                    marca.unlink()
                self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
                self.assertIn("tiene submódulos o archivos LFS, y no compruebo que estén subidos", h["consejo"])

    def test_los_objetos_lfs_del_principal_protegen_sus_carpetas_de_trabajo(self):
        principal = self.proyecto()
        copia = principal.parent / "Copia"
        git_de_prueba(principal, "worktree", "add", "-q", "-b", "copia", str(copia))
        (principal / ".git" / "lfs" / "objects").mkdir(parents=True)
        envejecer(principal, 60)
        envejecer(copia, 60)
        por_ruta = {h["ruta"]: h for h in self.hallazgos(dk.analizar_proyectos) if h["tipo"] == "proyecto"}
        for ruta in (principal, copia):
            with self.subTest(ruta=ruta.name):
                h = por_ruta[str(ruta)]
                self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
                self.assertIn("tiene submódulos o archivos LFS, y no compruebo que estén subidos", h["consejo"])

    def test_los_proyectos_recientes_con_submodulos_lfs_o_remoto_local_siguen_en_uso(self):
        from unittest.mock import patch
        local = self.proyecto("Local", dias=1)
        submodulos = self.proyecto("Submodulos", dias=1, remoto=False)
        (submodulos / ".gitmodules").touch()
        lfs = self.proyecto("LFS", dias=1, remoto=False)
        (lfs / ".gitattributes").write_text("*.grande filter=lfs\n")
        self.d.remotos_son_internet = False
        por_ruta = {h["ruta"]: h for h in self.hallazgos(dk.analizar_proyectos) if h["tipo"] == "proyecto"}
        for ruta in (local, submodulos, lfs):
            with self.subTest(ruta=ruta.name):
                h = por_ruta[str(ruta)]
                self.assertEqual((h["clase"], h["accion"]), ("activo", None))
                self.assertIn("En uso", h["consejo"])
        with patch.object(self.d, "git", return_value=(128, "")):
            estado = dk.estado_de_proyecto(self.d, local)
        clase, consejo = dk.juzgar_proyecto(self.d, self.ajustes(), estado)
        self.assertEqual(clase, "cuidado")
        self.assertIn("no pude leer su estado con git", consejo)

    def test_solo_cuentan_los_remotos_con_esquema_o_de_forma_scp(self):
        ruta = self.proyecto()
        self.d.remotos_son_internet = False
        for url in ("respaldo.git", ".git/respaldo.git", "carpeta/copia:vieja", "/copias/respaldo.git",
                    "file:///copias/finanzas", "FILE:///copias/finanzas", "transporte::dirección"):
            with self.subTest(url=url):
                git_de_prueba(ruta, "remote", "set-url", "origin", url)
                h = self.uno(self.hallazgos(dk.analizar_proyectos, comprobar_en_linea=False), "proyecto")
                self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
                self.assertIn("otra carpeta de esta misma Mac", h["consejo"])
        for url in ("https://example.com/copia", "git+ssh://equipo/copia", "git@equipo:repos/copia", "equipo:copia"):
            with self.subTest(url=url):
                self.assertTrue(self.d.remoto_en_internet(url))

    def test_no_poda_otra_carpeta_de_trabajo_ausente(self):
        principal = self.proyecto()
        mover = self.casa / "Developer" / "Mover"
        ausente = self.raiz / "Disco externo" / "Otro"
        for ruta in (mover, ausente):
            git_de_prueba(principal, "worktree", "add", "-q", "-b", ruta.name, str(ruta))
        ausente.rename(self.raiz / "desconectado")
        envejecer(principal, 60)          # ahí vive también el índice de la carpeta «Mover»
        envejecer(mover, 60)
        h = next(h for h in self.hallazgos(dk.analizar_proyectos) if h["ruta"] == str(mover))
        r = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
        self.assertEqual(r["lineas"][0]["tipo"], "ok", r)
        self.assertFalse(mover.exists())
        self.assertIn(str(ausente), git_de_prueba(principal, "worktree", "list", "--porcelain"))

    def test_una_carpeta_de_trabajo_bloqueada_depende_del_principal_aunque_falte(self):
        principal = self.proyecto()
        ausente = self.raiz / "Otra"
        git_de_prueba(principal, "worktree", "add", "-q", "-b", "otra", str(ausente))
        git_de_prueba(principal, "worktree", "lock", "--reason", "disco externo", str(ausente))
        ausente.rename(self.raiz / "desconectado")
        h = self.uno(self.hallazgos(dk.analizar_proyectos), "proyecto")
        self.assertEqual((h["clase"], h["accion"]), ("cuidado", None))
        self.assertIn("1 carpeta de trabajo depende de ella", h["consejo"])

    def test_git_solo_hereda_el_entorno_que_corresponde(self):
        from unittest.mock import patch

        redirigen = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES")
        ajeno = {clave: "otra copia" for clave in redirigen}
        ajeno.update(GIT_SSH_COMMAND="ssh de prueba", GIT_ASKPASS="lector de prueba", GIT_TRACE="otra señal")
        with patch.dict(os.environ, ajeno), patch.object(subprocess, "run") as ejecutar:
            ejecutar.return_value = subprocess.CompletedProcess([], 0, b"", b"")
            self.d.git(self.raiz, "status")
            entorno = ejecutar.call_args.kwargs["env"]
            self.assertTrue(set(redirigen).isdisjoint(entorno))
            for clave in ("GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_TRACE"):
                self.assertEqual(entorno[clave], ajeno[clave])
            git_de_prueba(self.raiz, "status")
            self.assertTrue(set(ajeno).isdisjoint(ejecutar.call_args.kwargs["env"]))

    def test_la_consulta_y_la_descarga_del_remoto_usan_ssh_sin_preguntas(self):
        from unittest.mock import patch

        ruta = self.proyecto()
        estado = dk.estado_de_proyecto(self.d, ruta)
        otra = self.raiz / "otra-copia"
        git_de_prueba(self.raiz, "clone", "-q", estado["url"], str(otra))
        git_de_prueba(otra, "commit", "-q", "--allow-empty", "-m", "nuevo en el remoto de prueba")
        git_de_prueba(otra, "push", "-q", "origin", "main")

        # El remoto está en una carpeta temporal. La copia local desconoce su nuevo commit y necesita fetch.
        with patch.dict(os.environ, {"GIT_SSH_COMMAND": "ssh -o BatchMode=no"}), \
                patch.object(subprocess, "run", wraps=subprocess.run) as ejecutar:
            self.assertTrue(dk.comprobar_en_linea(self.d, estado))
        for orden in ("ls-remote", "fetch"):
            with self.subTest(orden=orden):
                comandos = [llamada.kwargs["env"]["GIT_SSH_COMMAND"] for llamada in ejecutar.call_args_list
                            if orden in llamada.args[0]]
                self.assertEqual(comandos, ["ssh -o BatchMode=yes -o ConnectTimeout=8"])


class DiscoOrdenesDeBorrado(CasoDeDisco):
    def correr(self, *args):
        import contextlib
        import io
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            codigo = dk.principal(args, self.cfg(), d=self.d)
        return codigo, salida.getvalue()

    def preparar_informe(self):
        ruta = self.casa / "Library" / "Developer" / "Xcode" / "DerivedData" / "Vieja"
        ruta.mkdir(parents=True)
        envejecer(ruta, 80)
        h = self.uno(self.hallazgos(dk.analizar_xcode), "derived")
        dk.guardar_json(self.d.ruta_informe, {"cuando": 100.125, "hallazgos": [h]})
        return ruta

    def test_simular_se_rechaza_antes_de_leer_el_informe_o_borrar(self):
        from unittest.mock import patch
        ruta = self.preparar_informe()
        with patch.object(self.d, "borrar", wraps=self.d.borrar) as borrados, \
                patch.object(dk, "cargar_json", wraps=dk.cargar_json) as lecturas:
            codigo, texto = self.correr("aplicar", "seguro", "--simular")
        self.assertEqual((codigo, lecturas.call_count, borrados.call_count, ruta.exists()), (2, 0, 0, True))
        self.assertIn("Uso:", texto)

    def test_solo_acepta_los_argumentos_de_cada_orden(self):
        from unittest.mock import patch
        casos = (("desconocida",), ("informe", "--simular"), ("informe", "seguro"),
                 ("analizar", "--todo"), ("analizar", "archivo"), ("analizar", "--analisis", "1"),
                 ("aplicar", "seguro", "--todo"), ("aplicar", "seguro", "--analisis"),
                 ("aplicar", "seguro", "--analisis", "--json"), ("aplicar", "seguro", "cache:a"),
                 ("aplicar", "cualquier-cosa"), ("ajuste", "dias_app", "40", "--simular"))
        with patch.object(dk, "cargar_json", side_effect=AssertionError("se intentó leer del disco")):
            for args in casos:
                with self.subTest(args=args):
                    codigo, texto = self.correr(*args)
                    self.assertEqual(codigo, 2)
                    self.assertIn("Uso:", texto)

    def test_el_si_caducado_o_invalido_conserva_los_archivos_y_el_informe(self):
        ruta = self.preparar_informe()
        inicial = self.d.ruta_informe.read_bytes()
        error = {"lineas": [{"tipo": "error", "texto": "El análisis cambió desde que lo viste. Vuelve a mirarlo antes de borrar."}],
                 "liberado_mb": 0, "papelera_mb": 0}
        for valor in ("100.1239", "fecha", "NaN", "inf"):
            with self.subTest(valor=valor):
                codigo, texto = self.correr("aplicar", "--analisis", valor, "seguro", "--json")
                self.assertEqual((codigo, json.loads(texto)), (1, error))
                self.assertTrue(ruta.is_dir())
                self.assertEqual(self.d.ruta_informe.read_bytes(), inicial)
        self.d.ruta_informe.unlink()
        codigo, texto = self.correr("aplicar", "seguro", "--json", "--analisis", "100.125")
        self.assertEqual((codigo, json.loads(texto)), (1, error))
        self.assertFalse(self.d.ruta_informe.exists())

    def test_el_si_admite_una_diferencia_menor_de_un_milisegundo(self):
        ruta = self.preparar_informe()
        codigo, texto = self.correr("aplicar", "--json", "derived:Vieja", "--analisis", "100.1259")
        self.assertEqual((codigo, json.loads(texto)["lineas"][0]["tipo"]), (0, "ok"))
        self.assertFalse(ruta.exists())

    def test_la_documentacion_del_remoto_incluye_la_consulta_del_historial(self):
        fuente = Path(dk.__file__).read_text(encoding="utf-8")
        ajustes = fuente.split("CONFIG_DISCO = {", 1)[1].split('"comprobar_en_linea"', 1)[0]
        for texto in (dk.__doc__, ajustes):
            with self.subTest(texto=texto):
                for dato in ("git ls-remote", "git fetch", "commits", "temporal", "se borra", "siempre"):
                    self.assertIn(dato, texto)


class DiscoRaicesYAjustes(CasoDeDisco):
    def test_las_raices_anidadas_cuentan_cada_proyecto_y_su_espacio_una_vez(self):
        base = self.casa / "Developer"
        equipo = base / "Equipo"
        uno = self.proyecto("Equipo/Uno", remoto=False)
        dos = self.proyecto("Equipo/Grupo/Dos", remoto=False)
        self.d.tamanos.update({str(base): 500, str(equipo): 300})
        for raices in ([base, equipo], [equipo, base]):
            with self.subTest(raices=raices):
                ajustes = self.ajustes(carpetas_proyectos=list(map(str, raices)), profundidad_proyectos=2)
                area, hallazgos = dk.analizar_proyectos(self.d, ajustes)
                self.assertCountEqual([h["ruta"] for h in hallazgos if h["tipo"] == "proyecto"], [str(uno), str(dos)])
                self.assertEqual(area["tam_mb"], 500)
                self.assertIn("2 carpetas con git", area["detalle"])

    def test_el_informe_no_repite_ids_ni_su_tamano(self):
        from unittest.mock import patch

        def duplicados(d, a):
            h = dk.hallazgo("cache", "una", "Caché", "", 100, "sola", "", accion="borrar")
            return {"clave": "caches", "tam_mb": 100}, [h, h.copy()]

        with patch.object(dk, "FASES", [("Cachés", duplicados)]):
            informe = dk.analizar(self.d, self.cfg())
        self.assertEqual([h["id"] for h in informe["hallazgos"]], ["cache:una"])
        self.assertEqual(informe["sola_mb"], 100)

    def test_no_agrega_carpetas_de_claude_ni_sus_atajos(self):
        interna = self.casa / ".claude"
        chats = interna / "projects"
        chats.mkdir(parents=True)
        atajo = self.casa / "Atajo"
        atajo.symlink_to(chats)
        for ruta in (interna, chats, atajo):
            with self.subTest(ruta=ruta):
                self.assertEqual(dk.cambiar_carpeta(self.d, ["agregar", str(ruta)]),
                                 (False, "Ahí están tus chats y Aligera; no busco proyectos ahí."))
                self.assertFalse((self.d.carpeta / "config.json").exists())

    def test_un_proyecto_que_contiene_al_motor_se_queda_en_su_sitio(self):
        from unittest.mock import patch
        ruta = self.proyecto()
        motor = ruta / "motor"
        motor.mkdir()
        envejecer(ruta, 60)
        with patch.object(dk, "DIR", motor):
            with self.subTest(orden="analizar"):
                self.assertEqual(self.hallazgos(dk.analizar_proyectos), [])
            with self.subTest(orden="aplicar"):
                h = dk.hallazgo("proyecto", str(ruta), "Proyecto", "", 1, "contigo", "", accion="papelera", ruta=ruta)
                resultado = dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])
                self.assertEqual(resultado["lineas"][0]["texto"], "Proyecto: no se toca.")
                self.assertTrue(motor.is_dir())

    def test_config_danado_se_conserva_con_cualquier_orden_que_escribe(self):
        import contextlib, io
        ruta = self.d.carpeta / "config.json"
        ruta.parent.mkdir()
        for contenido in (b'{"incompleto"', b'["esto no es un objeto"]', b'null', b'\xff',
                          b'{"disco":[]}', b'{"otro":NaN}', b'{"otro":Infinity}'):
            for orden in (["ajuste", "dias_proyecto", "45"], ["ajuste", "fabrica"],
                          ["carpeta", "quitar", "~/Developer"]):
                with self.subTest(contenido=contenido, orden=orden):
                    ruta.write_bytes(contenido)
                    anotado, salida = [], io.StringIO()
                    with contextlib.redirect_stdout(salida):
                        codigo = dk.principal(orden + ["--json"], self.cfg(), anotado.append, self.d)
                    self.assertEqual((codigo, anotado, ruta.read_bytes()), (1, [], contenido))
                    self.assertEqual(json.loads(salida.getvalue())["error"],
                                     v.mensaje_de_config(v.cargar_config(ruta)["_error_config"]))

    def test_informe_config_y_progreso_usan_temporales_distintos_en_su_carpeta(self):
        from unittest.mock import patch
        carpeta = self.d.carpeta
        carpeta.mkdir()
        reemplazar, temporales = os.replace, []

        def observar(origen, destino):
            origen, destino = Path(origen), Path(destino)
            self.assertEqual(origen.parent, destino.parent)
            self.assertTrue(origen.name.startswith("." + destino.name + "."), origen.name)
            self.assertEqual(origen.suffix, ".tmp")       # Git ignora los *.tmp si la escritura se interrumpe
            temporales.append(origen)
            reemplazar(origen, destino)

        rutas = [self.d.ruta_informe, carpeta / "config.json", self.d.ruta_progreso]
        for ruta in rutas:
            ruta.with_suffix(".tmp").write_text("de otra escritura")
        with patch.object(os, "replace", observar):
            for n in (30, 31):
                dk.guardar_json(self.d.ruta_informe, {"cuando": n})
                dk.guardar_ajuste(self.d, "dias_proyecto", n)
                self.d.progreso("Proyectos", n, 50)
        self.assertEqual(len(set(temporales)), 6)
        self.assertEqual([ruta.with_suffix(".tmp").read_text() for ruta in rutas], ["de otra escritura"] * 3)
        self.assertTrue(all(not ruta.exists() for ruta in temporales))
        self.assertEqual(json.loads(self.d.ruta_informe.read_text())["cuando"], 31)
        self.assertEqual(json.loads((carpeta / "config.json").read_text())["disco"]["dias_proyecto"], 31)
        self.assertEqual(json.loads(self.d.ruta_progreso.read_text())["paso"], 31)


class DiscoAccionesSeguras(CasoDeDisco):
    def aplicar(self, h):
        return dk.aplicar(self.d, self.cfg(), {"hallazgos": [h]}, [h["id"]])

    def test_la_accion_debe_coincidir_con_el_tipo_y_con_la_cache(self):
        for tipo, relativa, falsa in (
                ("derived", "Library/Developer/Xcode/DerivedData/X", "papelera"),
                ("derived", "Library/Developer/Xcode/DerivedData/SinAccion", None),
                ("soporte", "Library/Developer/Xcode/iOS DeviceSupport/iPad 1", "papelera"),
                ("sim", "Library/Developer/CoreSimulator/Devices/" + UDID, "borrar"),
                ("proyecto", "Developer/Algo", "borrar"), ("compilacion", "Developer/Algo/build", "borrar"),
                ("chats", ".claude/projects/Algo", "borrar"), ("descarga", "Downloads/Algo", "borrar"),
                ("app", "Applications/Algo.app", "borrar"), ("cache", ".cache", "borrar"),
                ("cache", ".npm", "papelera"), ("cache", "Library/Caches/Algo", "papelera")):
            with self.subTest(tipo=tipo, relativa=relativa):
                ruta = self.casa / relativa
                ruta.mkdir(parents=True, exist_ok=True)
                h = dk.hallazgo(tipo, "x", "Ejemplo", "", 10, "contigo", "", accion=falsa, ruta=ruta)
                r = self.aplicar(h)
                self.assertEqual(r["lineas"], [{"tipo": "aviso", "texto":
                    "Ejemplo: El análisis no cuadra con lo que hay; vuelve a analizar."}])
                self.assertTrue(ruta.is_dir())
                self.assertEqual((r["liberado_mb"], r["papelera_mb"]), (0, 0))

        cache = self.casa / ".cache"
        (cache / "modelo").write_text("conservar")
        self.d.tamanos[str(cache)] = 20.0
        h = next(h for h in self.hallazgos(dk.analizar_caches) if h["ruta"] == str(cache))
        r = self.aplicar(h)
        self.assertEqual((r["lineas"][0]["tipo"], r["liberado_mb"], r["papelera_mb"]), ("ok", 0, 20.0))
        self.assertEqual((self.casa / ".Trash" / "Cache de herramientas" / "modelo").read_text(), "conservar")

    def test_una_app_que_solo_se_aviso_no_se_mueve_al_cambiar_la_accion(self):
        ruta = self.casa / "Applications" / "Aligera.app"
        (ruta / "Contents").mkdir(parents=True)
        (ruta / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": dk.IDENTIDAD_PROPIA}))
        h = self.uno(self.hallazgos(dk.analizar_apps, min_app_sin_pistas_mb=0), "app")
        self.assertIsNone(h["accion"])
        h["accion"] = "papelera"
        r = self.aplicar(h)
        self.assertIn("El análisis no cuadra con lo que hay; vuelve a analizar.", r["lineas"][0]["texto"])
        self.assertTrue(ruta.is_dir())

    def test_papelera_con_nombre_fecha_y_numeros_ocupados(self):
        from unittest.mock import patch
        self.d.ahora = lambda: AHORA
        ruta = self.casa / "copia"
        ruta.write_text("original")
        papelera = self.casa / ".Trash"
        papelera.mkdir()
        fechado = "copia " + time.strftime("%Y-%m-%d %H.%M.%S", time.localtime(AHORA))
        # También fija la fecha de quien consulte el reloj directamente.
        reloj = patch.object(dk.time, "strftime", return_value=fechado[len("copia "):])
        reloj.start()
        self.addCleanup(reloj.stop)
        for nombre in ("copia", fechado):
            (papelera / nombre).write_text(nombre)
        destino = self.d.a_la_papelera(ruta)
        self.assertEqual((papelera / fechado).read_text(), fechado)
        self.assertEqual(destino, papelera / (fechado + " 2"))
        self.assertEqual([(papelera / nombre).read_text() for nombre in ("copia", fechado, fechado + " 2")],
                         ["copia", fechado, "original"])
        ruta.write_text("otra")
        for n in range(3, 100):
            (papelera / ("%s %d" % (fechado, n))).write_text(str(n))
        self.assertIsNone(self.d.a_la_papelera(ruta))
        self.assertEqual((ruta.read_text(), (papelera / (fechado + " 99")).read_text()), ("otra", "99"))

    def test_borrado_incompleto_cuenta_solo_los_bloques_que_desaparecen(self):
        from unittest.mock import patch
        ruta = self.casa / ".npm"
        ruta.mkdir()
        protegido = ruta / "protegido"
        protegido.write_text("se queda")
        otro = ruta / "otro"
        otro.write_bytes(os.urandom(1024 * 1024))
        esperado = round(self.d.tam_archivo_mb(otro), 1)
        self.assertGreater(esperado, 0)
        h = self.uno(self.hallazgos(dk.analizar_caches), "cache")
        h["tam_mb"] = 9999.0                   # el tamaño del informe ha quedado anticuado
        original = os.unlink

        def sin_permiso(archivo, *args, **opciones):
            if Path(archivo).name == protegido.name:
                raise PermissionError()
            return original(archivo, *args, **opciones)

        with patch.object(os, "unlink", sin_permiso):
            r = self.aplicar(h)
            self.assertEqual(r["lineas"], [{"tipo": "aviso", "texto":
                "Caché de npm: Borré una parte; el resto no se pudo borrar (permisos)."}])
            self.assertEqual((r["liberado_mb"], r["papelera_mb"]), (esperado, 0))
            self.assertFalse(otro.exists())
            self.assertEqual(protegido.read_text(), "se queda")
            # Borrar una entrada vacía también cambia la carpeta aunque no libere bloques.
            (ruta / "vacio").touch()
            self.assertIn("Borré una parte", self.aplicar(h)["lineas"][0]["texto"])
            intacto = self.aplicar(h)
            self.assertIn("no pude completar el borrado", intacto["lineas"][0]["texto"])
            self.assertEqual(intacto["liberado_mb"], 0)
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "ok")
        self.assertFalse(ruta.exists())

    def test_cocoapods_solo_ofrece_y_borra_los_indices_publicos(self):
        base = self.casa / ".cocoapods" / "repos"
        for nombre in ("trunk", "master", "equipo"):
            (base / nombre).mkdir(parents=True)
            (base / nombre / "spec").write_text(nombre)
        hs = self.hallazgos(dk.analizar_caches)
        self.assertEqual({h["ruta"] for h in hs}, {str(base / "trunk"), str(base / "master")})
        for h in hs:
            self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "ok")
        for ruta in (base, base / "equipo"):
            antiguo = dict(hs[0], ruta=str(ruta))
            self.assertEqual(self.aplicar(antiguo)["lineas"][0]["tipo"], "aviso")
        self.assertEqual((base / "equipo" / "spec").read_text(), "equipo")

    def test_descarga_abierta_o_cambiada_desde_el_analisis(self):
        ruta = self.casa / "Downloads" / "notas.pdf"
        ruta.parent.mkdir()
        for cambio in ("uso", "fecha", "inodo", "tamaño", "informe antiguo"):
            with self.subTest(cambio=cambio):
                ruta.write_text("notas")
                envejecer(ruta, 120)
                self.d.usos.clear()
                h = self.uno(self.hallazgos(dk.analizar_descargas), "descarga")
                if cambio == "uso":
                    self.d.usos[str(ruta)] = self.d.ahora()
                elif cambio == "fecha":
                    os.utime(ruta)
                elif cambio == "inodo":
                    otro = self.casa / "otro"
                    otro.write_text("otras")
                    envejecer(otro, 120)
                    os.replace(otro, ruta)
                elif cambio == "tamaño":
                    ruta.write_text("añadí una página")
                    envejecer(ruta, 120)
                else:
                    h["extra"] = {}
                r = self.aplicar(h)
                self.assertEqual(r["lineas"][0]["tipo"], "aviso")
                self.assertIn("se abrió o cambió después del análisis; vuelve a analizar", r["lineas"][0]["texto"])
                self.assertTrue(ruta.exists())

    def test_cache_sustituida_por_archivo_o_enlace(self):
        ruta = self.casa / ".npm"
        ruta.mkdir()
        h = self.uno(self.hallazgos(dk.analizar_caches), "cache")
        ruta.rmdir()
        ruta.write_text("guardar")
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        self.assertEqual(ruta.read_text(), "guardar")
        destino = self.casa / "apuntes"
        ruta.rename(destino)
        ruta.symlink_to(destino)
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        self.assertTrue(ruta.is_symlink())
        self.assertEqual(destino.read_text(), "guardar")

    def test_descarga_en_carpeta_cuyo_contenido_crecio(self):
        ruta = self.casa / "Downloads" / "paquete"
        (ruta / "subcarpeta").mkdir(parents=True)
        archivo = ruta / "subcarpeta" / "notas"
        archivo.write_text("abc")
        envejecer(ruta, 120)
        h = self.uno(self.hallazgos(dk.analizar_descargas), "descarga")
        archivo.write_text("abcd")     # mismo inodo y tamaño de la carpeta e iguales bloques en disco
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        self.assertEqual(archivo.read_text(), "abcd")

    def test_compilacion_huerfana_recupera_su_proyecto_o_vuelve_a_usarse(self):
        from datetime import datetime, timezone
        ruta = self.casa / "Library/Developer/Xcode/DerivedData/Proyecto"
        ruta.mkdir(parents=True)
        proyecto = self.casa / "Developer/Proyecto"
        info = {"WorkspacePath": str(proyecto)}
        (ruta / "info.plist").write_bytes(plistlib.dumps(info))
        envejecer(ruta, 3)
        h = self.uno(self.hallazgos(dk.analizar_xcode), "derived")
        self.assertEqual(h["clase"], "sola")
        proyecto.mkdir()
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        proyecto.rmdir()
        info["LastAccessedDate"] = datetime.now(timezone.utc).replace(tzinfo=None)
        (ruta / "info.plist").write_bytes(plistlib.dumps(info))
        envejecer(ruta, 3)
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        del info["LastAccessedDate"]
        (ruta / "info.plist").write_bytes(plistlib.dumps(info))
        envejecer(ruta, 3)
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "ok")

    def test_soporte_solo_sigue_seguro_si_esta_viejo_y_hay_version_superior(self):
        base = self.casa / "Library/Developer/Xcode/iOS DeviceSupport"
        vieja, nueva = base / "iPad 17.1", base / "iPad 17.2"
        for ruta in (vieja, nueva, base / "iPhone 19.0", base / "iPad 17.1 (otra)"):
            ruta.mkdir(parents=True)
            envejecer(ruta, 90)
        h = next(h for h in self.hallazgos(dk.analizar_xcode) if h["ruta"] == str(vieja))
        self.assertEqual(h["clase"], "sola")
        os.utime(vieja)
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        envejecer(vieja, 90)
        nueva.rmdir()
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        self.assertTrue(vieja.exists())
        nueva.mkdir()
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "ok")

    def test_un_archivo_que_reemplaza_una_carpeta_de_xcode_no_se_borra(self):
        base = self.casa / "Library/Developer/Xcode"
        for tipo, relativa in (("derived", "DerivedData/X"), ("soporte", "iOS DeviceSupport/iPad 17")):
            with self.subTest(tipo=tipo):
                ruta = base / relativa
                ruta.parent.mkdir(parents=True)
                ruta.write_text("se queda")
                envejecer(ruta, 90)
                h = dk.hallazgo(tipo, "x", "Ejemplo", "", 0, "contigo", "", accion="borrar", ruta=ruta)
                self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
                self.assertEqual(ruta.read_text(), "se queda")

    def test_simulador_apagado_se_conserva_durante_una_compilacion(self):
        ruta = self.casa / "Library/Developer/CoreSimulator/Devices" / UDID
        ruta.mkdir(parents=True)
        (ruta / "device.plist").write_bytes(plistlib.dumps({"state": 1, "name": "iPad"}))
        envejecer(ruta, 120)
        h = self.uno(self.hallazgos(dk.analizar_simuladores), "sim")
        self.d.compilando = True
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "aviso")
        self.assertEqual(self.d.simuladores_borrados, [])
        self.d.compilando = False
        self.assertEqual(self.aplicar(h)["lineas"][0]["tipo"], "ok")
        self.assertEqual(self.d.simuladores_borrados, [UDID])


class PrivacidadDelRepositorio(unittest.TestCase):
    @unittest.skipUnless((Path(__file__).resolve().parent / ".git").exists(), "requiere la copia de desarrollo")
    def test_git_ignora_la_clave_la_compilacion_y_los_temporales(self):
        with tempfile.TemporaryDirectory() as carpeta:
            git_de_prueba(carpeta, "init", "-q")
            shutil.copyfile(Path(__file__).with_name(".gitignore"), Path(carpeta) / ".gitignore")
            nombres = [".clave-abcdef", ".build/Aligera", ".disco.json.abc.tmp", ".config.json.abc.tmp",
                       "config.json.abc.tmp", "estado.json.abc.tmp", ".disco-progreso.json.abc.tmp", "aprendizaje.jsonl", "aprendizaje.jsonl.tmp", "frentes.json"]
            ignorados = git_de_prueba(carpeta, "-c", "core.excludesFile=" + os.devnull, "check-ignore", *nombres)
            self.assertCountEqual(ignorados.splitlines(), nombres)


class AppDeLaBarra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        icono = Path(__file__).resolve().parent / "icono"
        fuentes = [icono / n for n in ("main.swift", "disco.swift", "medidores.swift", "pruebas.swift")]
        for fuente in fuentes:
            if not fuente.is_file():
                raise unittest.SkipTest("falta icono/%s para compilar la app" % fuente.name)
        try:
            subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            raise unittest.SkipTest("no se encuentra el compilador de Swift (swiftc)")

        temporal = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporal.cleanup)
        raiz = Path(temporal.name)
        cls.binario = raiz / "AligeraDePrueba"
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-D", "PRUEBAS", "-module-cache-path", str(raiz / "modulos"),
                        "-target", os.uname().machine + "-apple-macos14.0", "-o", str(cls.binario),
                        *map(str, fuentes)],
                       check=True)

    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.casa = Path(temporal.name)
        self.motor = self.casa / "motor"
        python = self.motor / "venv/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        # El modelo llama a este doble. No se abre la app ni se consulta el servicio de macOS.
        (self.motor / "vigilante.py").write_text(
            'import json, os, sys\n'
            'if sys.argv[1] == "panel":\n'
            '    print(json.dumps(dict(total_gb=16, credencial=False, consulta=False, cierre=True,\n'
            '                          avisos=True, ocupan=[], hechos=[])))\n'
            '    sys.exit(0)\n'
            'if sys.argv[1] == "interruptor" and os.environ["CASO"] == "guardado":\n'
            '    sys.exit(0)\n'
            'if sys.argv[1:] == ["cerrar", "emulador", "--id", "42 lunes a las 14", "--json"]:\n'
            '    print(json.dumps(dict(lineas=[dict(tipo="ok", texto="Se cerró el emulador de prueba.")], liberado_mb=0)))\n'
            '    sys.exit(0)\n'
            'if sys.argv[1] == "disco":\n'
            '    print(json.dumps({"error": "Mensaje del motor"}))\n'
            'else:\n'
            '    print("Mensaje del motor")\n'
            'sys.exit(1)\n')

    def ejecutar_modelo(self, caso, hogar_fijo=None):
        entorno = dict(os.environ, HOME=str(self.casa), CASO=caso)
        if hogar_fijo is None:
            entorno.pop("CFFIXED_USER_HOME", None)
        else:
            entorno["CFFIXED_USER_HOME"] = str(hogar_fijo)
        r = subprocess.run([str(self.binario), "--carpeta", str(self.motor), "--guion", "de-prueba", caso],
                           env=entorno, capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_medidores_leen_y_no_inventan(self):
        self.ejecutar_modelo("medidores", self.casa)

    def test_guion_usa_la_casa_indicada_o_hereda_la_del_proceso(self):
        fijo = self.casa / "otra"
        fijo.mkdir()
        for indicado, esperado in ((None, self.casa), (fijo, fijo), (self.casa / "ausente", self.casa)):
            with self.subTest(indicado=indicado):
                self.assertEqual(self.ejecutar_modelo("hogar", indicado), str(esperado))

    def test_interruptor_inmediato_bloqueo_y_respuesta_del_motor(self):
        self.ejecutar_modelo("frentes")
        self.assertEqual(json.loads((self.motor / "frentes.json").read_text()), {"b.usada": 12 * 86400 + 9, "c.ahora": 12 * 86400 + 5})
        self.assertEqual((self.motor / "frentes.json").stat().st_mode & 0o777, 0o600)
        for caso in ("interruptor", "guardado", "disco"):
            with self.subTest(caso=caso):
                self.ejecutar_modelo(caso, self.casa)

    def test_recargar_el_panel_quita_el_aviso_tras_reparar_los_ajustes(self):
        self.ejecutar_modelo("recarga", self.casa)

    def test_panel_con_y_sin_cerrar_y_resultado_del_emulador(self):
        self.ejecutar_modelo("emulador", self.casa)


class PreparacionDeLaApp(unittest.TestCase):
    def test_salta_si_falta_una_fuente_o_el_compilador(self):
        class Copia(AppDeLaBarra):
            pass

        self.addCleanup(Copia.doClassCleanups)
        with tempfile.TemporaryDirectory() as temporal, \
                patch.object(sys.modules[__name__], "__file__", str(Path(temporal) / "pruebas.py")), \
                patch.object(subprocess, "run") as ejecutar:
            icono = Path(temporal) / "icono"
            with self.assertRaisesRegex(unittest.SkipTest, "main.swift"):
                Copia.setUpClass()
            icono.mkdir()
            fuentes = [icono / n for n in ("main.swift", "disco.swift", "medidores.swift", "pruebas.swift")]
            for fuente in fuentes:
                fuente.touch()
            for fuente in fuentes:
                with self.subTest(falta=fuente.name):
                    fuente.unlink()
                    with self.assertRaisesRegex(unittest.SkipTest, fuente.name):
                        Copia.setUpClass()
                    fuente.touch()
            ejecutar.assert_not_called()

            buscar = ["/usr/bin/xcrun", "--find", "swiftc"]
            for fallo in (FileNotFoundError(), subprocess.CalledProcessError(1, buscar)):
                with self.subTest(fallo=fallo):
                    ejecutar.side_effect = fallo
                    with self.assertRaisesRegex(unittest.SkipTest, "swiftc"):
                        Copia.setUpClass()
                    self.assertEqual(ejecutar.call_args.args[0], buscar)
            # Encontrado el compilador, un fallo en las fuentes sí debe fallar la prueba.
            ejecutar.side_effect = [subprocess.CompletedProcess(buscar, 0),
                                    subprocess.CalledProcessError(1, "swiftc")]
            with self.assertRaises(subprocess.CalledProcessError):
                Copia.setUpClass()


if __name__ == "__main__":
    unittest.main(verbosity=1)
