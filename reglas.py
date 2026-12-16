"""Las reglas para apps y procesos de fondo, y el diario del que salen las siguientes.

Pedido del usuario el 2026-12-15: «tener reglas […] para no necesitar un token de claude api,
solo yo seguiré usando para seguir mejorando la app». Antes lo dudoso se le preguntaba a Claude.

De dónde salieron: del 7 al 15 de diciembre hubo 104 consultas, y ninguna terminó en una app
cerrada (la única que Claude pidió cerrar preguntó por cambios sin guardar). Lo que repitió:

- Unas pruebas o una compilación que trabajan no se tocan, por mucho que pesen.
- Los minutos sin uso no cuentan si la persona no estaba: con la Mac sola, todo «se abandona» a la vez.
- Lo pequeño y lo usado hace poco se deja.
- El emulador de Android lo lleva su propia regla.
- Un proceso que lleva horas sin usar la CPU solo merece un aviso.

Este módulo no toca la Mac: recibe datos y devuelve decisiones. Las PROTECCIONES de vigilante.py
(nunca_tocar, solo_avisar, el interruptor de cierre) se aplican después y mandan sobre ellas.
"""

import json
import os
import re
import time
from collections import Counter
from pathlib import Path

AJUSTES = {
    # Una app se cierra sola si falta memoria y pasaste este rato en la Mac sin abrirla. El tiempo
    # en que nadie toca el teclado ni el ratón no cuenta.
    "minutos_presente": 60,
    "minutos_presente_al_liberar": 30,      # con «Liberar ahora», que lo pide la persona
    "libre_pct_al_liberar": 35,             # con más memoria libre que esto, «Liberar ahora» no cierra apps
    "min_mb": 500,
    "max_por_revision": 1,                  # la más grande; si no alcanza, la siguiente en la próxima revisión
    # Trabajando: suma de CPU de la app y sus ayudantes, en % de un núcleo.
    "max_cpu": 5.0,
    "minutos_quieta": 30,
    # Las que solo se avisan (navegadores, correo, chats, música, juegos, desarrollo…) y los procesos de fondo.
    "aviso_min_mb": 1024,
    "proceso_min_mb": 500,
    "proceso_minutos_quieto": 120,
    "horas_entre_avisos": 4,
    "horas_entre_avisos_de_procesos": 24,
    "minutos_ausente_sin_avisar": 10,       # sin nadie delante, un aviso solo se acumula
    # Lo que aprende sola: si la vuelves a abrir enseguida, o si no quiso cerrarse, la deja en paz un tiempo.
    "minutos_reabierta": 30,
    "dias_sin_cerrar": 7,
    "horas_si_no_se_cerro": 24,
}

PRESENTE_MIN = 5          # alguien usó el teclado o el ratón en estos minutos
PAUSA_MAXIMA = 300        # s; más que esto entre dos revisiones: la Mac durmió o el vigilante estuvo parado
CPU_DE_PROCESO = 1.0      # % de un núcleo: un proceso de fondo por debajo está quieto
USO_RECIENTE_MIN = 30     # por debajo de esto no hay duda: ni se consulta
TOPE_DEL_DIARIO = 2_000_000

# Cerrarlas corta algo que no se ve, aunque lleven rato sin abrirse.
CATEGORIAS_SOLO_AVISAR = {"public.app-category." + c for c in (
    "developer-tools", "social-networking", "music", "video", "entertainment", "games", "finance")}
BUNDLES_SOLO_AVISAR = re.compile(
    # navegadores: pestañas y formularios a medias
    r"com\.google\.Chrome|com\.apple\.Safari|org\.mozilla\.|com\.microsoft\.edgemac|com\.brave\.|company\.thebrowser\."
    r"|com\.operasoftware\.|com\.vivaldi\.|org\.chromium\.|com\.kagi\."
    # correo, chats y llamadas: dejarían de llegar los mensajes
    r"|com\.apple\.mail|com\.microsoft\.Outlook|com\.microsoft\.teams|com\.tinyspeck\.|com\.readdle\.|us\.zoom\."
    r"|net\.whatsapp\.|org\.telegram\.|ru\.keepcoder\.Telegram|com\.hnc\.Discord|org\.whispersystems\."
    # máquinas virtuales, terminales, acceso remoto y VPN
    r"|com\.vmware\.|com\.parallels\.|com\.utmapp\.|org\.virtualbox\.|com\.docker\.|dev\.orbstack|dev\.kdrag0n\."
    r"|com\.googlecode\.iterm2|dev\.warp\.|com\.mitchellh\.ghostty|net\.kovidgoyal\.kitty|org\.alacritty"
    r"|com\.philandro\.anydesk|com\.teamviewer\.|io\.tailscale\.|com\.microsoft\.rdc\."
    # copias y grabación
    r"|com\.apple\.backup\.|com\.obsproject\.", re.IGNORECASE)
