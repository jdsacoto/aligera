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

import hashlib
import json
import os
import re
import time
from collections import Counter
from pathlib import Path

AJUSTES = {
    "cerrar": True,                         # apagado, solo avisa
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
TOPE_DEL_DIARIO = 4_000_000
PARTE_A_LA_VISTA = 0.25   # una ventana cuenta como «a la vista» si se ve al menos esta parte
CIERRE_TARDIO_MIN = 10    # lo que puede tardar en irse una app a la que ya se le pidió cerrarse

# Cerrarlas corta algo que no se ve, aunque lleven rato sin abrirse.
CATEGORIAS_SOLO_AVISAR = {"public.app-category." + c for c in (
    "developer-tools", "social-networking", "music", "video", "entertainment", "games", "finance")}
CATEGORIAS_SOLO_AVISAR |= {"navegador", "correo"}   # las pone categoria_de_info: macOS no las tiene
BUNDLES_SOLO_AVISAR = re.compile(
    # navegadores: pestañas y formularios a medias
    r"com\.google\.Chrome|com\.apple\.Safari|org\.mozilla\.|com\.microsoft\.edgemac|com\.brave\.|company\.thebrowser\."
    r"|com\.operasoftware\.|com\.vivaldi\.|org\.chromium\.|com\.kagi\.|com\.duckduckgo\.|org\.torproject\."
    # correo, chats y llamadas: dejarían de llegar los mensajes
    r"|com\.apple\.mail|com\.microsoft\.Outlook|com\.microsoft\.teams|com\.tinyspeck\.|com\.readdle\.|us\.zoom\."
    r"|net\.whatsapp\.|org\.telegram\.|ru\.keepcoder\.Telegram|com\.hnc\.Discord|org\.whispersystems\."
    # máquinas virtuales, terminales, acceso remoto y VPN
    r"|com\.vmware\.|com\.parallels\.|com\.utmapp\.|org\.virtualbox\.|com\.docker\.|dev\.orbstack|dev\.kdrag0n\."
    r"|com\.googlecode\.iterm2|dev\.warp\.|com\.mitchellh\.ghostty|net\.kovidgoyal\.kitty|org\.alacritty"
    r"|com\.philandro\.anydesk|com\.teamviewer\.|io\.tailscale\.|com\.microsoft\.rdc\."
    r"|com\.apple\.ScreenSharing|com\.apple\.ScreenContinuity|com\.apple\.RemoteDesktop"
    # copias, descargas, audio y grabación
    r"|com\.apple\.backup\.|com\.obsproject\.|com\.apple\.podcasts|org\.qbittorrent\.|org\.m0k\.transmission"
    r"|ch\.sudo\.cyberduck|org\.filezilla-project\.", re.IGNORECASE)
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


def categoria_de_info(info):
    """La categoría que declara una app. Un navegador o un correo se reconocen por los enlaces que abren:
    ni Chrome ni Brave declaran categoría, y Safari dice «productivity»."""
    esquemas = set()
    for tipo in info.get("CFBundleURLTypes") or ():
        if isinstance(tipo, dict) and isinstance(tipo.get("CFBundleURLSchemes"), list):
            esquemas.update(str(e).lower() for e in tipo["CFBundleURLSchemes"])
    if esquemas & {"http", "https"}:
        return "navegador"
    return "correo" if "mailto" in esquemas else info.get("LSApplicationCategoryType")


def a_la_vista(ventanas):
    """Pids con alguna ventana que se ve en una pantalla, esté o no al frente.

    `ventanas`: (pid, x, y, ancho, alto, opaca), de delante hacia atrás.
    """
    vistos, encima = set(), []
    for pid, x, y, ancho, alto, opaca in ventanas:
        if pid not in vistos and ancho >= 100 and alto >= 100:
            libres = [(x, y, x + ancho, y + alto)]
            for a, b, c, d in encima:
                resto = []
                for izq, sup, der, inf in libres:
                    if a >= der or c <= izq or b >= inf or d <= sup:
                        resto.append((izq, sup, der, inf))
                        continue
                    arriba, abajo = max(sup, b), min(inf, d)
                    resto += [t for t in ((izq, sup, der, arriba), (izq, abajo, der, inf),
                                          (izq, arriba, max(izq, a), abajo), (min(der, c), arriba, der, abajo))
                              if t[2] > t[0] and t[3] > t[1]]
                libres = resto
            if sum((c - a) * (d - b) for a, b, c, d in libres) >= PARTE_A_LA_VISTA * ancho * alto:
                vistos.add(pid)
        if opaca:
            encima.append((x, y, x + ancho, y + alto))
    return vistos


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


def sumar_frentes(estado, frentes, ahora):
    """Lo que anotó la app de la barra: cuándo se usó cada app, al segundo.

    Mirar una vez por minuto no ve un uso corto. Desde que se usó, la persona no pudo estar en la Mac
    más minutos de los que pasaron.
    """
    uso, ultimo = estado.get("uso", {}), estado.setdefault("ultimo_frente", {})
    for bundle, cuando in frentes.items():
        if isinstance(cuando, bool) or not isinstance(cuando, (int, float)) or not 0 < cuando <= ahora + 60:
            continue
        ultimo[bundle] = max(ultimo.get(bundle, 0), cuando)
        if bundle in uso.get("frente", {}):
            uso["frente"][bundle] = max(uso["frente"][bundle], uso["presente"] - max(0, ahora - cuando) / 60)


def registrar_uso(estado, apps, procesos, inactividad, ahora, cfg, ruta_de_app, despierto=None, a_la_vista=None):
    """Una vez por minuto: cuánto rato estuvo la persona, qué app tuvo delante y qué está trabajando.

    `despierto`: segundos que la Mac lleva encendida sin contar los que durmió.
    `a_la_vista`: pids con una ventana que se ve. Leer en otra pantalla también es usar la app.
    Devuelve lo que se aprendió en este minuto: apps que volvió a abrir y avisos que atendió.
    """
    uso = estado.setdefault("uso", {})
    pasado = ahora - uso.get("cuando", ahora)
    if "desde" not in uso or not 0 <= pasado <= PAUSA_MAXIMA:
        # No se vio qué pasó en medio: la quietud se cuenta otra vez desde ahora.
        uso["desde"], pasado = ahora, 0
        antes = uso.get("despierto")
        if despierto is None or antes is None or not 0 <= despierto - antes <= PAUSA_MAXIMA:
            # No fue que la Mac durmiera: pudo usar cualquiera de las apps.
            uso["frente"] = dict.fromkeys(uso.get("frente", {}), uso.get("presente", 0.0))
    uso["cuando"], uso["despierto"] = ahora, despierto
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
            if pids & (a_la_vista or set()) and bundle in frente:
                frente[bundle] = presente
            if sum(procesos[pid]["cpu"] for pid in pids) > cfg["apps"]["max_cpu"]:
                activo[bundle] = ahora
        for clave in set(activo) - vivos:
            if apps or clave.isdigit():
                del activo[clave]
    return eventos


def aprender_de(estado, apps, abiertas, frente, ahora, cfg):
    eventos, ajustes = [], cfg["apps"]
    cerradas = estado.setdefault("cerradas", {})
    nombres, pids = {a["bundle"]: a["nombre"] for a in apps}, {}
    for a in apps:
        pids.setdefault(a["bundle"], set()).add(a["pid"])
    pendientes = estado.setdefault("pendientes", {})
    for bundle, ficha in list(pendientes.items()):
        if ficha["pid"] not in pids.get(bundle, ()):   # sí se cerró, solo que tardó
            del pendientes[bundle]
            if estado.get("aprendido", {}).get(bundle, {}).get("motivo") == "no_se_cerro":
                del estado["aprendido"][bundle]
                if ficha["antes"]:
                    estado["aprendido"][bundle] = ficha["antes"]
            cerradas[bundle] = {k: ficha.get(k) for k in ("cuando", "nombre", "quedan", "regla", "con")}
            eventos.append({"tipo": "cierre_tardio", "nombre": ficha["nombre"], "regla": ficha["regla"],
                            "con": ficha.get("con")})
        elif ahora - ficha["cuando"] > CIERRE_TARDIO_MIN * 60:
            del pendientes[bundle]
    for bundle, ficha in list(cerradas.items()):
        minutos = (ahora - ficha["cuando"]) / 60
        if minutos > ajustes["minutos_reabierta"]:
            del cerradas[bundle]
        elif pids.get(bundle, set()) - set(ficha.get("quedan") or ()):   # otra copia que ya estaba no cuenta
            del cerradas[bundle]
            veces = estado.get("aprendido", {}).get(bundle, {}).get("veces", 0) + 1
            dias = ajustes["dias_sin_cerrar"] * veces
            no_cerrar(estado, bundle, nombres[bundle], ahora + dias * 86400, "reabierta", veces)
            eventos.append({"tipo": "reabierta", "nombre": nombres[bundle], "minutos": round(minutos, 1), "dias": dias,
                            "regla": ficha.get("regla"), "con": ficha.get("con")})
    for bundle in set(frente) - abiertas:
        if bundle not in cerradas and ahora - estado.get("ultimo_aviso", {}).get(bundle, 0) <= ajustes["minutos_reabierta"] * 60:
            eventos.append({"tipo": "aviso_atendido", "nombre": estado.get("nombres_avisados", {}).get(bundle, bundle)})
    return eventos


def no_cerrar(estado, bundle, nombre, hasta, motivo, veces=None):
    ficha = estado.setdefault("aprendido", {}).setdefault(bundle, {"veces": 0})
    ficha.update(nombre=nombre, motivo=motivo, hasta=max(hasta, ficha.get("hasta", 0)))
    if veces is not None:
        ficha["veces"] = veces


def al_dia(uso, ahora):
    """¿Lo observado es de hace un momento? Con el vigilante parado no se sabe qué se usó."""
    return -5 <= ahora - uso.get("cuando", 0) <= PAUSA_MAXIMA


def minutos_presente(estado, bundle, edad, ahora):
    """Minutos que la persona estuvo en la Mac sin abrir esa app, o None si no se sabe."""
    uso = estado.get("uso", {})
    if edad is None or bundle not in uso.get("frente", {}) or not al_dia(uso, ahora):
        return None
    return int(min(edad, max(0, uso["presente"] - uso["frente"][bundle])))


def minutos_quieta(estado, clave, edad, ahora):
    """Minutos seguidos, vistos por el vigilante, sin trabajar (casi nada de CPU)."""
    uso = estado.get("uso", {})
    if edad is None or "desde" not in uso or not al_dia(uso, ahora):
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
        return "uso_reciente", "dejar", "La usaste o la tuviste a la vista hace poco.", presente < USO_RECIENTE_MIN
    rato = duracion(presente)
    if c["memoria_mb"] < ajustes["min_mb"]:
        return "pequena", "dejar", "Ocupa poco: cerrarla no se notaría.", True
    if c.get("a_la_vista") is not False:
        return "a_la_vista", "dejar", "Tiene una ventana a la vista.", False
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
    if not ajustes["cerrar"]:
        return "sin_uso", "avisar", "Estuviste %s en la Mac sin usarla. Ciérrala si ya no la necesitas." % rato, False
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


def comparar(decisiones, de_claude, candidatos, puede_cerrar=True):
    """En qué no coinciden las reglas y Claude. Lo que Claude no nombra cuenta como «dejar».

    No cuenta lo que no se discute (`clara`) ni lo que Claude no puede saber: que se cierra de una
    en una, o que la persona volvió a abrir esa app.
    """
    suyas = {d["id"]: d for d in de_claude if isinstance(d, dict) and isinstance(d.get("id"), str)
             and d.get("accion") in ("cerrar", "avisar", "dejar")}
    nombres = {c["id"]: c["nombre"] for c in candidatos}
    diferencias = []
    for d in decisiones:
        suya = suyas.get(d["id"], {"accion": "dejar"})
        if d["clara"] or suya["accion"] == d["accion"]:
            continue
        if d["regla"] in ("de_una_en_una", "aprendida") and suya["accion"] == "cerrar":
            continue
        if not puede_cerrar and {suya["accion"], d["accion"]} == {"cerrar", "avisar"}:
            continue
        diferencias.append({"nombre": nombres[d["id"]], "regla": d["regla"], "reglas": d["accion"],
                            "claude": suya["accion"], "motivo": str(suya.get("motivo", ""))[:200]})
    return diferencias


# -------------------------------------------------------------------- diario

VISIBLES = ("id", "tipo", "nombre", "memoria_mb", "cpu_pct", "minutos_sin_usar", "minutos_presente", "minutos_quieta",
            "minutos_abierta", "categoria", "despierta", "con_otros_dentro", "a_la_vista")


def huella(ajustes):
    """Con qué reglas y ajustes se decidió: así se ve si un cambio mejoró algo."""
    with open(__file__, "rb") as f:
        return hashlib.sha1(f.read() + json.dumps(ajustes, sort_keys=True).encode()).hexdigest()[:8]


def leer_linea(linea):
    try:
        dato = json.loads(linea)
    except (ValueError, RecursionError):
        return None
    cuando = dato.get("cuando") if isinstance(dato, dict) else None
    return dato if isinstance(cuando, (int, float)) and not isinstance(cuando, bool) else None


def recortar_diario(texto):
    """Deja la mitad del tope. Lo primero que se va son las revisiones viejas sin comparar:
    los cierres, las reaperturas y lo que dijo Claude son lo que enseña."""
    lineas = [linea for linea in texto.split("\n") if leer_linea(linea)]
    pesos = [len(linea.encode()) + 1 for linea in lineas]
    sobra = sum(pesos) - TOPE_DEL_DIARIO // 2
    fuera = set()
    for prescindible in (lambda d: d.get("tipo") == "revision" and not d.get("claude"), lambda d: True):
        for i, linea in enumerate(lineas):
            if sobra <= 0:
                break
            if i not in fuera and prescindible(leer_linea(linea)):
                fuera.add(i)
                sobra -= pesos[i]
    return "".join(linea + "\n" for i, linea in enumerate(lineas) if i not in fuera)


def anotar_en_diario(ruta, registro):
    """Una línea JSON más. Se queda en esta Mac: lleva los nombres de las apps de la persona."""
    ruta = Path(ruta)
    linea = json.dumps(registro, ensure_ascii=False, separators=(",", ":")) + "\n"
    try:
        if ruta.exists() and ruta.stat().st_size > TOPE_DEL_DIARIO:
            queda = recortar_diario(ruta.read_text(encoding="utf-8", errors="replace"))
            temporal = ruta.with_name(ruta.name + ".tmp")
            with open(os.open(temporal, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                f.write(queda)
            os.replace(temporal, ruta)
        with open(os.open(ruta, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600), "r+b") as f:
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":   # un apagón dejó la última línea a medias
                    linea = "\n" + linea
            f.write(linea.encode("utf-8", errors="replace"))
    except OSError:
        pass


def leer_diario(ruta):
    try:
        texto = Path(ruta).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [dato for dato in map(leer_linea, texto.split("\n")) if dato]


def fichas(dato, *claves):
    """Los elementos de una lista del diario que traen esas claves como texto. Lo demás se salta."""
    return [d for d in (dato if isinstance(dato, list) else ())
            if isinstance(d, dict) and all(isinstance(d.get(c), str) for c in claves)]


def resumir_diario(registros, estado, ahora, con=None):
    """Lo que hace falta para mejorar las reglas: qué decidieron, qué pasó después y en qué discrepa Claude.

    `con`: huella de las reglas de ahora; lo que decidieron otras anteriores solo se cuenta aparte.
    """
    total = len(registros)
    registros = [r for r in registros if con is None or r.get("con") == con]
    revisiones = [r for r in registros if r.get("tipo") == "revision"]
    consultas = [r["claude"] for r in revisiones if r.get("claude") and isinstance(r["claude"], dict)]
    reglas = Counter((d["regla"], d["accion"]) for r in revisiones for d in fichas(r.get("reglas"), "regla", "accion"))
    diferencias = {}
    for consulta in consultas:
        for d in fichas(consulta.get("diferencias"), "nombre", "regla", "reglas", "claude"):
            clave = (d["nombre"], d["regla"], d["reglas"], d["claude"])
            ficha = diferencias.setdefault(clave, dict(zip(("nombre", "regla", "reglas", "claude"), clave), veces=0))
            ficha.update(veces=ficha["veces"] + 1, motivo=d.get("motivo", ""))
    cuantos = Counter(r["tipo"] for r in registros if isinstance(r.get("tipo"), str))
    cerradas = sum(1 for r in registros if r.get("tipo") == "cierre" and r.get("cerrada"))
    return {
        "desde": min((r["cuando"] for r in registros), default=None),
        "hasta": max((r["cuando"] for r in registros), default=None),
        "revisiones": len(revisiones),
        "de_reglas_anteriores": total - len(registros),
        "reglas": [{"regla": regla, "accion": accion, "veces": n} for (regla, accion), n in reglas.most_common()],
        "cerradas": cerradas + cuantos["cierre_tardio"],
        "no_se_cerraron": max(0, cuantos["cierre"] - cerradas - cuantos["cierre_tardio"]),
        "reabiertas": cuantos["reabierta"],
        "avisos": cuantos["aviso"],
        "avisos_atendidos": cuantos["aviso_atendido"],
        "consultas": len(consultas),
        "coincidencias": sum(1 for c in consultas if not c.get("diferencias")),
        "diferencias": sorted(diferencias.values(), key=lambda d: -d["veces"]),
        "sugeridas": [str(c["regla_sugerida"]) for c in consultas if c.get("regla_sugerida")][-10:],
        "aprendido": [{"nombre": f.get("nombre", bundle), "motivo": f.get("motivo"), "hasta": f["hasta"]}
                      for bundle, f in estado.get("aprendido", {}).items() if f.get("hasta", 0) > ahora],
    }


def texto_del_resumen(r):
    anteriores = ("Hay otros %d registros de reglas o ajustes anteriores: se ven con «aprender --todo»."
                  % r["de_reglas_anteriores"])
    if not r["desde"]:
        return ("Con las reglas de ahora todavía no hay nada anotado.\n" + anteriores if r["de_reglas_anteriores"]
                else "El diario está vacío: se llena cuando falta memoria.")
    dia = lambda t: time.strftime("%d-%m %H:%M", time.localtime(t))
    lineas = ["Diario del %s al %s: %d situaciones distintas con poca memoria." % (dia(r["desde"]), dia(r["hasta"]), r["revisiones"]),
              "Apps cerradas: %d · no se cerraron: %d · vueltas a abrir enseguida: %d"
              % (r["cerradas"], r["no_se_cerraron"], r["reabiertas"]),
              "Avisos: %d · cerradas por ti tras el aviso: %d" % (r["avisos"], r["avisos_atendidos"])]
    if r["de_reglas_anteriores"]:
        lineas.append(anteriores)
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
