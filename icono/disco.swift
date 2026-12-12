// Aligera · ventana «Disco».
//
// Hecha el 2026-12-11 a pedido del usuario («Crea todo con interfaz gráfica en Aligera app»):
// todo lo del disco se ve y se decide aquí, sin órdenes ni chat. El panel del icono
// sigue siendo un globo; esta es una ventana aparte, que se abre desde su tarjeta «Disco».
//
// Como el panel, la ventana solo muestra y pide. Quien analiza y borra es disco.py
// (`vigilante.py disco …`), que vuelve a comprobar cada cosa antes de tocarla.

import AppKit
import SwiftUI

// ------------------------------------------------------------------- datos

/// Lo que da `vigilante.py disco ajustes --json`.
struct AjustesDeDisco: Codable {
    struct Carpeta: Codable, Identifiable {
        var ruta: String
        var existe: Bool
        var id: String { ruta }
    }
    var numeros: [String: Double]
    var de_fabrica: [String: Double]
    var comprobar_en_linea: Bool
    var carpetas: [Carpeta]
    var cambiado: Bool
    var error: String?
}

/// Una línea «[disco]» del registro: algo que Aligera hizo en el disco.
struct HechoDeDisco: Identifiable {
    var id: Int
    var cuando: String
    var texto: String
    var esAnalisis: Bool
}

/// Lo que está a punto de borrarse, a la espera del sí.
struct ConfirmacionDeDisco {
    let cuando: Double
    let hallazgos: [Hallazgo]
    var ids: [String] { hallazgos.map(\.id) }
}

struct ClaseDeDisco {
    var clave: String
    var titulo: String
    var corto: String
    var nota: String
    var simbolo: String
    var color: Color
    var vacio: String
}

let clasesDeDisco: [ClaseDeDisco] = [
    ClaseDeDisco(clave: "sola", titulo: "Aligera puede limpiarlo sola", corto: "Puedo limpiarlo sola",
                 nota: "Se vuelve a crear solo cuando haga falta: no pierdes nada.",
                 simbolo: "sparkles", color: .green,
                 vacio: "Ahora mismo no hay nada que pueda limpiar por mi cuenta."),
    ClaseDeDisco(clave: "contigo", titulo: "Te recomiendo borrarlo; decides tú", corto: "Decides tú",
                 nota: "Cada cosa pide tu sí. Lo que no se vuelve a crear va a la Papelera, de donde se puede recuperar.",
                 simbolo: "hand.point.up.left", color: .blue,
                 vacio: "No hay nada que te recomiende borrar."),
    ClaseDeDisco(clave: "cuidado", titulo: "Ocupa, pero no lo borres todavía", corto: "No lo borres todavía",
                 nota: "Borrarlo perdería algo. Cada cosa dice qué falta para poder borrarla sin riesgo.",
                 simbolo: "exclamationmark.triangle", color: .orange,
                 vacio: "No hay nada en esta lista."),
    ClaseDeDisco(clave: "activo", titulo: "En uso; mejor no tocarlo", corto: "En uso",
                 nota: "Se usó hace poco. Está aquí solo para que sepas qué ocupa.",
                 simbolo: "bolt", color: .gray,
                 vacio: "No hay nada en esta lista."),
]

/// Los ajustes de «cuántos días», con las palabras que se muestran.
let ajustesDeDias: [(clave: String, texto: String)] = [
    ("dias_proyecto", "Un proyecto es viejo si nadie lo toca en"),
    ("dias_compilaciones", "Una compilación de Xcode sobra si no se usa en"),
    ("dias_compilacion_de_proyecto", "Una carpeta de compilación dentro de un proyecto sobra si no se usa en"),
    ("dias_soporte", "Los símbolos de un dispositivo sobran si no lo conectas en"),
    ("dias_simulador", "Un simulador sobra si no se enciende en"),
    ("dias_chats", "Un chat de Claude es viejo si no se abre en"),
    ("dias_descargas", "Una descarga es vieja si no se toca en"),
    ("dias_app", "Una app se señala si no hay señales de uso en"),
]

func colorDeZona(_ clave: String) -> Color {
    switch clave {
    case "proyectos": return .blue
    case "apps": return .purple
    case "simuladores": return .teal
    case "xcode": return .indigo
    case "claude": return .orange
    case "descargas": return .green
    case "caches": return .pink
    default: return Color.gray.opacity(0.6)
    }
}

func simboloDeTipo(_ tipo: String) -> String {
    switch tipo {
    case "derived": return "hammer"
    case "soporte": return "iphone"
    case "archivos": return "archivebox"
    case "sim": return "ipad.and.iphone"
    case "proyecto": return "folder"
    case "carpeta": return "questionmark.folder"
    case "compilacion": return "shippingbox"
    case "chats": return "bubble.left.and.bubble.right"
    case "descarga": return "arrow.down.circle"
    case "app": return "square.grid.2x2"
    case "cache": return "internaldrive"
    default: return "doc"
    }
}

func simboloDeLinea(_ tipo: String) -> String {
    switch tipo {
    case "ok": return "checkmark.circle.fill"
    case "aviso": return "exclamationmark.triangle.fill"
    case "error": return "xmark.octagon.fill"
    default: return "info.circle.fill"
    }
}

func colorDeLinea(_ tipo: String) -> Color {
    switch tipo {
    case "ok": return .green
    case "aviso": return .orange
    case "error": return .red
    default: return .secondary
    }
}