PANTALLA_BLOQUEADA = {"com.apple.loginwindow", "com.apple.ScreenSaver.Engine"}
ASERCIONES = re.compile(r"\bpid (\d+)\(.*?\): \[[^\]]*\] \S+ "
                        r"(?:PreventUserIdle(?:System|Display)Sleep|NoIdleSleepAssertion|NoDisplaySleepAssertion"
                        r"|PreventSystemSleep|PreventDiskIdle) named:")
ASERCION_AJENA = re.compile(r"Created for PID: (\d+)")


# ------------------------------------------------------------------- señales

def interpretar_aserciones(texto):
    """`pmset -g assertions` -> pids que mantienen despierta la Mac, o None si no se pudo leer.

    Quien reproduce, llama, graba o descarga suele pedirlo. coreaudiod lo pide en nombre de otra app.
    """
    if "Assertion status" not in texto:
        return None
    return {int(pid) for pid in ASERCIONES.findall(texto) + ASERCION_AJENA.findall(texto)}


def categoria_protegida(categoria):
    return bool(categoria) and (categoria in CATEGORIAS_SOLO_AVISAR or categoria.endswith("-games"))


def arboles_de_apps(apps, procesos, ruta_de_app):
    """{bundle: pids} de cada app: los de su paquete y todo lo que hayan abierto."""
    hijos, por_ruta = {}, {}
    for p in procesos.values():
        hijos.setdefault(p["ppid"], []).append(p["pid"])
        ruta = ruta_de_app(p["comando"])
        if ruta:
            por_ruta.setdefault(ruta, []).append(p["pid"])
    arboles = {}
    for app in apps:
        if not app["bundle"]:
            continue
        pids = arboles.setdefault(app["bundle"], set())
        pendientes = list(por_ruta.get(app["ruta"], ())) + [app["pid"]]
        while pendientes:
            pid = pendientes.pop()
            if pid not in pids and pid in procesos:
                pids.add(pid)
                pendientes.extend(hijos.get(pid, ()))
    return arboles


def registrar_uso(estado, apps, procesos, inactividad, ahora, cfg, ruta_de_app):
    """Una vez por minuto: cuánto rato estuvo la persona, qué app tuvo delante y qué está trabajando.

    Devuelve lo que se aprendió en este minuto: apps que volvió a abrir y avisos que atendió.
    """
    uso = estado.setdefault("uso", {})
    pasado = ahora - uso.get("cuando", ahora)
    if "desde" not in uso or not 0 <= pasado <= PAUSA_MAXIMA:
        # No se vio qué pasó en medio: la quietud se cuenta otra vez desde ahora.
        uso["desde"], pasado = ahora, 0
    uso["cuando"] = ahora
    bloqueada = any(a["al_frente"] and a["bundle"] in PANTALLA_BLOQUEADA for a in apps)
    if inactividad is not None and inactividad < PRESENTE_MIN and not bloqueada:
        uso["presente"] = uso.get("presente", 0.0) + pasado / 60
    presente = uso.setdefault("presente", 0.0)
    frente, activo = uso.setdefault("frente", {}), uso.setdefault("activo", {})
    eventos = []
    if apps:   # si macOS no contestó, no es que se cerraran todas
        abiertas = {a["bundle"] for a in apps if a["bundle"]}
        for app in apps:
            if app["bundle"] and (app["al_frente"] or app["bundle"] not in frente):
                frente[app["bundle"]] = presente
        eventos = aprender_de(estado, apps, abiertas, frente, ahora, cfg)
        for bundle in set(frente) - abiertas:
            del frente[bundle]
    if procesos:
        for p in procesos.values():
            if p["cpu"] >= CPU_DE_PROCESO:
                activo[str(p["pid"])] = ahora
        vivos = {str(pid) for pid in procesos}
        for bundle, pids in arboles_de_apps(apps, procesos, ruta_de_app).items():
            vivos.add(bundle)
            if sum(procesos[pid]["cpu"] for pid in pids) > cfg["apps"]["max_cpu"]:
                activo[bundle] = ahora
        for clave in set(activo) - vivos:
            del activo[clave]
    return eventos


