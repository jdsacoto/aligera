#!/usr/bin/env python3
"""Pruebas del vigilante de RAM. No tocan la Mac ni la API: usan dobles.
(Las de «DiscoDeVerdad» borran archivos de verdad, pero solo en una carpeta temporal.)

Correr con:  ~/.claude/vigilante-ram/venv/bin/python ~/.claude/vigilante-ram/pruebas.py
"""

import copy
import json
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import vigilante as v

AHORA = 1_800_000_000.0
JBR = "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin/java"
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


def proc(pid, comando, mem=0.0, cpu=0.0, minutos=120.0, ppid=1):
    return {"pid": pid, "ppid": ppid, "minutos": minutos, "comando": comando, "mem_mb": mem, "cpu": cpu}


def tabla(*procesos):
    return {p["pid"]: p for p in procesos}


def app(nombre, bundle, pid, ruta=None, tipo="Foreground", al_frente=False):
    return {"nombre": nombre, "bundle": bundle, "pid": pid, "tipo": tipo, "al_frente": al_frente,
            "ruta": ruta or "/Applications/%s.app" % nombre}


def cfg(**cambios):
    return v.mezclar(copy.deepcopy(v.CONFIG_BASE), cambios)


MEM_BIEN = {"nivel_presion": 1, "libre_pct": 60, "swap_mb": 0.0}
MEM_MAL = {"nivel_presion": 2, "libre_pct": 12, "swap_mb": 3000.0}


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

    def actividad_de_desarrollo(self):
        return self.actividad

    def ahora(self):
        return AHORA

    def dormir(self, s):
        self.llamadas.append(("dormir", s))

    def memoria(self):
        return self.memorias.pop(0) if len(self.memorias) > 1 else self.memorias[0]

    def procesos(self):
        self.llamadas.append(("procesos",))
        return self._procesos

    def procesos_ligeros(self):
        return self._procesos

    def apps(self):
        return self._apps

    def simuladores(self):
        return self._sims

    def inactividad_min(self):
        return 3

    def terminar_pid(self, pid):
        self.llamadas.append(("terminar_pid", pid))
        return True

    def cerrar_app(self, pid):
        self.llamadas.append(("cerrar_app", pid))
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

    def test_top_usa_la_ultima_muestra(self):
        salida = ("Processes: 600\n\nPID    MEM   %CPU\n10     100M  99.0\n20     5M    0.0\n"
                  "Processes: 601\n\nPID    MEM   %CPU\n10     1.5G+ 3.5\n20     6000K 0.0 \n")
        datos = v.interpretar_top(salida)
        self.assertEqual(datos[10], (1536.0, 3.5))
        self.assertAlmostEqual(datos[20][0], 6000 / 1024)

    def test_pgrep_busca_el_jar_y_distingue_al_cliente_de_los_daemons(self):
        sis = v.Sistema()
        llamadas = []

        def correr(args):
            llamadas.append(args)
            return "42 " + comando

        sis.correr = correr
        for comando, hay_cliente in (
                (CLIENTE_GRADLE_9, True), (JBR + " -jar /p/gradle-wrapper.jar build", True),
                (DAEMON_GRADLE_9, False), (DAEMON_GRADLE_9 + " -Dorg.gradle.appname=gradlew", False),
                (DAEMON_GRADLE_9.replace(" -cp ", " -cp gradle-wrapper.jar:"), False),
                (KOTLIN + " gradle-wrapper.jar", False)):
            with self.subTest(comando=comando):
                self.assertEqual(sis.actividad_de_desarrollo()["gradle"], hay_cliente)
                args = llamadas.pop()
                self.assertEqual(args[:2], ["/usr/bin/pgrep", "-fl"])
                self.assertIn(r"gradle-wrapper\.jar", args[2])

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
        self.assertEqual(v.nombre_corto("/opt/homebrew/bin/node --max-old-space-size=4096 /Users/x/secreto/a.js"), "node")
        self.assertEqual(v.nombre_corto("node /Users/x/Documents/Finanzas/server.js --port 3000"), "node server.js")
        self.assertEqual(v.nombre_corto("/Users/x/Library/Application Support/Cosa/bin/motor"), "motor")
        self.assertEqual(v.nombre_corto("/Users/x/Library/Android/sdk/emulator/qemu/darwin-aarch64/qemu-system-aarch64-headless"
                                        " -avd ProyectoPrivado_temp -no-window"), "Emulador de Android")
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

    def test_cliente_de_gradle_9_protege_el_daemon(self):
        procesos = tabla(proc(1, DAEMON_GRADLE_9, 1800, 0.1, 45), proc(9, CLIENTE_GRADLE_9))
        self.assertEqual(v.regla_gradle(procesos, cfg()), [])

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
                acciones = v.regla_gradle(tabla(proc(1, comando, 1800, 0.1, 45)), cfg())
                self.assertEqual([(a["tipo"], a["pid"], a["nombre"]) for a in acciones], [("terminar_pid", 1, nombre)])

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
        texto = ("  100     1    01:30:00   0,4  20480 launchd_sim /x/Devices/%s/data/var/run/launchd_bootstrap.plist\n" % UDID
                 + "  101   100       12:00  12.5 102400 /x/Finanzas.app/Finanzas -arg\n")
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
            proc(60, "node /Users/x/Documents/Proyecto Secreto/server.js --token abc123", 450, 1.0, 600),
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
        self.assertEqual(sorted(cuerpo["candidatos"][0]), ["cpu_pct", "id", "memoria_mb", "minutos_abierta",
                                                           "minutos_sin_usar", "nombre", "tipo"])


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
        self.assertEqual(self.tipos([decision("c1", "cerrar")], claude={"puede_cerrar_apps": False}), [("Notion", "avisar")])

    def test_respaldo_sin_claude_avisa_de_una_sola(self):
        r = v.respaldo_sin_claude(self.cands(), cfg())
        self.assertEqual([(a["nombre"], a["tipo"]) for a in r], [("Notion", "avisar")])
        self.assertEqual(v.respaldo_sin_claude(self.cands()[1:2], cfg()), [])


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
        estado = {"ultimo_frente": {"notion.id": AHORA - 95 * 60}}
        return SistemaFalso(memorias, procesos, apps), estado

    def cerrar_notion(self):
        return ClienteFalso({"decisiones": [decision("c1", "cerrar", "Lleva 95 min sin usarse")], "resumen": "Cerrar Notion"})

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
        sis = SistemaFalso([MEM_MAL], procesos)
        informe = v.ciclo(sis, cfg(claude={"activo": False}), {}, crear=self.nunca)
        self.assertTrue(informe["revisado"])
        self.assertFalse(any(a["tipo"] == "terminar_pid" for a in informe["acciones"]))
        self.assertEqual(sis.hizo("terminar_pid"), [])

    def test_si_las_reglas_alcanzan_no_consulta(self):
        sis, estado = self.escena([MEM_MAL, MEM_BIEN])
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertEqual(sis.hizo("terminar_pid"), [("terminar_pid", 1)])
        self.assertEqual(sis.hizo("cerrar_app"), [])
        self.assertEqual(informe["memoria_despues_de_reglas"], MEM_BIEN)

    def test_si_no_alcanzan_consulta_y_cierra_lo_que_claude_dice(self):
        sis, estado = self.escena([MEM_MAL, MEM_MAL])
        cliente = self.cerrar_notion()
        informe = v.ciclo(sis, cfg(), estado, crear=lambda: cliente)
        self.assertEqual(sis.hizo("terminar_pid"), [("terminar_pid", 1)])
        self.assertEqual(sis.hizo("cerrar_app"), [("cerrar_app", 10)])
        self.assertEqual(len(cliente.pedidos), 1)
        self.assertEqual(estado["ultima_consulta"], AHORA)
        self.assertEqual(estado["espera_consulta_min"], 30)
        v.informar(sis, cfg(), informe, estado)
        self.assertEqual(len(sis.avisos), 1)
        self.assertIn("2700 MB", sis.avisos[0][0])
        self.assertTrue(any("Consulta a Claude (claude-opus-5-5, 900 tokens" in n for n in sis.notas))

    def test_respeta_la_espera_entre_consultas(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        estado["ultima_consulta"] = AHORA - 10 * 60
        informe = v.ciclo(sis, cfg(), estado, crear=self.nunca)
        self.assertIn("próxima consulta a Claude en 21 min", informe["notas"])
        estado["ultima_consulta"] = AHORA - 31 * 60
        cliente = self.cerrar_notion()
        estado["ultima_revision"] = 0
        v.ciclo(sis, cfg(), estado, crear=lambda: cliente)
        self.assertEqual(len(cliente.pedidos), 1)

    def test_si_claude_no_propone_nada_espera_mas(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        v.ciclo(sis, cfg(), estado, crear=lambda: ClienteFalso({"decisiones": [decision("c1", "dejar")], "resumen": "Todo en uso"}))
        self.assertEqual(estado["espera_consulta_min"], 120)
        self.assertEqual(sis.hizo("cerrar_app"), [])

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

    def test_simular_no_cierra_ni_cambia_las_esperas(self):
        sis, estado = self.escena([MEM_MAL])
        cliente = self.cerrar_notion()
        informe = v.ciclo(sis, cfg(), estado, simular=True, forzar=True, crear=lambda: cliente)
        self.assertEqual(sis.llamadas, [("procesos",)])
        self.assertEqual([a["tipo"] for a in informe["acciones"]], ["terminar_pid", "cerrar_app"])
        for clave in ("ultima_consulta", "ultima_revision", "espera_consulta_min"):
            self.assertNotIn(clave, estado)

    def test_simular_sin_permiso_no_consulta(self):
        sis, estado = self.escena([MEM_MAL])
        informe = v.ciclo(sis, cfg(), estado, simular=True, forzar=True, permitir_consulta=False, crear=self.nunca)
        self.assertEqual([c["nombre"] for c in informe["candidatos"]], ["Notion"])

    def test_sin_credenciales_solo_avisa(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)

        def sin_sesion():
            raise v.ConsultaFallida("falta iniciar sesión en la API de Claude (ant auth login)")
        informe = v.ciclo(sis, cfg(), estado, crear=sin_sesion)
        self.assertEqual(sis.hizo("cerrar_app"), [])
        self.assertEqual([a["nombre"] for a in informe["avisos"]], ["Notion"])
        v.informar(sis, cfg(), informe, estado)
        self.assertIn("Notion ocupa 900 MB", sis.avisos[0][0])
        self.assertTrue(any("fallida: falta iniciar sesión" in n for n in sis.notas))

    def test_no_repite_el_mismo_aviso_enseguida(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        crear = lambda: ClienteFalso({"decisiones": [decision("c1", "avisar", "Quizá sobra")], "resumen": "Avisar"})
        self.assertEqual(len(v.ciclo(sis, cfg(), estado, crear=crear)["avisos"]), 1)
        estado["ultima_consulta"] = estado["ultima_revision"] = 0
        self.assertEqual(len(v.ciclo(sis, cfg(), estado, crear=crear)["avisos"]), 0)

    def test_app_que_no_se_cierra_se_avisa_sin_decir_que_libero(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        sis.cierre_funciona = False
        cliente = self.cerrar_notion()
        informe = v.ciclo(sis, cfg(), estado, crear=lambda: cliente)
        v.informar(sis, cfg(), informe, estado)
        self.assertEqual([t for t, _ in sis.avisos], ["Aligera: Notion sigue abierto"])

    def test_claude_apagado_en_los_ajustes(self):
        sis, estado = self.escena([MEM_MAL], con_gradle=False)
        v.ciclo(sis, cfg(claude={"activo": False}), estado, crear=self.nunca)
        self.assertEqual(sis.hizo("cerrar_app"), [])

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
            proc(60, "/Users/x/Library/Android/sdk/emulator/qemu/darwin-aarch64/qemu-system-aarch64-headless -avd Privado", 8387),
            proc(80, LAUNCHD_SIM, 20), proc(81, "/algo/RuntimeRoot/usr/libexec/backboardd", 800, ppid=80),
            proc(1, GRADLE, 1800), proc(2, KOTLIN, 900),
            proc(70, "/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer -daemon", 900),
            proc(90, "/usr/local/bin/pequeno", 40),
        )
        apps = [app("Notion", "notion.id", 10), app("Safari", "com.apple.Safari", 20, al_frente=True),
                app("Claude", "com.anthropic.claudefordesktop", 30)]
        estado = {"ultimo_frente": {"notion.id": AHORA - 95 * 60}}
        filas = v.lo_que_ocupa(procesos, apps, estado, cfg(), AHORA, cuantos=10)
        self.assertEqual(filas[0]["pct"], 47)   # 8387 de los 17 687 MB que piden todos
        self.assertEqual([(f["nombre"], f["mb"], f["nota"]) for f in filas], [
            ("Emulador de Android", 8387, "encendido"),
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
        r = v.resumen_amigable(dict(base, acciones=[], consulta={"error": "falta iniciar sesión"}))
        self.assertEqual([l["tipo"] for l in r["lineas"]], ["info", "error"])
        r = v.resumen_amigable(dict(base, acciones=[], consulta={"resumen": "Todo está en uso", "uso": {}}))
        self.assertEqual(r["lineas"][-1], {"tipo": "claude", "texto": "Claude: Todo está en uso"})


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
        informe = v.ciclo(sis, cfg(), estado, forzar=True, permitir_consulta=False)
        self.assertEqual((sis.mediciones_de_disco, sis.hizo("limpiar_simulador")), (0, []))
        self.assertEqual([a["tipo"] for a in informe["acciones"]], [])
        # pero si ya tocaba, la hace en esa misma revisión
        informe = v.ciclo(sis, cfg(), {}, forzar=True, permitir_consulta=False)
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


if __name__ == "__main__":
    unittest.main(verbosity=1)