func sumaDeDisco(_ lista: [Hallazgo]) -> Double { lista.reduce(0) { $0 + $1.tam_mb } }

func rutaCorta(_ ruta: String) -> String {
    ruta == casa.path || ruta.hasPrefix(casa.path + "/") ? "~" + ruta.dropFirst(casa.path.count) : ruta
}

/// «2026-12-11 16:37:58» -> «11 dic, 16:37».
func fechaDelRegistro(_ texto: String) -> String {
    let entrada = DateFormatter()
    entrada.locale = Locale(identifier: "en_US_POSIX")
    entrada.dateFormat = "yyyy-MM-dd HH:mm:ss"
    guard let fecha = entrada.date(from: texto.trimmingCharacters(in: .whitespaces)) else { return texto }
    let salida = DateFormatter()
    salida.locale = Locale(identifier: "es")
    salida.dateFormat = Calendar.current.isDate(fecha, equalTo: Date(), toGranularity: .year) ? "d MMM, HH:mm" : "d MMM yyyy, HH:mm"
    return salida.string(from: fecha)
}

let colaDeAjustesDeDisco = DispatchQueue(label: "aligera.disco.ajustes")   // de uno en uno y en orden

/// El último análisis en una frase; la misma en la tarjeta del panel y en la ventana.
func fraseDeDisco(_ informe: InformeDeDisco) -> String {
    let cuidado = informe.hallazgos.filter { $0.clase == "cuidado" }.count
    if informe.sola_mb < 1 && informe.contigo_mb < 1 {
        if cuidado == 0 { return "No encontré nada que convenga borrar." }
        return "Nada que convenga borrar ahora; hay \(cuidado == 1 ? "1 cosa" : "\(cuidado) cosas") para mirar."
    }
    if informe.sola_mb < 1 { return "Te recomiendo revisar \(tamanoDisco(informe.contigo_mb)). Cada cosa la decides tú." }
    if informe.contigo_mb < 1 { return "Puedo limpiar sola \(tamanoDisco(informe.sola_mb))." }
    return "Puedo limpiar sola \(tamanoDisco(informe.sola_mb)). Te recomiendo revisar \(tamanoDisco(informe.contigo_mb))."
}

// ------------------------------------------------------------------ modelo

extension Modelo {
    var hallazgosDeDisco: [Hallazgo] { informeDisco?.hallazgos ?? [] }
    var discoOcupado: Bool { avanceDisco != nil || aplicandoDisco != nil }

    /// Las zonas del último análisis. «Lo demás» se calcula con el espacio libre que muestra la app (el mismo
    /// del Finder, que cuenta lo que macOS puede liberar solo), para que las zonas y lo libre sumen el disco entero.
    var zonasDeDisco: [AreaDeDisco] {
        guard let informe = informeDisco else { return [] }
        var zonas = informe.areas.filter { $0.clave != "resto" }
        guard var demas = informe.areas.first(where: { $0.clave == "resto" }) else { return zonas }
        if espacio.total > 0 {
            demas.tam_mb = max(espacio.total - espacio.libre - zonas.reduce(0) { $0 + $1.tam_mb }, 0)
        }
        zonas.append(demas)
        return zonas
    }

    /// Lo que Aligera puede borrar o llevar a la Papelera; lo demás solo se muestra.
    func sePuedeBorrar(_ h: Hallazgo) -> Bool {
        h.accion != nil && (h.clase == "sola" || h.clase == "contigo")
    }

    /// Los hallazgos de una sección de la barra lateral: «clase:sola», «zona:xcode»…
    func hallazgos(deSeccion seccion: String) -> [Hallazgo] {
        if seccion.hasPrefix("clase:") {
            let clase = String(seccion.dropFirst(6))
            return hallazgosDeDisco.filter { $0.clase == clase }
        }
        if seccion.hasPrefix("zona:") {
            let zona = String(seccion.dropFirst(5))
            return hallazgosDeDisco.filter { $0.area == zona }
        }
        return []
    }

    /// Pide el sí antes de borrar: solo lo que sigue en el último análisis y se puede borrar, en su orden.
    func pedirBorrado(_ ids: [String]) {
        guard !discoOcupado, confirmacionDisco == nil, let informe = informeDisco else { return }
        let pedidos = Set(ids)
        let validos = informe.hallazgos.filter { pedidos.contains($0.id) && sePuedeBorrar($0) }
        if !validos.isEmpty { confirmacionDisco = ConfirmacionDeDisco(cuando: informe.cuando, hallazgos: validos) }
    }

    func confirmarBorrado() {
        guard let pedido = confirmacionDisco else { return }
        confirmacionDisco = nil
        aplicarDisco(pedido.ids, marca: "ventana", cuando: pedido.cuando)
    }

    // --- ajustes

    func cargarAjustesDeDisco() {
        ajustesDisco = nil
        avisoAjustesDisco = nil
        ordenDeAjustes(["ajustes"])
    }

    func cambiarAjusteDeDisco(_ clave: String, _ valor: String) {
        ordenDeAjustes(["ajuste", clave, valor])
    }

    func cambiarComprobacionEnLinea(_ valor: Bool) {
        guard comprobacionPendiente == nil else { return }
        ordenDeAjustes(["ajuste", "comprobar_en_linea", valor ? "si" : "no"], comprobacion: valor)
    }

    func restaurarAjustesDeDisco() { ordenDeAjustes(["ajuste", "fabrica"]) }