def aprender_de(estado, apps, abiertas, frente, ahora, cfg):
    eventos, ajustes = [], cfg["apps"]
    cerradas = estado.setdefault("cerradas", {})
    nombres = {a["bundle"]: a["nombre"] for a in apps}
    for bundle, ficha in list(cerradas.items()):
        minutos = (ahora - ficha["cuando"]) / 60
        if minutos > ajustes["minutos_reabierta"]:
            del cerradas[bundle]
        elif bundle in abiertas:
            del cerradas[bundle]
            veces = estado.get("aprendido", {}).get(bundle, {}).get("veces", 0) + 1
            dias = ajustes["dias_sin_cerrar"] * veces
            no_cerrar(estado, bundle, nombres[bundle], ahora + dias * 86400, "reabierta", veces)
            eventos.append({"tipo": "reabierta", "nombre": nombres[bundle], "minutos": round(minutos, 1), "dias": dias})
    for bundle in set(frente) - abiertas:
        if bundle not in cerradas and ahora - estado.get("ultimo_aviso", {}).get(bundle, 0) <= ajustes["minutos_reabierta"] * 60:
            eventos.append({"tipo": "aviso_atendido", "nombre": estado.get("nombres_avisados", {}).get(bundle, bundle)})
    return eventos


def no_cerrar(estado, bundle, nombre, hasta, motivo, veces=None):
    ficha = estado.setdefault("aprendido", {}).setdefault(bundle, {"veces": 0})
    ficha.update(nombre=nombre, motivo=motivo, hasta=max(hasta, ficha.get("hasta", 0)))
    if veces is not None:
        ficha["veces"] = veces


def minutos_presente(estado, bundle, edad):
    """Minutos que la persona estuvo en la Mac sin abrir esa app, o None si no se sabe."""
    uso = estado.get("uso", {})
    if edad is None or bundle not in uso.get("frente", {}):
        return None
    return int(min(edad, max(0, uso["presente"] - uso["frente"][bundle])))


def minutos_quieta(estado, clave, edad, ahora):
    """Minutos seguidos, vistos por el vigilante, sin trabajar (casi nada de CPU)."""
    uso = estado.get("uso", {})
    if edad is None or "desde" not in uso:
        return None
    ultima = max(uso["desde"], uso.get("activo", {}).get(str(clave), 0))
    return int(min(edad, max(0, ahora - ultima) / 60))


# -------------------------------------------------------------------- juicio

def duracion(minutos):
    return "%d min" % minutos if minutos < 90 else "%d h" % round(minutos / 60)


def juzgar(candidatos, cfg, estado, ahora, libre_pct=None, presion=True, al_liberar=False):
    """Una decisión por candidato, con la regla que la tomó.

    `clara`: no hay nada que discutir. Solo lo que no es claro se compara con Claude.
    """
    ajustes = cfg["apps"]
    cupo = len(candidatos) if al_liberar else ajustes["max_por_revision"]
    sobra = al_liberar and not presion and (libre_pct is None or libre_pct >= ajustes["libre_pct_al_liberar"])
    decisiones = []
    for c in candidatos:
        regla, accion, motivo, clara = (juzgar_app(c, cfg, estado, ahora, al_liberar, sobra)
                                        if c["tipo"] == "app" else juzgar_proceso(c, cfg))
        if accion == "cerrar":
            if cupo <= 0:
                regla, accion, motivo = "de_una_en_una", "dejar", "Primero cierro la más grande; si no alcanza, sigo con esta."
            cupo -= 1
        decisiones.append({"id": c["id"], "accion": accion, "motivo": motivo, "regla": regla, "clara": clara})
    return decisiones


