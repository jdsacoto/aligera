#!/usr/bin/env python3
"""Pruebas del vigilante de RAM. No tocan la Mac ni la API: usan dobles.

Correr con:  ~/.claude/vigilante-ram/venv/bin/python ~/.claude/vigilante-ram/pruebas.py
"""

import copy
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import vigilante as v

AHORA = 1_800_000_000.0
JBR = "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin/java"
GRADLE = JBR + " -Xmx2g -cp /Users/x/.gradle/lib/gradle-daemon-main-8.9.jar org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.9"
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
    def __init__(self, memorias, procesos=None, apps=None, sims=None):
        self.memorias = list(memorias)
        self._procesos, self._apps, self._sims = procesos or {}, apps or [], sims or []
        self.llamadas, self.notas, self.avisos = [], [], []
        self.cierre_funciona = True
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