    func cambiarCarpetaDeDisco(_ orden: String, _ ruta: String) { ordenDeAjustes(["carpeta", orden, ruta]) }

    private func ordenDeAjustes(_ orden: [String], comprobacion: Bool? = nil) {
        let consulta = orden == ["ajustes"]
        guard let cuando = informeDisco?.cuando, consulta || ajustesDisco != nil else { return }
        if let valor = comprobacion { comprobacionPendiente = valor }
        // Un vigilante antiguo puede interpretar «disco ajustes» como una limpieza de simuladores.
        // disco.py solo muestra el uso si no conoce la orden. Los cambios sí pasan por el registro del vigilante.
        let argumentos = consulta ? [carpeta.appendingPathComponent("disco.py").path] : [programa, "disco"]
        colaDeAjustesDeDisco.async {
            let r = correr(python, argumentos + orden + ["--json"])
            let salida = Data(r.salida.utf8)
            let datos = try? JSONDecoder().decode(AjustesDeDisco.self, from: salida)
            let aviso: String?
            if let error = datos?.error ?? (try? JSONDecoder().decode([String: String].self, from: salida)["error"]) {
                aviso = error
            } else if r.codigo == 0, datos != nil {
                aviso = nil
            } else if consulta {
                aviso = "No pude leer los ajustes del disco. Puede que el vigilante instalado sea antiguo."
            } else {
                aviso = r.codigo != 0 && !r.mensaje.isEmpty ? r.mensaje : "No pude guardar los ajustes del disco."
            }
            DispatchQueue.main.async {
                if comprobacion != nil { self.comprobacionPendiente = nil }
                guard self.informeDisco?.cuando == cuando else { return }
                if let datos = datos, aviso == nil { self.ajustesDisco = datos }
                self.avisoAjustesDisco = aviso
                if !consulta { self.cargar() }
            }
        }
    }

    // --- historial

    /// Lo que Aligera hizo en el disco, según su registro (lo más reciente, primero).
    func cargarHistorialDeDisco() {
        DispatchQueue.global(qos: .utility).async {
            var hechos: [HechoDeDisco] = []
            if let archivo = try? FileHandle(forReadingFrom: rutaRegistro) {
                let fin = archivo.seekToEndOfFile()
                archivo.seek(toFileOffset: fin > 800_000 ? fin - 800_000 : 0)
                let texto = String(decoding: archivo.readDataToEndOfFile(), as: UTF8.self)
                archivo.closeFile()
                for linea in texto.split(separator: "\n") {
                    guard let marca = linea.range(of: "  [disco] "), linea.first?.isNumber == true else { continue }
                    let dicho = String(linea[marca.upperBound...])
                    hechos.append(HechoDeDisco(id: hechos.count, cuando: fechaDelRegistro(String(linea[..<marca.lowerBound])),
                                               texto: dicho, esAnalisis: dicho.hasPrefix("Análisis del disco")))
                }
            }
            let recientes = Array(hechos.reversed().prefix(300))
            DispatchQueue.main.async { self.historialDisco = recientes }
        }
    }
}

// ----------------------------------------------------------------- ventana

#if !PRUEBAS
struct VentanaDisco: View {
    @ObservedObject var m: Modelo

    var ocupado: Bool { m.discoOcupado }

    var body: some View {
        let fondoBloqueado = m.confirmacionDisco != nil || m.aplicandoDisco != nil
        return ZStack {
            VStack(spacing: 0) {
                cabecera
                Divider()
                HStack(spacing: 0) {
                    barraLateral.frame(width: 292)
                    Divider()
                    VStack(spacing: 0) {
                        if let r = m.resultadoDisco {
                            ViewThatFits(in: .vertical) {
                                resultado(r).fixedSize(horizontal: false, vertical: true)
                                ScrollView { resultado(r) }
                            }
                            .frame(maxHeight: 180, alignment: .top)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding([.horizontal, .top], 12)
                        }
                        contenido.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                        if !m.elegidosDisco.isEmpty {
                            Divider()
                            barraDeElegidos
                        }
                    }
                }
            }
            .disabled(fondoBloqueado)
            .accessibilityHidden(fondoBloqueado)
            if m.aplicandoDisco != nil {
                capa { borrando }
            } else if let pedido = m.confirmacionDisco {
                capa { confirmacion(pedido) }
            }
        }
        .frame(minWidth: 900, minHeight: 600)
        .background(Color(nsColor: .windowBackgroundColor))
        .onAppear {
            m.cargarDisco()
            m.cargarHistorialDeDisco()
        }
        .onChange(of: m.informeDisco?.cuando, initial: true) { _, _ in
            m.cargarAjustesDeDisco()
        }
        .onChange(of: m.aplicandoDisco) { _, nuevo in if nuevo == nil { m.cargarHistorialDeDisco() } }
        .onChange(of: m.avanceDisco) { _, nuevo in if nuevo == nil { m.cargarHistorialDeDisco() } }
    }

    // --- cabecera: cuánto queda libre y en qué se va lo demás