def juzgar_app(c, cfg, estado, ahora, al_liberar, sobra):
    ajustes = cfg["apps"]
    presente, quieta = c.get("minutos_presente"), c.get("minutos_quieta")
    minimo = ajustes["minutos_presente_al_liberar" if al_liberar else "minutos_presente"]
    if presente is None or quieta is None:
        return "sin_datos", "dejar", "Todavía no sé cuánto la usas.", True
    if presente < minimo:
        return "uso_reciente", "dejar", "La usaste hace poco.", presente < USO_RECIENTE_MIN
    rato = duracion(presente)
    if c["memoria_mb"] < ajustes["min_mb"]:
        return "pequena", "dejar", "Ocupa poco: cerrarla no se notaría.", True
    if c.get("despierta") is not False:
        return "despierta", "dejar", "Puede estar reproduciendo, en una llamada o descargando algo.", False
    if c["cpu_pct"] > ajustes["max_cpu"] or quieta < ajustes["minutos_quieta"]:
        return "trabajando", "dejar", "Está trabajando, aunque no la tengas delante.", False
    protegida = (c["bundle"] in cfg["solo_avisar"] or categoria_protegida(c.get("categoria"))
                 or BUNDLES_SOLO_AVISAR.match(c["bundle"] or ""))
    if protegida or c.get("con_otros_dentro"):
        if c["memoria_mb"] < ajustes["aviso_min_mb"]:
            return "protegida_pequena", "dejar", "No la cierro sola: podría cortar algo que no se ve.", False
        return "protegida", "avisar", "Estuviste %s en la Mac sin usarla. Ciérrala si ya no la necesitas." % rato, False
    aprendida = estado.get("aprendido", {}).get(c["bundle"], {})
    if aprendida.get("hasta", 0) > ahora:
        motivo = ("La última vez la volviste a abrir enseguida." if aprendida.get("motivo") == "reabierta"
                  else "La última vez no quiso cerrarse: puede tener cambios sin guardar.")
        return "aprendida", "dejar", motivo, False
    if sobra:
        return "sobra_memoria", "dejar", "Hay memoria de sobra: no hace falta cerrarla.", True
    return "sin_uso", "cerrar", "Estuviste %s en la Mac sin usarla." % rato, False


def juzgar_proceso(c, cfg):
    ajustes = cfg["apps"]
    if c["nombre"] == "Emulador de Android":
        if cfg["reglas"].get("emulador"):
            return "emulador", "dejar", "Aligera lo cierra sola cuando nadie lo usa.", True
        if (c["minutos_sin_usar"] or 0) < cfg["emulador_min_minutos"]:
            return "emulador", "dejar", "Está en uso.", True
        return "emulador_manual", "avisar", "Lleva %s sin uso." % duracion(c["minutos_sin_usar"]), True
    quieto = c.get("minutos_quieta")
    if quieto is None or quieto < ajustes["proceso_minutos_quieto"] or c["cpu_pct"] > CPU_DE_PROCESO:
        return "proceso_trabajando", "dejar", "Está trabajando.", True
    if c["memoria_mb"] < ajustes["proceso_min_mb"]:
        return "pequena", "dejar", "Ocupa poco: cerrarlo no se notaría.", True
    return ("proceso_quieto", "avisar",
            "Lleva %s sin hacer nada. Si ya no lo usas, ciérralo en el Monitor de Actividad." % duracion(quieto), False)


def comparar(decisiones, de_claude, candidatos):
    """En qué no coinciden las reglas y Claude. Lo que Claude no nombra cuenta como «dejar»."""
    suyas = {d["id"]: d for d in de_claude if isinstance(d, dict) and d.get("accion") in ("cerrar", "avisar", "dejar")}
    nombres = {c["id"]: c["nombre"] for c in candidatos}
    diferencias = []
    for d in decisiones:
        suya = suyas.get(d["id"], {"accion": "dejar", "motivo": ""})
        if suya["accion"] != d["accion"]:
            diferencias.append({"nombre": nombres[d["id"]], "regla": d["regla"], "reglas": d["accion"],
                                "claude": suya["accion"], "motivo": str(suya.get("motivo", ""))[:200]})
    return diferencias


# -------------------------------------------------------------------- diario

VISIBLES = ("id", "tipo", "nombre", "memoria_mb", "cpu_pct", "minutos_sin_usar", "minutos_presente", "minutos_quieta",
            "minutos_abierta", "categoria", "despierta", "con_otros_dentro")


def anotar_en_diario(ruta, registro):
    """Una línea JSON más. Se queda en esta Mac: lleva los nombres de las apps de la persona."""
    ruta = Path(ruta)
    linea = json.dumps(registro, ensure_ascii=False, separators=(",", ":")) + "\n"
    try:
        if ruta.exists() and ruta.stat().st_size > TOPE_DEL_DIARIO:
            lineas = ruta.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            temporal = ruta.with_name(ruta.name + ".tmp")
            with open(os.open(temporal, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                f.writelines(lineas[len(lineas) // 2:])
            os.replace(temporal, ruta)
        with open(os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
            f.write(linea)
    except OSError:
        pass


def leer_diario(ruta):
    registros = []
    try:
        lineas = Path(ruta).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return registros
    for linea in lineas:
        try:
            dato = json.loads(linea)
        except ValueError:
            continue
        if isinstance(dato, dict) and "cuando" in dato:
            registros.append(dato)
    return registros


def resumir_diario(registros, estado, ahora):
    """Lo que hace falta para mejorar las reglas: qué decidieron, qué pasó después y en qué discrepa Claude."""
    revisiones = [r for r in registros if r.get("tipo") == "revision"]
    consultas = [r["claude"] for r in revisiones if r.get("claude")]
    reglas = Counter((d["regla"], d["accion"]) for r in revisiones for d in r.get("reglas", ()))
    diferencias = {}
    for consulta in consultas:
        for d in consulta.get("diferencias", ()):
            clave = (d["nombre"], d["regla"], d["reglas"], d["claude"])
            ficha = diferencias.setdefault(clave, dict(zip(("nombre", "regla", "reglas", "claude"), clave), veces=0))
            ficha.update(veces=ficha["veces"] + 1, motivo=d.get("motivo", ""))
    return {
        "desde": min((r["cuando"] for r in registros), default=None),
        "hasta": max((r["cuando"] for r in registros), default=None),
        "revisiones": len(revisiones),
        "reglas": [{"regla": regla, "accion": accion, "veces": n} for (regla, accion), n in reglas.most_common()],
        "cerradas": sum(1 for r in registros if r.get("tipo") == "cierre" and r.get("cerrada")),
        "no_se_cerraron": sum(1 for r in registros if r.get("tipo") == "cierre" and not r.get("cerrada")),
        "reabiertas": sum(1 for r in registros if r.get("tipo") == "reabierta"),
        "avisos": sum(1 for r in registros if r.get("tipo") == "aviso"),
        "avisos_atendidos": sum(1 for r in registros if r.get("tipo") == "aviso_atendido"),
        "consultas": len(consultas),
        "coincidencias": sum(1 for c in consultas if not c.get("diferencias")),
        "diferencias": sorted(diferencias.values(), key=lambda d: -d["veces"]),
        "sugeridas": [c["regla_sugerida"] for c in consultas if c.get("regla_sugerida")][-10:],
        "aprendido": [{"nombre": f.get("nombre", bundle), "motivo": f.get("motivo"), "hasta": f["hasta"]}
                      for bundle, f in estado.get("aprendido", {}).items() if f.get("hasta", 0) > ahora],
    }


def texto_del_resumen(r):
    if not r["desde"]:
        return "El diario está vacío: se llena cuando falta memoria."
    dia = lambda t: time.strftime("%d-%m %H:%M", time.localtime(t))
    lineas = ["Diario del %s al %s: %d situaciones distintas con poca memoria." % (dia(r["desde"]), dia(r["hasta"]), r["revisiones"]),
              "Apps cerradas: %d · no se cerraron: %d · vueltas a abrir enseguida: %d"
              % (r["cerradas"], r["no_se_cerraron"], r["reabiertas"]),
              "Avisos: %d · cerradas por ti tras el aviso: %d" % (r["avisos"], r["avisos_atendidos"])]
    if r["reglas"]:
        lineas.append("Qué decidió cada regla:")
        lineas += ["  - %s → %s: %d" % (x["regla"], x["accion"], x["veces"]) for x in r["reglas"]]
    if r["aprendido"]:
        lineas.append("Apps que no cierra sola por ahora:")
        lineas += ["  - %s, hasta el %s (%s)" % (x["nombre"], dia(x["hasta"]),
                   "la volviste a abrir" if x["motivo"] == "reabierta" else "no quiso cerrarse") for x in r["aprendido"]]
    if r["consultas"]:
        lineas.append("Consultas a Claude: %d · coincidió en todo en %d" % (r["consultas"], r["coincidencias"]))
        lineas += ["  - %s: la regla «%s» dijo %s y Claude %s (%d): %s"
                   % (d["nombre"], d["regla"], d["reglas"], d["claude"], d["veces"], d["motivo"]) for d in r["diferencias"][:15]]
    if r["sugeridas"]:
        lineas.append("Reglas que sugirió Claude:")
        lineas += ["  - " + s for s in r["sugeridas"]]
    return "\n".join(lineas)