    var cabecera: some View {
        HStack(alignment: .top, spacing: 20) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(tamanoDisco(m.espacio.libre))
                        .font(.system(size: 30, weight: .semibold, design: .rounded)).monospacedDigit()
                    Text("libres de \(tamanoDisco(m.espacio.total))").font(.title3).foregroundStyle(.secondary)
                }
                barraDeZonas.frame(height: 14)
                leyenda
            }
            VStack(alignment: .trailing, spacing: 6) {
                Button { m.confirmacionDisco = nil; m.analizarDisco() } label: {
                    Label(m.informeDisco == nil ? "Analizar el disco" : "Analizar de nuevo", systemImage: "magnifyingglass")
                }
                .controlSize(.large)
                .disabled(ocupado || !m.hayAnalisisDeDisco)
                .help("Mira qué ocupa el disco y qué se puede borrar. Solo mira: no borra nada. Tarda unos minutos.")
                if let avance = m.avanceDisco {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.small)
                        Text(avance).font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.trailing)
                    }
                } else if let informe = m.informeDisco {
                    Text("Analizado \(hace(Date(timeIntervalSince1970: informe.cuando)))").font(.caption).foregroundStyle(.secondary)
                } else {
                    Text("Solo mira: no borra nada.").font(.caption).foregroundStyle(.secondary)
                }
            }
            .frame(width: 230, alignment: .trailing)
        }
        .padding(.horizontal, 20).padding(.vertical, 16)
    }

    var barraDeZonas: some View {
        let total = max(m.espacio.total, 1)
        let zonas = m.zonasDeDisco
        return GeometryReader { geo in
            ZStack(alignment: .leading) {
                Rectangle().fill(Color.primary.opacity(0.08))
                HStack(spacing: 1) {
                    if zonas.isEmpty {
                        Rectangle().fill(Color.accentColor.opacity(0.7))
                            .frame(width: geo.size.width * CGFloat(min(max(1 - m.espacio.libre / total, 0), 1)))
                    } else {
                        ForEach(zonas) { zona in
                            Rectangle().fill(colorDeZona(zona.clave))
                                .frame(width: max(geo.size.width * CGFloat(zona.tam_mb / total) - 1, 0))
                                .help("\(zona.nombre): \(tamanoDisco(zona.tam_mb))")
                        }
                    }
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 5, style: .continuous))
        }
    }

    var leyenda: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 185), spacing: 12, alignment: .leading)], alignment: .leading, spacing: 4) {
            ForEach(m.zonasDeDisco) { zona in
                puntoDeLeyenda(colorDeZona(zona.clave), zona.nombre, zona.tam_mb)
            }
            puntoDeLeyenda(Color.primary.opacity(0.15), "Libre", m.espacio.libre)
        }
    }

    func puntoDeLeyenda(_ color: Color, _ nombre: String, _ mb: Double) -> some View {
        HStack(spacing: 5) {
            Circle().fill(color).frame(width: 8, height: 8)
            Text(nombre).font(.caption).lineLimit(1)
            Text(tamanoDisco(mb)).font(.caption).foregroundStyle(.secondary).monospacedDigit()
        }
    }

    // --- barra lateral

    var barraLateral: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 2) {
                entrada("resumen", "Resumen", "house", nil, nil)
                titulillo("Qué hacer")
                ForEach(clasesDeDisco, id: \.clave) { clase in
                    let lista = m.hallazgos(deSeccion: "clase:" + clase.clave)
                    entrada("clase:" + clase.clave, clase.corto, clase.simbolo, clase.color,
                            lista.isEmpty ? nil : tamanoDisco(sumaDeDisco(lista)))
                }
                if !m.zonasDeDisco.isEmpty {
                    titulillo("Qué ocupa")
                    ForEach(m.zonasDeDisco) { zona in
                        entrada("zona:" + zona.clave, zona.nombre, "circle.fill", colorDeZona(zona.clave), tamanoDisco(zona.tam_mb))
                    }
                }
                titulillo("Más")
                entrada("historial", "Lo que se ha hecho", "clock.arrow.circlepath", nil, nil)
                entrada("ajustes", "Ajustes", "gearshape", nil, nil)
            }
            .padding(10)
        }
        .background(Color.primary.opacity(0.03))
    }

    func titulillo(_ texto: String) -> some View {
        Text(texto.uppercased()).font(.system(size: 10, weight: .semibold)).foregroundStyle(.secondary).tracking(0.6)
            .padding(.horizontal, 8).padding(.top, 12).padding(.bottom, 3)
    }

    func entrada(_ id: String, _ titulo: String, _ simbolo: String, _ color: Color?, _ derecha: String?) -> some View {
        let elegida = m.seccionDisco == id
        return Button { m.seccionDisco = id; m.busquedaDisco = "" } label: {
            HStack(spacing: 8) {
                Image(systemName: simbolo).font(.system(size: simbolo == "circle.fill" ? 9 : 13))
                    .foregroundStyle(color ?? Color.secondary).frame(width: 18)
                Text(titulo).font(.system(size: 13, weight: elegida ? .semibold : .regular)).lineLimit(1)
                    .minimumScaleFactor(0.85)
                Spacer(minLength: 4)
                if let derecha = derecha {
                    Text(derecha).font(.system(size: 11.5, design: .rounded)).monospacedDigit().foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 8).padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(elegida ? Color.accentColor.opacity(0.18) : Color.clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(titulo)
    }

    // --- contenido

    private var margenesDePagina: EdgeInsets {
        EdgeInsets(top: m.resultadoDisco == nil ? 20 : 16, leading: 20, bottom: 20, trailing: 20)
    }

    @ViewBuilder var contenido: some View {
        let seccion = m.seccionDisco
        if seccion == "ajustes" {
            paginaDeAjustes
        } else if seccion == "historial" {
            paginaDeHistorial
        } else if m.informeDisco == nil {
            sinAnalisis
        } else if seccion.hasPrefix("clase:") || seccion.hasPrefix("zona:") {
            paginaDeLista(seccion)
        } else {
            paginaDeResumen
        }
    }

    var sinAnalisis: some View {
        VStack(spacing: 12) {
            Image(systemName: "internaldrive").font(.system(size: 44)).foregroundStyle(.secondary)
            Text(m.avanceDisco == nil ? "Todavía no he mirado el disco" : "Mirando el disco…").font(.title2.weight(.semibold))
            Text("El análisis dice qué ocupa espacio, qué es cada cosa y qué se puede borrar. Solo mira: no borra nada. Tarda unos minutos.")
                .multilineTextAlignment(.center).foregroundStyle(.secondary).frame(maxWidth: 440)
            if let avance = m.avanceDisco {
                ProgressView()
                Text(avance).font(.callout).foregroundStyle(.secondary)
            } else if m.hayAnalisisDeDisco {
                Button { m.analizarDisco() } label: { Label("Analizar el disco", systemImage: "magnifyingglass") }
                    .controlSize(.large).buttonStyle(.borderedProminent)
            } else {
                Text("El vigilante instalado es antiguo y no sabe analizar el disco. Actualiza Aligera.")
                    .font(.callout).foregroundStyle(.orange)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(30)
    }


    var paginaDeResumen: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if let informe = m.informeDisco {
                    Text(fraseDeDisco(informe)).font(.title3.weight(.semibold)).fixedSize(horizontal: false, vertical: true)
                    LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
                        ForEach(clasesDeDisco, id: \.clave) { clase in tarjetaDeClase(clase) }
                    }
                    Text("Qué ocupa el disco").font(.headline).padding(.top, 4)
                    let mayor = max(m.zonasDeDisco.map(\.tam_mb).max() ?? 1, 1)
                    VStack(spacing: 8) {
                        ForEach(m.zonasDeDisco) { zona in filaDeZona(zona, mayor: mayor) }
                    }
                }
            }
            .padding(margenesDePagina)
        }
    }

    func tarjetaDeClase(_ clase: ClaseDeDisco) -> some View {
        let lista = m.hallazgos(deSeccion: "clase:" + clase.clave)
        let cuantas = lista.count == 1 ? "1 cosa" : "\(lista.count) cosas"
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Image(systemName: clase.simbolo).foregroundStyle(clase.color).font(.system(size: 15, weight: .semibold))
                Text(clase.titulo).font(.system(size: 13.5, weight: .semibold))
                Spacer(minLength: 0)
            }
            Text(lista.isEmpty ? "Nada" : tamanoDisco(sumaDeDisco(lista)))
                .font(.system(size: 22, weight: .semibold, design: .rounded)).monospacedDigit()
                .foregroundStyle(lista.isEmpty ? Color.secondary : Color.primary)
            Text(lista.isEmpty ? clase.vacio : "\(cuantas). \(clase.nota)")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            HStack(spacing: 8) {
                if clase.clave == "sola" && !lista.isEmpty {
                    Button { m.pedirBorrado(lista.map(\.id)) } label: { Label("Limpiar lo seguro…", systemImage: "sparkles") }
                        .buttonStyle(.borderedProminent).disabled(ocupado)
                }
                Button("Ver la lista") { m.seccionDisco = "clase:" + clase.clave; m.busquedaDisco = "" }
                    .disabled(lista.isEmpty)
                    .accessibilityLabel("Ver la lista: \(clase.corto)")
                Spacer(minLength: 0)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, minHeight: 152, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color.primary.opacity(0.055)))
    }

    func filaDeZona(_ zona: AreaDeDisco, mayor: Double) -> some View {
        Button { m.seccionDisco = "zona:" + zona.clave; m.busquedaDisco = "" } label: {
            HStack(alignment: .top, spacing: 10) {
                Circle().fill(colorDeZona(zona.clave)).frame(width: 10, height: 10).padding(.top, 4)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(zona.nombre).font(.system(size: 13.5, weight: .semibold))
                        Spacer(minLength: 8)
                        Text(tamanoDisco(zona.tam_mb)).font(.system(size: 13, design: .rounded)).monospacedDigit()
                    }
                    Barra(parte: zona.tam_mb / mayor, color: colorDeZona(zona.clave).opacity(0.8), alto: 5)
                    Text(zona.que_es).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    if let detalle = zona.detalle, !detalle.isEmpty {
                        Text(detalle).font(.caption).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).foregroundStyle(.tertiary).padding(.top, 4)
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color.primary.opacity(0.045)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .multilineTextAlignment(.leading)
        .accessibilityLabel("Zona: \(zona.nombre)")
    }

    // --- una lista: una clase («Decides tú») o una zona («Xcode»)

    func paginaDeLista(_ seccion: String) -> some View {
        let todos = m.hallazgos(deSeccion: seccion)
        let buscado = m.busquedaDisco.trimmingCharacters(in: .whitespaces)
        let lista = buscado.isEmpty ? todos
            : todos.filter { ($0.titulo + " " + $0.detalle + " " + $0.ruta).localizedCaseInsensitiveContains(buscado) }
        let clase = clasesDeDisco.first { "clase:" + $0.clave == seccion }
        return VStack(spacing: 0) {
            encabezadoDeLista(seccion, clase, todos, lista)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if lista.isEmpty {
                        Text(todos.isEmpty ? (clase?.vacio ?? "Aquí no encontré nada grande que comentar.") : "Nada coincide con «\(buscado)».")
                            .foregroundStyle(.secondary).padding(.vertical, 20).frame(maxWidth: .infinity)
                    }
                    ForEach(lista) { h in fila(h, conEtiqueta: clase == nil) }
                }
                .padding(16)
            }
        }
    }

    func encabezadoDeLista(_ seccion: String, _ clase: ClaseDeDisco?, _ todos: [Hallazgo], _ lista: [Hallazgo]) -> some View {
        let zona = m.zonasDeDisco.first { "zona:" + $0.clave == seccion }
        let borrables = lista.filter { m.sePuedeBorrar($0) }
        let todosElegidos = !borrables.isEmpty && borrables.allSatisfy { m.elegidosDisco.contains($0.id) }
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                if let clase = clase {
                    Image(systemName: clase.simbolo).foregroundStyle(clase.color).font(.system(size: 16, weight: .semibold))
                }
                Text(clase?.titulo ?? zona?.nombre ?? "Disco").font(.title3.weight(.semibold))
                Spacer(minLength: 8)
                Text(zona != nil ? tamanoDisco(zona?.tam_mb ?? 0) : (todos.isEmpty ? "" : tamanoDisco(sumaDeDisco(todos))))
                    .font(.system(size: 17, weight: .semibold, design: .rounded)).monospacedDigit()
            }
            Text(clase?.nota ?? [zona?.que_es, zona?.detalle].compactMap { $0 }.joined(separator: " "))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !todos.isEmpty {
                HStack(spacing: 10) {
                    if todos.count > 5 {
                        HStack(spacing: 4) {
                            Image(systemName: "magnifyingglass").foregroundStyle(.secondary).font(.caption)
                            TextField("Buscar en esta lista", text: $m.busquedaDisco).textFieldStyle(.plain).frame(width: 190)
                        }
                        .padding(.horizontal, 7).padding(.vertical, 4)
                        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Color.primary.opacity(0.07)))
                    }
                    Text(lista.count == 1 ? "1 cosa" : "\(lista.count) cosas").font(.caption).foregroundStyle(.secondary)
                    Spacer(minLength: 8)
                    if !borrables.isEmpty {
                        Button(todosElegidos ? "Quitar la selección" : "Elegir todo lo que se puede borrar (\(borrables.count))") {
                            if todosElegidos { m.elegidosDisco.subtract(borrables.map(\.id)) }
                            else { m.elegidosDisco.formUnion(borrables.map(\.id)) }
                        }
                        .disabled(ocupado)
                    }
                    if clase?.clave == "sola" && !todos.isEmpty {
                        Button { m.pedirBorrado(todos.map(\.id)) } label: { Label("Limpiar todo lo seguro…", systemImage: "sparkles") }
                            .buttonStyle(.borderedProminent).disabled(ocupado)
                    }
                }
                .controlSize(.small)
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
    }

    func fila(_ h: Hallazgo, conEtiqueta: Bool) -> some View {
        let borrable = m.sePuedeBorrar(h)
        let elegida = m.elegidosDisco.contains(h.id)
        return HStack(alignment: .top, spacing: 10) {
            if borrable {
                Toggle("", isOn: Binding(get: { m.elegidosDisco.contains(h.id) },
                                         set: { si in if si { m.elegidosDisco.insert(h.id) } else { m.elegidosDisco.remove(h.id) } }))
                    .toggleStyle(.checkbox).labelsHidden().disabled(ocupado)
                    .help("Elegirla para borrarla junto con otras.")
                    .accessibilityLabel("Elegir: \(h.titulo)")
            } else {
                Color.clear.frame(width: 16, height: 16)
            }
            Image(systemName: simboloDeTipo(h.tipo)).font(.system(size: 16))
                .foregroundStyle(colorDeZona(h.area ?? "")).frame(width: 24, height: 20)
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(h.titulo).font(.system(size: 13.5, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                    if conEtiqueta, let clase = clasesDeDisco.first(where: { $0.clave == h.clase }) { etiqueta(clase) }
                    Spacer(minLength: 8)
                    Text(tamanoDisco(h.tam_mb)).font(.system(size: 13.5, weight: .semibold, design: .rounded)).monospacedDigit()
                }
                if !h.detalle.isEmpty {
                    Text(h.detalle).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                Text(h.que_es).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if !h.consejo.isEmpty {
                    Text(h.consejo).font(.callout)
                        .foregroundStyle(h.clase == "cuidado" ? Color.orange : Color.primary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 8) {
                    if borrable {
                        Button(h.accion == "papelera" ? "A la Papelera…" : "Borrar…") { m.pedirBorrado([h.id]) }
                            .disabled(ocupado)
                            .accessibilityLabel("\(h.accion == "papelera" ? "A la Papelera" : "Borrar"): \(h.titulo)")
                    }
                    if !h.ruta.isEmpty {
                        Button("Mostrar en el Finder") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: h.ruta)])
                        }
                        .accessibilityLabel("Mostrar en el Finder: \(h.titulo)")
                        Text(rutaCorta(h.ruta)).font(.caption2).foregroundStyle(.tertiary)
                            .lineLimit(1).truncationMode(.middle).help(h.ruta)
                    }
                    Spacer(minLength: 0)
                }
                .controlSize(.small).padding(.top, 2)
            }
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color.primary.opacity(elegida ? 0.10 : 0.045)))
    }

    func etiqueta(_ clase: ClaseDeDisco) -> some View {
        Text(clase.corto).font(.caption2.weight(.medium))
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(Capsule().fill(clase.color.opacity(0.18)))
            .foregroundStyle(clase.color == .gray ? Color.secondary : clase.color)
            .fixedSize()
    }

    // --- lo elegido, y el sí antes de borrar

    var barraDeElegidos: some View {
        let elegidos = m.hallazgosDeDisco.filter { m.elegidosDisco.contains($0.id) }
        return HStack(spacing: 10) {
            Text("\(elegidos.count == 1 ? "1 cosa elegida" : "\(elegidos.count) cosas elegidas") · \(tamanoDisco(sumaDeDisco(elegidos)))")
                .font(.callout.weight(.medium)).monospacedDigit()
            Spacer()
            Button("Quitar la selección") { m.elegidosDisco = [] }
                .accessibilityLabel("Quitar toda la selección")
            Button { m.pedirBorrado(elegidos.map(\.id)) } label: { Label("Borrar lo elegido…", systemImage: "trash") }
                .buttonStyle(.borderedProminent).disabled(ocupado)
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }

    func capa<Contenido: View>(@ViewBuilder _ contenido: () -> Contenido) -> some View {
        ZStack {
            Color.black.opacity(0.35).contentShape(Rectangle()).onTapGesture { }     // no deja tocar lo de debajo
            contenido()
                .padding(20)
                .frame(width: 560)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color(nsColor: .windowBackgroundColor)))
                .shadow(color: .black.opacity(0.3), radius: 18, y: 6)
        }
    }

    var borrando: some View {
        HStack(spacing: 12) {
            ProgressView()
            VStack(alignment: .leading, spacing: 2) {
                Text("Borrando…").font(.headline)
                Text("Vuelvo a comprobar cada cosa antes de tocarla.").font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
        }
    }

    func confirmacion(_ pedido: ConfirmacionDeDisco) -> some View {
        let cosas = pedido.hallazgos
        let delTodo = cosas.filter { $0.accion != "papelera" }
        let aPapelera = cosas.filter { $0.accion == "papelera" }
        let listas = VStack(alignment: .leading, spacing: 12) {
            if !delTodo.isEmpty {
                listaDeConfirmacion("\(delTodo.count == 1 ? "Se borra" : "Se borran") del todo · \(tamanoDisco(sumaDeDisco(delTodo)))",
                                    delTodo.count == 1 ? "No pasa por la Papelera, así que no se puede recuperar."
                                                       : "No pasan por la Papelera, así que no se pueden recuperar.", "trash", delTodo)
            }
            if !aPapelera.isEmpty {
                listaDeConfirmacion("\(aPapelera.count == 1 ? "Va" : "Van") a la Papelera · \(tamanoDisco(sumaDeDisco(aPapelera)))",
                                    (aPapelera.count == 1 ? "Se puede" : "Se pueden")
                                        + " recuperar hasta que vacíes la Papelera. El espacio se libera al vaciarla.",
                                    "arrow.uturn.backward.circle", aPapelera)
            }
        }
        return VStack(alignment: .leading, spacing: 12) {
            Text(cosas.count == 1 ? "¿Borro esto?" : "¿Borro estas \(cosas.count) cosas?").font(.title3.weight(.semibold))
            if cosas.count > 7 {
                ScrollView { listas }.frame(height: 300)
            } else {
                listas
            }
            Text("Antes de tocar cada cosa vuelvo a comprobar que sigue como en el análisis. Si algo cambió, la dejo y te lo digo.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Cancelar") { m.confirmacionDisco = nil }.keyboardShortcut(.cancelAction)
                Button(delTodo.isEmpty ? "Sí, a la Papelera" : "Sí, borrar") { m.confirmarBorrado() }
                    .buttonStyle(.borderedProminent)
                    .accessibilityLabel("Confirmar el borrado")
            }
            .controlSize(.large)
        }
    }

    func listaDeConfirmacion(_ titulo: String, _ nota: String, _ simbolo: String, _ cosas: [Hallazgo]) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Label(titulo, systemImage: simbolo).font(.system(size: 13, weight: .semibold))
            Text(nota).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ForEach(cosas) { h in
                HStack(alignment: .firstTextBaseline) {
                    Text(h.titulo).font(.callout).lineLimit(1).truncationMode(.middle)
                    Spacer(minLength: 8)
                    Text(tamanoDisco(h.tam_mb)).font(.callout).monospacedDigit().foregroundStyle(.secondary)
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color.primary.opacity(0.055)))
    }

    func resultado(_ r: ResultadoDeDisco) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(r.liberado_mb > 0 ? "Liberé \(tamanoDisco(r.liberado_mb))"
                     : (r.papelera_mb > 0 ? "A la Papelera: \(tamanoDisco(r.papelera_mb))" : "Resultado"))
                    .font(.system(size: 13.5, weight: .semibold))
                Spacer()
                if r.papelera_mb > 0 {
                    Button("Abrir la Papelera") { NSWorkspace.shared.open(casa.appendingPathComponent(".Trash")) }
                        .controlSize(.small)
                        .help("Lo que está en la Papelera sigue ocupando espacio hasta que la vacíes.")
                }
                Button { m.resultadoDisco = nil } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help("Ocultar")
                    .accessibilityLabel("Ocultar el resultado")
            }
            ForEach(r.lineas) { linea in
                HStack(alignment: .firstTextBaseline, spacing: 7) {
                    Image(systemName: simboloDeLinea(linea.tipo)).foregroundStyle(colorDeLinea(linea.tipo)).frame(width: 16)
                    Text(linea.texto).font(.callout).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color.accentColor.opacity(0.10)))
    }

    // --- historial

    var paginaDeHistorial: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 4) {
                Text("Lo que Aligera ha hecho en el disco").font(.title3.weight(.semibold))
                Text("Sale de su registro. Lo más reciente, primero.").font(.callout).foregroundStyle(.secondary).padding(.bottom, 8)
                if m.historialDisco.isEmpty {
                    Text("Todavía no ha analizado ni borrado nada.").foregroundStyle(.secondary).padding(.vertical, 20)
                }
                ForEach(m.historialDisco) { hecho in
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Image(systemName: hecho.esAnalisis ? "magnifyingglass" : "checkmark.circle.fill")
                            .foregroundStyle(hecho.esAnalisis ? Color.secondary : Color.green).frame(width: 16)
                        Text(hecho.cuando).font(.caption).monospacedDigit().foregroundStyle(.secondary).frame(width: 104, alignment: .leading)
                        Text(hecho.texto).font(.callout).foregroundStyle(hecho.esAnalisis ? Color.secondary : Color.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                    }
                    .padding(.vertical, 3)
                }
            }
            .padding(margenesDePagina)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    // --- ajustes

    var paginaDeAjustes: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("Ajustes del análisis").font(.title3.weight(.semibold))
                if let aviso = m.avisoAjustesDisco {
                    Label(aviso, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).font(.callout)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if m.informeDisco == nil {
                    Text("Analiza el disco una vez para ver sus ajustes.").foregroundStyle(.secondary)
                } else if let a = m.ajustesDisco {
                    Tarjeta(titulo: "Cuándo algo se considera viejo") {
                        ForEach(ajustesDeDias, id: \.clave) { uno in filaDeNumero(uno.clave, uno.texto, "días", a) }
                    }
                    Tarjeta(titulo: "Qué se lista") {
                        filaDeNumero("min_mb", "No listar lo que ocupe menos de", "MB", a)
                    }
                    Tarjeta(titulo: "Proyectos") {
                        Toggle(isOn: Binding(get: { m.comprobacionPendiente ?? a.comprobar_en_linea },
                                             set: m.cambiarComprobacionEnLinea)) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Preguntar a GitHub (o donde esté subido) si cada proyecto está entero")
                                Text("Solo lee: no sube nada. Apagado, se fía de lo que git recuerda de la última vez.")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        .disabled(m.comprobacionPendiente != nil)
                        .accessibilityLabel("Preguntar al repositorio en internet")
                        Divider()
                        Text("Carpetas donde busco proyectos").font(.callout.weight(.medium))
                        ForEach(a.carpetas) { c in
                            HStack(spacing: 8) {
                                Image(systemName: "folder").foregroundStyle(.secondary)
                                Text(c.ruta).foregroundStyle(c.existe ? Color.primary : Color.secondary)
                                if !c.existe { Text("no existe").font(.caption).foregroundStyle(.secondary) }
                                Spacer()
                                Button { m.cambiarCarpetaDeDisco("quitar", c.ruta) } label: { Image(systemName: "minus.circle") }
                                    .buttonStyle(.borderless)
                                    .help("Dejar de buscar proyectos aquí. No borra la carpeta.")
                                    .accessibilityLabel("Quitar carpeta: \(c.ruta)")
                            }
                        }
                        Button("Agregar carpeta…") { elegirCarpeta() }.controlSize(.small)
                    }
                    HStack {
                        Text("Los cambios valen desde el próximo análisis.").font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Button("Volver a los de fábrica") { m.restaurarAjustesDeDisco() }.disabled(!a.cambiado)
                    }
                } else if m.avisoAjustesDisco == nil {
                    ProgressView()
                }
            }
            .padding(margenesDePagina)
            .frame(maxWidth: 720, alignment: .leading)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    func filaDeNumero(_ clave: String, _ texto: String, _ unidad: String, _ a: AjustesDeDisco) -> some View {
        let valor = Int(a.numeros[clave] ?? 0), fabrica = Int(a.de_fabrica[clave] ?? 0)
        let tope = clave == "min_mb" ? 100_000 : 3650
        let enlace = Binding<Int>(get: { valor },
                                  set: { nuevo in m.cambiarAjusteDeDisco(clave, String(min(max(nuevo, 1), tope))) })
        return HStack(spacing: 8) {
            Text(texto).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            if valor != fabrica {
                Text("de fábrica: \(fabrica)").font(.caption).foregroundStyle(.secondary)
            }
            TextField("", value: enlace, format: .number.grouping(.never))
                .frame(width: 62).multilineTextAlignment(.trailing).textFieldStyle(.roundedBorder)
                .accessibilityLabel(texto)
            Stepper("", value: enlace, in: 1...tope, step: clave == "min_mb" ? 50 : 1).labelsHidden()
                .accessibilityLabel("Subir o bajar: \(texto)")
            Text(unidad).foregroundStyle(.secondary).frame(width: 34, alignment: .leading)
        }
    }

    func elegirCarpeta() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Buscar aquí"
        panel.message = "Elige una carpeta donde tengas proyectos."
        if panel.runModal() == .OK, let url = panel.url { m.cambiarCarpetaDeDisco("agregar", url.path) }
    }
}
#endif
