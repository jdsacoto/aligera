// Aligera: icono y panel del Vigilante de RAM en la barra de menús.
// (El usuario pidió «ponle logo, nombre a la app»; el nombre lo eligió Claude.)
//
// Hecho el 2026-12-07 a pedido del usuario: ver el estado, pausar y, para comparar
// las reglas con Claude, poner su clave de la API. Ese mismo día pidió
// «una interfaz más amigable»: por eso es un panel y no un menú de texto.
//
// Este panel solo muestra y cambia ajustes. Quien revisa y cierra cosas es
// vigilante.py, que macOS ejecuta cada minuto aunque el icono esté cerrado.
// La app trae una copia del vigilante (Contents/Resources/motor) y la instala
// en ~/Library/Application Support/Aligera al pulsar «Instalar». Si ya existe
// la copia de desarrollo de ~/.claude/vigilante-ram, usa esa.
//
// La ventana «Disco» (todo lo del disco, en grande) está en disco.swift, y los medidores
// (procesador, gráfica, temperatura…), en medidores.swift.
//
// Compilar: icono/compilar.sh (y icono/hacer-dmg.sh para el .dmg).

import AppKit
import Darwin
import SwiftUI

let casa = FileManager.default.homeDirectoryForCurrentUser
let carpeta: URL = {
    let args = CommandLine.arguments
    if let i = args.firstIndex(of: "--carpeta"), i + 1 < args.count {   // solo para pruebas
        return URL(fileURLWithPath: args[i + 1])
    }
    let desarrollo = casa.appendingPathComponent(".claude/vigilante-ram")
    if FileManager.default.fileExists(atPath: desarrollo.appendingPathComponent("vigilante.py").path) { return desarrollo }
    return casa.appendingPathComponent("Library/Application Support/Aligera")
}()
let comando = carpeta.appendingPathComponent("instalacion/vigilante-ram").path
let motorEnApp = Bundle.main.resourceURL?.appendingPathComponent("motor")
let python = carpeta.appendingPathComponent("venv/bin/python").path
let programa = carpeta.appendingPathComponent("vigilante.py").path
let rutaRegistro = casa.appendingPathComponent("Library/Logs/vigilante-ram.log")
let rutaPausa = carpeta.appendingPathComponent("pausa.json")
let rutaEstado = carpeta.appendingPathComponent("estado.json")
let rutaAjustes = carpeta.appendingPathComponent("config.json")
let rutaClave = carpeta.appendingPathComponent("clave-api")
let rutaFrentes = carpeta.appendingPathComponent("frentes.json")   // cuándo se usó cada app; se queda en esta Mac
let rutaInformeDisco = carpeta.appendingPathComponent("disco.json")            // lo escribe `disco analizar`
let rutaProgresoDisco = carpeta.appendingPathComponent("disco-progreso.json")  // por dónde va el análisis
let etiquetaServicio = "local.vigilante-ram"

// ------------------------------------------------------------------ lectura

/// La memoria como la muestra el Monitor de Actividad (la misma cuenta que vigilante.py).
struct Memoria {
    var totalMB: Double
    var usadaMB: Double      // «Memoria usada»: todo menos la caché de archivos y lo libre
    var appMB: Double
    var fijaMB: Double
    var comprimidaMB: Double
    var cacheMB: Double
    var swapMB: Double
    var swapTotalMB: Double = 0
    var nivel: Int
    var usadaPct: Int { totalMB > 0 ? Int((100 * usadaMB / totalMB).rounded()) : 0 }
    var librePct: Int { max(0, 100 - usadaPct) }
    var disponibleMB: Double { max(0, totalMB - usadaMB) }
}

func enteroDelSistema(_ nombre: String) -> Int? {
    var valor: Int32 = 0
    var tam = MemoryLayout<Int32>.size
    return sysctlbyname(nombre, &valor, &tam, nil, 0) == 0 ? Int(valor) : nil
}

func leerMemoria() -> Memoria {
    var swap = xsw_usage()
    var tam = MemoryLayout<xsw_usage>.size
    let haySwap = sysctlbyname("vm.swapusage", &swap, &tam, nil, 0) == 0
    var totalBytes: UInt64 = 0
    var tamTotal = MemoryLayout<UInt64>.size
    sysctlbyname("hw.memsize", &totalBytes, &tamTotal, nil, 0)

    var info = vm_statistics64()
    var cuenta = mach_msg_type_number_t(MemoryLayout<vm_statistics64>.size / MemoryLayout<integer_t>.size)
    let leido = withUnsafeMutablePointer(to: &info) {
        $0.withMemoryRebound(to: integer_t.self, capacity: Int(cuenta)) {
            host_statistics64(mach_host_self(), HOST_VM_INFO64, $0, &cuenta)
        }
    } == KERN_SUCCESS
    let aMB = Double(vm_kernel_page_size) / 1_048_576
    let total = Double(totalBytes) / 1_048_576
    guard leido else {
        return Memoria(totalMB: total, usadaMB: 0, appMB: 0, fijaMB: 0, comprimidaMB: 0, cacheMB: 0,
                       swapMB: 0, nivel: 1)
    }
    let purgable = Double(info.purgeable_count)
    let cache = (Double(info.external_page_count) + purgable) * aMB
    let libres = max(0, Double(info.free_count) - Double(info.speculative_count)) * aMB   // «Pages free» de vm_stat
    return Memoria(totalMB: total,
                   usadaMB: max(0, total - cache - libres),
                   appMB: max(0, Double(info.internal_page_count) - purgable) * aMB,
                   fijaMB: Double(info.wire_count) * aMB,
                   comprimidaMB: Double(info.compressor_page_count) * aMB,
                   cacheMB: cache,
                   swapMB: haySwap ? Double(swap.xsu_used) / 1_048_576 : 0,
                   swapTotalMB: haySwap ? Double(swap.xsu_total) / 1_048_576 : 0,
                   nivel: enteroDelSistema("kern.memorystatus_vm_pressure_level") ?? 1)
}

func leerJSON(_ url: URL) -> [String: Any] {
    guard let datos = try? Data(contentsOf: url),
          let objeto = try? JSONSerialization.jsonObject(with: datos) as? [String: Any] else { return [:] }
    return objeto
}

func numero(_ dic: [String: Any], _ clave: String, _ porDefecto: Double) -> Double {
    (dic[clave] as? NSNumber)?.doubleValue ?? porDefecto
}

/// La misma cuenta que hace vigilante.py para decidir si hay presión.
func hayPresion(_ m: Memoria) -> Bool {
    let c = leerJSON(rutaAjustes)
    if m.nivel >= 2 { return true }
    if Double(m.librePct) < numero(c, "umbral_libre_pct", 10) { return true }
    return m.swapMB > numero(c, "umbral_swap_mb", 2500)
        && Double(m.librePct) < numero(c, "umbral_libre_con_swap_pct", 25)
}

func pausadoHasta() -> Date? {
    let hasta = numero(leerJSON(rutaPausa), "hasta", 0)
    return hasta > Date().timeIntervalSince1970 ? Date(timeIntervalSince1970: hasta) : nil
}

/// Comprueba la carpeta de verdad, también si se llega por un enlace o con otras mayúsculas.
func mismaCarpeta(_ a: URL, _ b: URL) -> Bool {
    var primera = stat(), segunda = stat()
    return stat(a.path, &primera) == 0 && stat(b.path, &segunda) == 0
        && primera.st_dev == segunda.st_dev && primera.st_ino == segunda.st_ino
}

func guionEnCopiaDePrueba(_ argumentos: [String], entorno: [String: String], carpeta: URL) -> Bool {
    var esCarpeta: ObjCBool = false
    guard let i = argumentos.firstIndex(of: "--carpeta"), i + 1 < argumentos.count,
          let hogar = entorno["HOME"], hogar.hasPrefix("/"), hogar == entorno["CFFIXED_USER_HOME"],
          FileManager.default.fileExists(atPath: hogar, isDirectory: &esCarpeta), esCarpeta.boolValue,
          FileManager.default.fileExists(atPath: carpeta.path, isDirectory: &esCarpeta), esCarpeta.boolValue,
          let rutaReal = getpwuid(getuid())?.pointee.pw_dir else { return false }
    let real = URL(fileURLWithPath: String(cString: rutaReal))
    return !mismaCarpeta(URL(fileURLWithPath: hogar), real)
        && !mismaCarpeta(carpeta, real.appendingPathComponent(".claude/vigilante-ram"))
        && !mismaCarpeta(carpeta, real.appendingPathComponent("Library/Application Support/Aligera"))
}

struct SalidaDeOrden {
    var codigo: Int32
    var salida: String
    var errores: String
    var mensaje: String {
        [salida, errores].map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }.joined(separator: "\n")
    }
}

private final class LecturaDeErrores: Operation, @unchecked Sendable {
    let tubo = Pipe()
    private(set) var texto = ""
    override func main() {
        texto = String(decoding: tubo.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
    }
}

@discardableResult
func correr(_ ruta: String, _ argumentos: [String]) -> SalidaDeOrden {
    let proceso = Process()
    proceso.executableURL = URL(fileURLWithPath: ruta)
    proceso.arguments = argumentos
    var esCarpeta: ObjCBool = false
    if ruta == python, CommandLine.arguments.contains("--guion"),
       let hogar = ProcessInfo.processInfo.environment["CFFIXED_USER_HOME"], hogar.hasPrefix("/"),
       FileManager.default.fileExists(atPath: hogar, isDirectory: &esCarpeta), esCarpeta.boolValue {
        var entorno = ProcessInfo.processInfo.environment
        entorno["HOME"] = hogar
        proceso.environment = entorno
    }
    let salida = Pipe(), errores = LecturaDeErrores()
    proceso.standardOutput = salida
    proceso.standardError = errores.tubo
    do { try proceso.run() } catch {
        return SalidaDeOrden(codigo: -1, salida: "", errores: "No se pudo ejecutar \(ruta): \(error.localizedDescription)")
    }
    // Si uno de los tubos se llena, Python espera. Hay que vaciar ambos a la vez.
    DispatchQueue.global(qos: .utility).async { errores.start() }
    let datos = salida.fileHandleForReading.readDataToEndOfFile()
    errores.waitUntilFinished()
    proceso.waitUntilExit()
    return SalidaDeOrden(codigo: proceso.terminationStatus, salida: String(decoding: datos, as: UTF8.self), errores: errores.texto)
}

func motorInstalado() -> Bool {
    FileManager.default.fileExists(atPath: python) && FileManager.default.fileExists(atPath: programa)
}

func versionEn(_ url: URL?) -> String? {
    guard let url = url, let texto = try? String(contentsOf: url.appendingPathComponent("VERSION"), encoding: .utf8)
    else { return nil }
    return texto.trimmingCharacters(in: .whitespacesAndNewlines)
}

func servicioEncendido() -> Bool {
    correr("/bin/launchctl", ["print", "gui/\(getuid())/\(etiquetaServicio)"]).codigo == 0
}

/// Anota que esa app se acaba de usar. Olvida lo de hace más de dos días.
func anotarFrente(_ bundle: String, en ruta: URL, ahora: Double = Date().timeIntervalSince1970) {
    let guardados = (try? Data(contentsOf: ruta)).flatMap { try? JSONDecoder().decode([String: Double].self, from: $0) }
    var frentes = (guardados ?? [:]).filter { $0.value > ahora - 2 * 86400 && $0.value <= ahora }
    frentes[bundle] = ahora
    guard let datos = try? JSONEncoder().encode(frentes), (try? datos.write(to: ruta, options: .atomic)) != nil else { return }
    try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: ruta.path)
}

func hayClaveGuardada() -> Bool {
    let tam = (try? FileManager.default.attributesOfItem(atPath: rutaClave.path)[.size] as? NSNumber)?.intValue ?? 0
    return tam > 0
}

/// Guarda la clave en un archivo que solo el usuario puede leer (permisos 600).
func guardarClave(_ clave: String, en destino: URL) -> Bool {
    var esCarpeta: ObjCBool = false
    if FileManager.default.fileExists(atPath: destino.path, isDirectory: &esCarpeta), esCarpeta.boolValue { return false }
    var plantilla = Array(destino.deletingLastPathComponent().appendingPathComponent(".clave-XXXXXX").path.utf8CString)
    let descriptor = mkstemp(&plantilla)
    guard descriptor >= 0 else { return false }
    let temporal = String(cString: plantilla)
    defer { unlink(temporal) }
    let archivo = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    do {
        guard fchmod(descriptor, 0o600) == 0 else { return false }
        try archivo.write(contentsOf: Data(clave.utf8))
        try archivo.close()
        return rename(temporal, destino.path) == 0
    } catch { return false }
}

func hace(_ fecha: Date) -> String {
    let s = Int(Date().timeIntervalSince(fecha))
    if s < 90 { return "hace \(max(s, 0)) s" }
    if s < 5400 { return "hace \(s / 60) min" }
    if s < 172_800 { return "hace \(s / 3600) h" }
    return "hace \(s / 86_400) días"
}

func hora(_ fecha: Date) -> String {
    let f = DateFormatter()
    f.dateFormat = "HH:mm"
    return f.string(from: fecha)
}

func tamano(_ mb: Double) -> String {
    mb >= 1000 ? String(format: "%.1f GB", mb / 1024).replacingOccurrences(of: ".", with: ",")
               : "\(Int(mb.rounded())) MB"
}

/// Tamaños en disco como los muestra el Finder (unidades decimales). `mib` viene de `du`.
func tamanoDisco(_ mib: Double) -> String {
    let megas = mib * 1.048576
    return megas >= 1000 ? String(format: "%.1f GB", megas / 1000).replacingOccurrences(of: ".", with: ",")
                         : "\(Int(megas.rounded())) MB"
}

struct Espacio {
    var libre: Double    // MiB
    var total: Double
}

// macOS a veces da cero para uso importante aunque queden bytes libres.
func bytesLibres(_ paraUsoImportante: Int64?, _ disponibles: Int?) -> Int64 {
    max(paraUsoImportante ?? 0, Int64(disponibles ?? 0))
}

func espacioEnDisco() -> Espacio {
    let valores = try? casa.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey,
                                                     .volumeAvailableCapacityKey, .volumeTotalCapacityKey])
    let libre = bytesLibres(valores?.volumeAvailableCapacityForImportantUsage, valores?.volumeAvailableCapacity)
    return Espacio(libre: Double(libre) / 1_048_576,
                   total: Double(valores?.volumeTotalCapacity ?? 0) / 1_048_576)
}

// -------------------------------------------------- datos que da vigilante.py

struct Ocupa: Codable, Identifiable {
    var nombre: String
    var mb: Double
    var nota: String
    var detalle: String?   // una frase más, solo en «Más detalle» (p. ej., cuándo se apaga un simulador)
    var pct: Double
    var cerrar: String?    // identidad del emulador que permite cerrar el vigilante
    var id: String { cerrar ?? (nombre + "|" + nota) }
}

struct Hecho: Codable, Identifiable {
    var cuando: Double
    var origen: String
    var texto: String
    var id: String { "\(cuando) \(texto)" }
}

struct DatosPanel: Codable {
    var total_gb: Double
    var credencial: Bool
    var mejora: Bool? = nil           // la Mac de quien mejora las reglas: ahí se ve la tarjeta de Claude
    var consulta: Bool
    var cierre: Bool
    var avisos: Bool
    var simuladores: Bool?            // opcionales: un vigilante viejo no los manda
    var minutos_simuladores: Int?
    var emulador: Bool?
    var codex: Bool?
    var disco: Bool?                  // limpiar el disco de los simuladores apagados
    var error_config: String?
    var ocupan: [Ocupa]
    var hechos: [Hecho]
}

struct Linea: Codable, Identifiable {
    var tipo: String
    var texto: String
    var id: String { tipo + texto }
}

struct Resultado: Codable {
    var lineas: [Linea]
    var liberado_mb: Double
    var disco_mb: Double? = nil       // disco liberado en simuladores apagados (un vigilante viejo no lo manda)
}

// Lo que deja `vigilante.py disco analizar` en disco.json (solo lo que el panel usa).
struct AreaDeDisco: Codable, Identifiable {
    var clave: String
    var nombre: String
    var que_es: String
    var detalle: String?     // una frase con lo que encontró: «50 chats guardados ocupan…»
    var tam_mb: Double
    var id: String { clave }
}

struct Hallazgo: Codable, Identifiable {
    var id: String
    var tipo: String
    var titulo: String
    var que_es: String
    var tam_mb: Double
    var clase: String        // sola · contigo · cuidado · activo
    var consejo: String
    var detalle: String
    var accion: String?      // borrar · papelera · simulador, o nada si lo borra el usuario a mano
    var ruta: String
    var area: String?        // la zona a la que pertenece: xcode, proyectos, apps… (un análisis viejo no la trae)
}

struct InformeDeDisco: Codable {
    var cuando: Double
    var areas: [AreaDeDisco]
    var hallazgos: [Hallazgo]
    var sola_mb: Double
    var contigo_mb: Double
}

struct ResultadoDeDisco: Codable {
    var lineas: [Linea]
    var liberado_mb: Double
    var papelera_mb: Double
}

struct ProgresoDeDisco: Codable {
    var fase: String
    var paso: Int
    var de: Int
}

// ------------------------------------------------------- versiones nuevas
// Pedido del usuario el 2026-12-07: «algo que busque versiones nuevas cada mes».
// Solo pregunta a GitHub cuál es la última versión y avisa; nunca descarga ni instala nada.

let urlUltimaVersion = URL(string: "https://api.github.com/repos/jdsacoto/aligera/releases/latest")!
let paginaVersiones = URL(string: "https://github.com/jdsacoto/aligera/releases/latest")!
let segundosEntreBusquedas: TimeInterval = 30 * 86_400   // una vez al mes
let versionActual: String = {
    let args = CommandLine.arguments
    if let i = args.firstIndex(of: "--como-version"), i + 1 < args.count { return args[i + 1] }   // solo para pruebas
    return Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
}()

/// «1.10.0» es más nueva que «1.9.2». Acepta la «v» de las etiquetas de GitHub.
func esMasNueva(_ a: String, que b: String) -> Bool {
    func partes(_ v: String) -> [Int] {
        v.trimmingCharacters(in: CharacterSet(charactersIn: "vV ")).split(separator: ".")
            .map { Int($0.prefix(while: { $0.isNumber })) ?? 0 }
    }
    let x = partes(a), y = partes(b)
    for i in 0..<max(x.count, y.count) {
        let p = i < x.count ? x[i] : 0, q = i < y.count ? y[i] : 0
        if p != q { return p > q }
    }
    return false
}

// ------------------------------------------------------------------- modelo

final class Modelo: ObservableObject {
    private let colaDelPanel = DispatchQueue(label: "aligera.panel", qos: .userInitiated)
    private let servicio: () -> Bool
    let medidores = Medidores()

    init(servicio: @escaping () -> Bool = servicioEncendido) {
        self.servicio = servicio
    }
    @Published var memoria = leerMemoria()
    @Published var presion = false
    @Published var pausa: Date? = nil
    @Published var encendido = true
    @Published var ultimaRevision: Date? = nil
    @Published var datos: DatosPanel? = nil
    @Published var consulta = true
    @Published var cierre = true
    @Published var avisos = true
    @Published var simuladores = true
    @Published var minutosSimuladores = 30
    @Published var emulador = true
    @Published var codex = true
    @Published var disco = false
    @Published var hayDisco = false   // el vigilante instalado sabe limpiar el disco de los simuladores
    @Published private(set) var guardandoInterruptor = false
    @Published var avisoAjuste: String? = nil
    @Published var hayClave = false
    // Disco
    @Published var hayAnalisisDeDisco = false          // el vigilante instalado trae disco.py
    @Published var espacio = espacioEnDisco()
    @Published var informeDisco: InformeDeDisco? = nil
    @Published var avanceDisco: String? = nil          // mientras analiza
    @Published var aplicandoDisco: String? = nil       // el id (o «seguro») de lo que se está borrando
    @Published var resultadoDisco: ResultadoDeDisco? = nil
    private var relojDisco: Timer?
    // Ventana «Disco» (disco.swift)
    @Published var seccionDisco = "resumen"            // lo elegido en la barra lateral
    @Published var busquedaDisco = ""
    @Published var elegidosDisco: Set<String> = []     // lo marcado para borrar de una vez
    @Published var confirmacionDisco: ConfirmacionDeDisco? = nil
    @Published var ajustesDisco: AjustesDeDisco? = nil
    @Published var comprobacionPendiente: Bool? = nil
    @Published var avisoAjustesDisco: String? = nil
    @Published var historialDisco: [HechoDeDisco] = []
    @Published var trabajando: String? = nil
    @Published var tituloResultado = ""
    @Published var resultado: Resultado? = nil
    @Published var pidiendoClave = false
    @Published var avisoClave: String? = nil
    @Published var instalado = motorInstalado()
    @Published var instalando = false
    @Published var avisoInstalacion: String? = nil
    @Published var faltaPython = false

    // Versiones nuevas (se guardan entre aperturas en las preferencias de la app).
    @Published var versionNueva: String? = {
        guard let v = UserDefaults.standard.string(forKey: "versionNueva"), esMasNueva(v, que: versionActual) else { return nil }
        return v
    }()
    @Published var paginaNueva = URL(string: UserDefaults.standard.string(forKey: "paginaVersionNueva") ?? "") ?? paginaVersiones
    @Published var versionDescartada = UserDefaults.standard.string(forKey: "versionDescartada")
    @Published var buscandoVersion = false
    @Published var avisoVersion: String? = nil
    @Published var buscarCadaMes = UserDefaults.standard.object(forKey: "buscarVersiones") as? Bool ?? true {
        didSet { UserDefaults.standard.set(buscarCadaMes, forKey: "buscarVersiones") }
    }

    /// Hay una versión nueva que el usuario no ha descartado.
    var hayVersionNueva: Bool { versionNueva != nil && versionNueva != versionDescartada }

    /// Pregunta a GitHub por la última versión. La automática solo va si pasó un mes desde la anterior.
    func buscarVersion(manual: Bool) {
        let preferencias = UserDefaults.standard
        if !manual {
            guard buscarCadaMes,
                  Date().timeIntervalSince1970 - preferencias.double(forKey: "ultimaBusquedaVersion") >= segundosEntreBusquedas
            else { return }
        }
        guard !buscandoVersion else { return }
        buscandoVersion = true
        avisoVersion = manual ? "Buscando versiones nuevas…" : nil
        var pedido = URLRequest(url: urlUltimaVersion, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        pedido.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        pedido.setValue("Aligera", forHTTPHeaderField: "User-Agent")
        URLSession.shared.dataTask(with: pedido) { datos, _, _ in
            let json = datos.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let etiqueta = (json?["tag_name"] as? String)?.trimmingCharacters(in: CharacterSet(charactersIn: "vV "))
            let pagina = (json?["html_url"] as? String).flatMap(URL.init(string:))
            DispatchQueue.main.async {
                self.buscandoVersion = false
                guard let etiqueta = etiqueta, !etiqueta.isEmpty else {
                    if manual { self.avisoVersion = "No pude consultar GitHub. Prueba más tarde." }
                    return
                }
                preferencias.set(Date().timeIntervalSince1970, forKey: "ultimaBusquedaVersion")
                if esMasNueva(etiqueta, que: versionActual) {
                    self.versionNueva = etiqueta
                    self.paginaNueva = pagina ?? paginaVersiones
                    preferencias.set(etiqueta, forKey: "versionNueva")
                    preferencias.set(self.paginaNueva.absoluteString, forKey: "paginaVersionNueva")
                    if manual {   // si la busca a mano, la vuelve a mostrar aunque la hubiera descartado
                        self.versionDescartada = nil
                        preferencias.removeObject(forKey: "versionDescartada")
                    }
                    self.avisoVersion = nil
                } else {
                    self.versionNueva = nil
                    preferencias.removeObject(forKey: "versionNueva")
                    if manual { self.avisoVersion = "Tienes la última versión (\(versionActual))." }
                }
            }
        }.resume()
    }

    func descartarVersion() {
        versionDescartada = versionNueva
        UserDefaults.standard.set(versionNueva, forKey: "versionDescartada")
    }

    /// Instala (o actualiza) el vigilante con la copia que trae la app.
    func instalar() {
        guard !instalando else { return }
        guard let motor = motorEnApp,
              FileManager.default.fileExists(atPath: motor.appendingPathComponent("vigilante.py").path) else {
            avisoInstalacion = "Esta copia de Aligera no trae el vigilante."
            return
        }
        instalando = true
        avisoInstalacion = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let r = correr("/bin/zsh", [motor.appendingPathComponent("instalacion/instalar-motor.sh").path,
                                        carpeta.path, Bundle.main.bundlePath])
            DispatchQueue.main.async {
                self.instalando = false
                self.instalado = motorInstalado()
                self.faltaPython = r.codigo == 3
                switch r.codigo {
                case 0: self.avisoInstalacion = nil
                case 3: self.avisoInstalacion = "Falta Python de Apple. Instala las herramientas de Apple y vuelve a pulsar «Instalar»."
                case 4: self.avisoInstalacion = "Primero arrastra Aligera a la carpeta Aplicaciones y ábrela desde ahí."
                default:
                    let ultima = r.mensaje.split(separator: "\n").last.map(String.init) ?? ""
                    self.avisoInstalacion = "No se pudo instalar. \(ultima)"
                }
                self.cargar()
            }
        }
    }

    /// Si la app es más nueva que el vigilante instalado, lo actualiza en silencio.
    /// Nunca toca una copia de desarrollo (con .git).
    func actualizarSiHaceFalta() {
        guard instalado,
              !FileManager.default.fileExists(atPath: carpeta.appendingPathComponent(".git").path),
              let nueva = versionEn(motorEnApp), nueva != versionEn(carpeta) else { return }
        instalar()
    }

    /// Lo barato: se refresca cada pocos segundos, también con el panel cerrado.
    func refrescarRapido() {
        memoria = leerMemoria()
        presion = hayPresion(memoria)
        pausa = pausadoHasta()
    }

    /// Lo completo: al abrir el panel y después de cada acción.
    func cargar() {
        refrescarRapido()
        cargarDisco()
        hayClave = hayClaveGuardada()
        ultimaRevision = (try? FileManager.default.attributesOfItem(atPath: rutaEstado.path))?[.modificationDate] as? Date
        colaDelPanel.async {
            let encendido = self.servicio()
            let salida = correr(python, [programa, "panel"]).salida
            let datos = try? JSONDecoder().decode(DatosPanel.self, from: Data(salida.utf8))
            DispatchQueue.main.async {
                self.encendido = encendido
                if let datos = datos { self.mostrarPanel(datos) }
            }
        }
    }

    func mostrarPanel(_ datos: DatosPanel) {
        self.datos = datos
        if datos.error_config == nil { avisoAjuste = nil }
        minutosSimuladores = datos.minutos_simuladores ?? 30
        hayDisco = datos.disco != nil
        // Un panel pedido antes del clic todavía puede traer el valor anterior.
        guard !guardandoInterruptor else { return }
        consulta = datos.consulta
        cierre = datos.cierre
        avisos = datos.avisos
        simuladores = datos.simuladores ?? true
        emulador = datos.emulador ?? true
        codex = datos.codex ?? true
        disco = datos.disco ?? false
    }

    func liberar(simular: Bool) {
        ejecutarRevision(["liberar"] + (simular ? ["--simular"] : []),
                         ocupacion: simular ? "Mirando qué se podría cerrar…" : "Liberando memoria…") { r in
            simular ? "Esto es lo que haría"
                : (r.liberado_mb > 0 ? "Liberé unos \(tamano(r.liberado_mb))"
                   : ((r.disco_mb ?? 0) > 0 ? "Liberé \(tamano(r.disco_mb ?? 0)) de disco" : "Revisión hecha"))
        }
    }

    func cerrarEmulador(_ identidad: String) {
        ejecutarRevision(["cerrar", "emulador", "--id", identidad, "--json"],
                         ocupacion: "Cerrando el emulador…") { _ in "Cierre del emulador" }
    }

    private func ejecutarRevision(_ argumentos: [String], ocupacion: String, titulo: @escaping (Resultado) -> String) {
        guard trabajando == nil else { return }
        trabajando = ocupacion
        resultado = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let salida = correr(python, [programa] + argumentos).salida
            let r = (try? JSONDecoder().decode(Resultado.self, from: Data(salida.utf8)))
                ?? Resultado(lineas: [Linea(tipo: "error", texto: "No pude completar la revisión. Mira el registro para ver el detalle.")],
                             liberado_mb: 0)
            DispatchQueue.main.async {
                self.trabajando = nil
                self.tituloResultado = titulo(r)
                self.resultado = r
                self.cargar()
            }
        }
    }

    // --- disco

    func cargarDisco() {
        espacio = espacioEnDisco()
        hayAnalisisDeDisco = FileManager.default.fileExists(atPath: carpeta.appendingPathComponent("disco.py").path)
        if let datos = try? Data(contentsOf: rutaInformeDisco) {
            informeDisco = try? JSONDecoder().decode(InformeDeDisco.self, from: datos)
        } else {
            informeDisco = nil
        }
        // Lo elegido o por confirmar solo vale mientras siga en el análisis y se pueda borrar.
        let borrables = Set(hallazgosDeDisco.filter { sePuedeBorrar($0) }.map(\.id))
        if !elegidosDisco.isSubset(of: borrables) { elegidosDisco.formIntersection(borrables) }
        if let pedido = confirmacionDisco, !Set(pedido.ids).isSubset(of: borrables) { confirmacionDisco = nil }
    }

    /// Analiza el disco (solo lee). Tarda unos minutos: va diciendo por dónde va.
    func analizarDisco() {
        guard avanceDisco == nil, aplicandoDisco == nil else { return }
        avanceDisco = "Empezando a mirar el disco…"
        resultadoDisco = nil
        relojDisco?.invalidate()
        relojDisco = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in
            guard let self = self, self.avanceDisco != nil,
                  let datos = try? Data(contentsOf: rutaProgresoDisco),
                  let p = try? JSONDecoder().decode(ProgresoDeDisco.self, from: datos) else { return }
            self.avanceDisco = "Mirando: \(p.fase) (\(p.paso) de \(p.de))…"
        }
        DispatchQueue.global(qos: .utility).async {
            let r = correr(python, [programa, "disco", "analizar", "--json"])
            DispatchQueue.main.async {
                self.relojDisco?.invalidate()
                self.relojDisco = nil
                self.avanceDisco = nil
                if r.codigo != 0 {
                    let aviso = (try? JSONDecoder().decode([String: String].self, from: Data(r.salida.utf8)))?["error"]
                    let texto = (aviso ?? r.mensaje).contains("Ya hay un análisis")
                        ? "Ya hay un análisis en marcha. Espera a que termine."
                        : (aviso ?? "No pude analizar el disco. Mira el registro para ver el detalle.")
                    self.resultadoDisco = ResultadoDeDisco(lineas: [Linea(tipo: "error", texto: texto)], liberado_mb: 0, papelera_mb: 0)
                }
                self.cargar()
            }
        }
    }

    /// Borra o lleva a la Papelera lo pedido. El vigilante vuelve a comprobar cada cosa antes de tocarla.
    func aplicarDisco(_ ids: [String], marca: String, cuando: Double) {
        guard !ids.isEmpty, avanceDisco == nil, aplicandoDisco == nil else { return }
        aplicandoDisco = marca
        DispatchQueue.global(qos: .userInitiated).async {
            let salida = correr(python, [programa, "disco", "aplicar"] + ids + ["--analisis", String(describing: cuando), "--json"]).salida
            let r = (try? JSONDecoder().decode(ResultadoDeDisco.self, from: Data(salida.utf8)))
                ?? ResultadoDeDisco(lineas: [Linea(tipo: "error", texto: "No pude completar la limpieza. Mira el registro para ver el detalle.")],
                                    liberado_mb: 0, papelera_mb: 0)
            DispatchQueue.main.async {
                self.aplicandoDisco = nil
                self.resultadoDisco = r
                self.cargar()
            }
        }
    }

    func pausar(_ minutos: Int) {
        ejecutarAjuste(comando, ["pausar", String(minutos)])
    }

    func reanudar() {
        ejecutarAjuste(comando, ["reanudar"])
    }

    func cambiar(_ nombre: String, _ valor: Bool) {
        let interruptores: [String: ReferenceWritableKeyPath<Modelo, Bool>] = [
            "claude": \.consulta, "cierre": \.cierre, "avisos": \.avisos,
            "simuladores": \.simuladores, "emulador": \.emulador, "codex": \.codex, "disco": \.disco
        ]
        guard !guardandoInterruptor, let propiedad = interruptores[nombre] else { return }
        let anterior = self[keyPath: propiedad]
        guardandoInterruptor = true
        self[keyPath: propiedad] = valor
        ejecutarAjuste(python, [programa, "interruptor", nombre, valor ? "si" : "no"]) { bien in
            if !bien { self[keyPath: propiedad] = anterior }
            self.guardandoInterruptor = false
        }
    }

    func cambiarServicio() {
        ejecutarAjuste(comando, [encendido ? "parar" : "iniciar"])
    }

    private func ejecutarAjuste(_ ruta: String, _ argumentos: [String], alTerminar: @escaping (Bool) -> Void = { _ in }) {
        colaDelPanel.async {
            let r = correr(ruta, argumentos)
            DispatchQueue.main.async {
                let bien = r.codigo == 0
                alTerminar(bien)
                self.avisoAjuste = bien ? nil : (r.mensaje.isEmpty ? "No se pudo cambiar el ajuste." : r.mensaje)
                if bien { self.cargar() }
            }
        }
    }

    func guardar(clave cruda: String) {
        let clave = cruda.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clave.isEmpty else { return }
        if guardarClave(clave, en: rutaClave) {
            correr(comando, ["anotar", "Clave de API guardada desde el icono"])
            avisoClave = clave.hasPrefix("sk-ant-") ? nil
                : "Guardada, aunque no parece una clave de Claude (suelen empezar por «sk-ant-»)."
            pidiendoClave = false
        } else {
            avisoClave = "No se pudo guardar la clave."
        }
        cargar()
    }

    func borrarClave() {
        try? FileManager.default.removeItem(at: rutaClave)
        correr(comando, ["anotar", "Clave de API borrada desde el icono"])
        avisoClave = nil
        cargar()
    }
}

#if PRUEBAS
probarModelo()
#else
// -------------------------------------------------------------------- panel

struct Tarjeta<Contenido: View>: View {
    var titulo: String? = nil
    @ViewBuilder var contenido: Contenido

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let titulo = titulo {
                Text(titulo.uppercased())
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(.secondary)
                    .tracking(0.6)
            }
            contenido
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color.primary.opacity(0.055)))
    }
}

struct Barra: View {
    var parte: Double
    var color: Color
    var alto: CGFloat = 8

    var body: some View {
        GeometryReader { g in
            ZStack(alignment: .leading) {
                Capsule().fill(Color.primary.opacity(0.10))
                Capsule().fill(color).frame(width: max(alto, g.size.width * min(max(parte, 0), 1)))
            }
        }
        .frame(height: alto)
    }
}

struct Panel: View {
    @ObservedObject var m: Modelo
    @State private var claveNueva = ""
    @State private var emuladorPorConfirmar: String?
    // Versión corta o con detalle; se recuerda entre aperturas.
    @AppStorage("detalle") private var detalle = false
    // Disco: lista abierta o cerrada (se recuerda), lo que espera un «sí» y los grupos que se ven enteros.
    @AppStorage("discoAbierto") private var discoAbierto = false
    @State private var porConfirmar: (marca: String, ids: [String], cuando: Double)? = nil
    @State private var gruposEnteros: Set<String> = []

    var color: Color {
        if !m.instalado || !m.encendido || m.pausa != nil { return .gray }
        if m.datos?.error_config != nil { return .orange }
        if m.memoria.nivel >= 4 { return .red }
        return m.presion ? .orange : .green
    }

    var estado: String {
        if !m.instalado { return "Sin instalar" }
        if m.datos?.error_config != nil { return "Revisa los ajustes" }
        if !m.encendido { return "Apagado" }
        if let pausa = m.pausa { return "En pausa hasta las \(hora(pausa))" }
        if m.memoria.nivel >= 4 { return "Memoria al límite" }
        return m.presion ? "Memoria justa" : "Todo bien"
    }

    var explicacion: String {
        if !m.instalado { return "Todavía no vigila: falta instalar su servicio." }
        if !m.encendido { return "El vigilante está apagado: no cerrará nada hasta que lo enciendas." }
        if m.pausa != nil { return "En pausa: mira la memoria, pero no cierra nada." }
        if m.presion {
            let extra = m.memoria.swapMB > 1000 ? " Parte ya está en el disco, y eso vuelve lenta la Mac." : ""
            let ayuda = m.datos?.error_config == nil ? " Estoy atento para cerrar lo que no uses." : ""
            return "Queda poca memoria." + ayuda + extra
        }
        return "Hay memoria de sobra. No hace falta cerrar nada."
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            cabecera
            if let error = m.datos?.error_config {
                Tarjeta {
                    let detalle = error.trimmingCharacters(in: .whitespacesAndNewlines)
                    Text("Tu config.json tiene un error: \(detalle)\(detalle.hasSuffix(".") ? "" : ".") Aligera no hace nada automático hasta que lo arregles.")
                        .font(.callout).fixedSize(horizontal: false, vertical: true)
                    Button("Abrir config.json", action: abrirAjustes).controlSize(.small)
                }
            }
            if let aviso = m.avisoAjuste {
                Text(aviso).font(.callout).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            memoria
            if !m.instalado || m.instalando {
                tarjetaBienvenida
                pie
            } else {
                contenido
            }
        }
        .padding(14)
        .frame(width: 372)
    }

    var tarjetaBienvenida: some View {
        Tarjeta(titulo: "Primer paso") {
            Text("Aligera vigila la memoria cada minuto, aunque cierres este panel. Para eso instala un pequeño servicio en tu usuario. No pide contraseña.")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            Text("Cierra simuladores, emuladores y ayudantes de Codex sin uso. Cuando falta memoria, también cierra ayudantes de compilación y apps que llevas rato sin usar. Si hay cambios sin guardar, la app pregunta antes. Todo se decide en tu Mac.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let aviso = m.avisoInstalacion {
                Text(aviso).font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 8) {
                Button { m.instalar() } label: {
                    Label(m.instalando ? "Instalando…" : "Instalar", systemImage: "arrow.down.circle")
                }
                .buttonStyle(.borderedProminent)
                .focusable(false)            // solo con un clic: una tecla suelta no debe instalar nada
                .disabled(m.instalando)
                if m.instalando { ProgressView().controlSize(.small) }
                if m.faltaPython {
                    Button("Instalar herramientas de Apple") { correr("/usr/bin/xcode-select", ["--install"]) }
                }
            }
        }
    }

    var tarjetaVersion: some View {
        Tarjeta {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Image(systemName: "arrow.up.circle.fill").foregroundStyle(Color.accentColor)
                Text("Hay una versión nueva: \(m.versionNueva ?? "")").font(.callout.weight(.semibold))
                Spacer()
                Text("tienes \(versionActual)").font(.caption).foregroundStyle(.secondary)
            }
            HStack(spacing: 8) {
                Button("Descargar") { NSWorkspace.shared.open(m.paginaNueva) }
                    .buttonStyle(.borderedProminent)
                    .focusable(false)
                Button("Ahora no") { m.descartarVersion() }
                    .focusable(false)
            }
            .controlSize(.small)
            Text("Se abre la página de la versión en GitHub. Aligera no descarga nada por su cuenta.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    var contenido: some View {
        VStack(alignment: .leading, spacing: 10) {
            if m.hayVersionNueva { tarjetaVersion }
            botones
            if let trabajando = m.trabajando {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(trabajando).font(.callout).foregroundStyle(.secondary)
                }
                .padding(.horizontal, 4)
            }
            if let r = m.resultado { tarjetaResultado(r) }
            TarjetaMedidores(medidores: m.medidores, memoria: m.memoria, detalle: detalle)
            if let datos = m.datos, !datos.ocupan.isEmpty { tarjetaOcupan(datos.ocupan, todas: detalle) }
            if m.hayAnalisisDeDisco { tarjetaDisco }
            if detalle { tarjetaAutomatico }
            if m.pidiendoClave || (detalle && (m.datos?.mejora ?? false)) {
                tarjetaClaude
            } else if detalle && m.hayClave && m.datos?.mejora == false {
                tarjetaClaveSobrante
            }
            // Con el cuadro de la clave abierto se oculta «Lo último», para que el panel no crezca de más.
            if !m.pidiendoClave, let datos = m.datos, !datos.hechos.isEmpty {
                tarjetaHechos(datos.hechos, cuantos: detalle ? 3 : 1)
            }
            botonDetalle
            if let aviso = m.avisoVersion {
                HStack(spacing: 6) {
                    if m.buscandoVersion { ProgressView().controlSize(.mini) }
                    Text(aviso).font(.caption).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity)
            }
            pie
        }
    }

    var cabecera: some View {
        HStack(spacing: 8) {
            Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 34, height: 34)
            VStack(alignment: .leading, spacing: 0) {
                Text("Aligera").font(.system(size: 16, weight: .bold, design: .rounded))
                Text("Vigilante de RAM").font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Text(estado)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(color)
                .padding(.horizontal, 9).padding(.vertical, 4)
                .background(Capsule().fill(color.opacity(0.16)))
        }
    }

    var memoria: some View {
        let mem = m.memoria
        return Tarjeta {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(tamano(mem.usadaMB)).font(.system(size: 30, weight: .bold, design: .rounded))
                Text("usados de \(Int((mem.totalMB / 1024).rounded())) GB").font(.callout).foregroundStyle(.secondary)
                Spacer()
                Text("\(mem.usadaPct) %").font(.system(size: 15, weight: .semibold, design: .rounded)).foregroundStyle(color)
            }
            // Barra por partes, como el Monitor de Actividad: apps, fija y comprimida.
            GeometryReader { g in
                let ancho = g.size.width
                let parte = { (mb: Double) in max(0, ancho * mb / max(mem.totalMB, 1)) }
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.primary.opacity(0.10))
                    HStack(spacing: 1) {
                        Rectangle().fill(Color.blue).frame(width: parte(mem.appMB))
                        Rectangle().fill(Color.orange).frame(width: parte(mem.fijaMB))
                        Rectangle().fill(Color.yellow).frame(width: parte(mem.comprimidaMB))
                    }
                    .clipShape(Capsule())
                }
            }
            .frame(height: 10)
            if detalle {
                HStack(spacing: 10) {
                    leyenda(.blue, "Apps", mem.appMB)
                    leyenda(.orange, "Sistema", mem.fijaMB)
                    leyenda(.yellow, "Comprimida", mem.comprimidaMB)
                }
                Text("Libre de verdad: \(tamano(mem.disponibleMB))  ·  Caché de archivos: \(tamano(mem.cacheMB))")
                    .font(.caption).foregroundStyle(.secondary)
                swapFila(mem)
            } else {
                resumenCorto(mem)
            }
            Text(explicacion).font(.callout).fixedSize(horizontal: false, vertical: true)
        }
        .help("Las mismas cifras que el Monitor de Actividad, pestaña Memoria.")
    }

    func colorDelSwap(_ mem: Memoria) -> Color {
        mem.swapMB > 4096 ? .red : (mem.swapMB > 1024 ? .orange : .green)
    }

    /// Versión corta: lo libre y el swap en una sola línea.
    func resumenCorto(_ mem: Memoria) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 5) {
            Text("Libre \(tamano(mem.disponibleMB))").font(.caption).foregroundStyle(.secondary)
            Spacer()
            Image(systemName: "internaldrive").font(.caption).foregroundStyle(colorDelSwap(mem))
            Text("Swap usado").font(.caption).foregroundStyle(.secondary)
            Text(tamano(mem.swapMB)).font(.system(size: 12.5, weight: .semibold, design: .rounded))
                .foregroundStyle(colorDelSwap(mem))
            if mem.swapTotalMB > 0 {
                Text("de \(tamano(mem.swapTotalMB))").font(.caption).foregroundStyle(.secondary)
            }
        }
        .help("Swap: memoria que macOS pasó al disco porque no cabía en la RAM. Mientras más, más lenta la Mac.")
    }

    /// «Swap usado», como en el Monitor de Actividad: lo que macOS pasó al disco.
    func swapFila(_ mem: Memoria) -> some View {
        let colorSwap = colorDelSwap(mem)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Image(systemName: "internaldrive").foregroundStyle(colorSwap)
                Text("Swap usado").font(.callout.weight(.semibold))
                Spacer()
                Text(tamano(mem.swapMB)).font(.system(size: 15, weight: .semibold, design: .rounded))
                    .foregroundStyle(colorSwap)
                if mem.swapTotalMB > 0 {
                    Text("de \(tamano(mem.swapTotalMB))").font(.caption).foregroundStyle(.secondary)
                }
            }
            if mem.swapTotalMB > 0 {
                GeometryReader { g in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Color.primary.opacity(0.10))
                        Capsule().fill(colorSwap)
                            .frame(width: g.size.width * min(1, mem.swapMB / mem.swapTotalMB))
                    }
                }
                .frame(height: 6)
            }
            Text(mem.swapMB < 1 ? "Nada en el disco: todo cabe en la RAM."
                 : "Memoria que macOS pasó al disco porque no cabía en la RAM. Mientras más, más lenta la Mac.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(.top, 2)
        .help("Lo mismo que «Swap usado» en el Monitor de Actividad. macOS crea y agranda el archivo de swap según lo necesite.")
    }

    func leyenda(_ color: Color, _ nombre: String, _ mb: Double) -> some View {
        HStack(spacing: 4) {
            Circle().fill(color).frame(width: 7, height: 7)
            Text("\(nombre) \(tamano(mb))").font(.caption).foregroundStyle(.secondary).lineLimit(1)
        }
    }

    var botones: some View {
        HStack(spacing: 8) {
            Button { m.liberar(simular: false) } label: {
                Label("Liberar ahora", systemImage: "sparkles").frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .disabled(m.trabajando != nil)
            .help("Cierra ayudantes de compilación y de Codex, simuladores y emuladores sin uso, y la app que llevas rato sin usar.")

            Button("Ver antes") { m.liberar(simular: true) }
            .fixedSize()
            .disabled(m.trabajando != nil)
            .help("Muestra qué cerraría, sin cerrar nada.")

            if m.pausa != nil {
                Button("Reanudar") { m.reanudar() }.fixedSize()
            } else {
                Menu {
                    Button("30 minutos") { m.pausar(30) }
                    Button("1 hora") { m.pausar(60) }
                    Button("2 horas") { m.pausar(120) }
                    Button("8 horas") { m.pausar(480) }
                } label: { Text("Pausar") }
                .fixedSize()
                .disabled(!m.encendido)
            }
        }
        .controlSize(.large)
    }

    func tarjetaResultado(_ r: Resultado) -> some View {
        Tarjeta {
            HStack {
                Text(m.tituloResultado).font(.system(size: 13, weight: .semibold))
                Spacer()
                Button { m.resultado = nil } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help("Ocultar")
            }
            ForEach(r.lineas) { linea in
                HStack(alignment: .firstTextBaseline, spacing: 7) {
                    Image(systemName: simbolo(linea.tipo)).foregroundStyle(colorDe(linea.tipo)).frame(width: 16)
                    Text(linea.texto).font(.callout).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    func simbolo(_ tipo: String) -> String {
        switch tipo {
        case "ok": return "checkmark.circle.fill"
        case "aviso": return "exclamationmark.triangle.fill"
        case "error": return "xmark.octagon.fill"
        case "claude": return "bubble.left.fill"
        default: return "info.circle.fill"
        }
    }

    func colorDe(_ tipo: String) -> Color {
        switch tipo {
        case "ok": return .green
        case "aviso": return .orange
        case "error": return .red
        case "claude": return .purple
        default: return .secondary
        }
    }

    func tarjetaOcupan(_ filas: [Ocupa], todas: Bool) -> some View {
        let mayor = max(filas.map(\.pct).max() ?? 1, 1)
        let vistas = todas ? filas : Array(filas.prefix(3)) + filas.dropFirst(3).filter { $0.cerrar != nil }
        return Tarjeta(titulo: "Quién carga más la memoria") {
            ForEach(vistas) { fila in
                VStack(alignment: .leading, spacing: 3) {
                    let pct = Text(fila.pct < 1 ? "<1 %" : "\(Int(fila.pct)) %")
                        .font(.system(size: 12, design: .rounded)).monospacedDigit()
                    let nombre = Text(fila.nombre).font(.system(size: 12.5, weight: .medium)).lineLimit(1)
                        .truncationMode(.middle)   // el final distingue a dos emuladores
                    let nota = Text(fila.nota).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    // Si la nota no cabe al lado del nombre, pasa a la línea de abajo.
                    HStack(spacing: 6) {
                        ViewThatFits(in: .horizontal) {
                            HStack(alignment: .firstTextBaseline, spacing: 6) {
                                nombre.fixedSize(); nota.fixedSize(); Spacer(minLength: 4); pct
                            }
                            VStack(alignment: .leading, spacing: 1) {
                                HStack(alignment: .firstTextBaseline, spacing: 6) { nombre; Spacer(minLength: 4); pct }
                                nota
                            }
                        }
                        if let id = fila.cerrar, emuladorPorConfirmar != id {
                            Button("Cerrar") { emuladorPorConfirmar = id }
                                .controlSize(.small).fixedSize()
                                .disabled(m.trabajando != nil)
                        }
                    }
                    Barra(parte: fila.pct / mayor,
                          color: fila.nota.contains("sin usar") ? .orange : Color.accentColor.opacity(0.75), alto: 4)
                    if todas, let detalle = fila.detalle {
                        Text(detalle).font(.caption2).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let id = fila.cerrar, emuladorPorConfirmar == id {
                        Text("¿Cerrar \(fila.nombre)? Lo que esté haciendo dentro se pierde. Claude y tus proyectos siguen abiertos.")
                            .font(.callout).fixedSize(horizontal: false, vertical: true)
                        HStack {
                            Button("Cerrar", role: .destructive) {
                                emuladorPorConfirmar = nil
                                m.cerrarEmulador(id)
                            }
                            .disabled(m.trabajando != nil)
                            Button("Cancelar") { emuladorPorConfirmar = nil }
                        }
                        .controlSize(.small)
                    }
                }
                .help("Pide \(tamano(fila.mb)) (la columna Memoria del Monitor de Actividad, sumando sus procesos).")
            }
            if todas {
                Text("Parte de toda la memoria que piden los programas abiertos. No va en GB porque la Mac comprime esa memoria y manda parte al disco.")
                    .font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else if filas.count > vistas.count {
                Text("y \(filas.count - vistas.count) más").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    // ------------------------------------------------------------------ disco
    // Pedido del usuario el 2026-12-11: una sección que analice el disco, diga qué es cada cosa
    // y separe lo que Aligera puede borrar sola de lo que recomienda borrar pero decide el usuario.
    // El panel solo muestra y pide; quien analiza y borra es `vigilante.py disco …` (disco.py).

    var discoOcupado: Bool { m.avanceDisco != nil || m.aplicandoDisco != nil }

    var tarjetaDisco: some View {
        let lleno = m.espacio.total > 0 ? 1 - m.espacio.libre / m.espacio.total : 0
        return Tarjeta(titulo: "Disco") {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(tamanoDisco(m.espacio.libre))
                    .font(.system(size: 17, weight: .semibold, design: .rounded)).monospacedDigit()
                Text("libres de \(tamanoDisco(m.espacio.total))").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button(m.informeDisco == nil ? "Analizar" : "Analizar de nuevo") { porConfirmar = nil; m.analizarDisco() }
                    .controlSize(.small)
                    .disabled(discoOcupado)
                    .help("Mira qué ocupa el disco y qué se puede borrar. Solo mira: no borra nada. Tarda unos minutos.")
            }
            Barra(parte: lleno, color: lleno > 0.92 ? .red : (lleno > 0.85 ? .orange : Color.accentColor.opacity(0.75)), alto: 5)
            Button { (NSApp.delegate as? Icono)?.abrirDisco() } label: {
                Label("Abrir la ventana de Disco", systemImage: "macwindow").frame(maxWidth: .infinity)
            }
            .help("Todo lo del disco, en grande: qué ocupa, qué se puede borrar, lo que ya se hizo y los ajustes.")
            if let avance = m.avanceDisco {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(avance).font(.caption).foregroundStyle(.secondary)
                }
            } else if let informe = m.informeDisco {
                if let r = m.resultadoDisco { resultadoDeDisco(r) }
                resumenDeDisco(informe)
                if discoAbierto { detalleDeDisco(informe) }
            } else {
                if let r = m.resultadoDisco { resultadoDeDisco(r) }
                Text("Analiza el disco para ver qué ocupa espacio, qué es cada cosa y qué se puede borrar. El análisis solo mira; no borra nada.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    func resumenDeDisco(_ informe: InformeDeDisco) -> some View {
        return Button { discoAbierto.toggle() } label: {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(fraseDeDisco(informe))
                        .font(.system(size: 12.5)).multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                    Text("Analizado \(hace(Date(timeIntervalSince1970: informe.cuando)))").font(.caption2).foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                Image(systemName: discoAbierto ? "chevron.up" : "chevron.down")
                    .font(.system(size: 9, weight: .bold)).foregroundStyle(Color.accentColor)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(discoAbierto ? "Ocultar la lista." : "Ver qué es cada cosa y qué se puede borrar.")
    }

    func detalleDeDisco(_ informe: InformeDeDisco) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            areasDeDisco(informe)
            grupoDeDisco("sola", "Aligera puede limpiarlo sola", "Se vuelve a crear solo: no pierdes nada.", informe)
            grupoDeDisco("contigo", "Te recomiendo borrarlo; decides tú", "Cada cosa pide tu sí. Lo que no se vuelve a crear va a la Papelera.", informe)
            grupoDeDisco("cuidado", "Ocupa, pero no lo borres todavía", "Borrarlo perdería algo; aquí dice qué falta.", informe)
            grupoDeDisco("activo", "En uso; mejor no tocarlo", "Se usó hace poco. Está aquí para que sepas qué ocupa.", informe)
        }
    }

    func grupoDeDisco(_ clase: String, _ titulo: String, _ nota: String, _ informe: InformeDeDisco) -> some View {
        let lista = informe.hallazgos.filter { $0.clase == clase }
        let enteros = gruposEnteros.contains(clase)
        let vistos = enteros ? lista : Array(lista.prefix(3))
        let total = lista.reduce(0) { $0 + $1.tam_mb }
        return Group {
            if !lista.isEmpty {
                VStack(alignment: .leading, spacing: 7) {
                    Divider()
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(titulo).font(.system(size: 12, weight: .semibold))
                            Text(nota).font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 4)
                        Text(tamanoDisco(total)).font(.system(size: 12, weight: .semibold, design: .rounded)).monospacedDigit()
                    }
                    if clase == "sola" { botonLimpiarLoSeguro(lista.map(\.id), cuando: informe.cuando) }
                    ForEach(vistos) { h in filaDeDisco(h, cuando: informe.cuando) }
                    if lista.count > 3 {
                        Button(enteros ? "Ver menos" : "Ver las \(lista.count)") {
                            if enteros { gruposEnteros.remove(clase) } else { gruposEnteros.insert(clase) }
                        }
                        .buttonStyle(.plain).font(.caption).foregroundStyle(Color.accentColor)
                    }
                }
            }
        }
    }

    func botonLimpiarLoSeguro(_ ids: [String], cuando: Double) -> some View {
        HStack(spacing: 6) {
            if let pedido = porConfirmar, pedido.marca == "seguro", pedido.cuando == cuando, pedido.ids == ids {
                Text(ids.count == 1 ? "¿La borro?" : "¿Borro las \(ids.count)?").font(.caption)
                Button("Sí, limpiar") { porConfirmar = nil; m.aplicarDisco(pedido.ids, marca: pedido.marca, cuando: pedido.cuando) }
                    .controlSize(.small).buttonStyle(.borderedProminent)
                Button("No") { porConfirmar = nil }.controlSize(.small)
            } else if m.aplicandoDisco == "seguro" {
                ProgressView().controlSize(.small)
                Text("Limpiando…").font(.caption).foregroundStyle(.secondary)
            } else {
                Button { porConfirmar = ("seguro", ids, cuando) } label: { Label("Limpiar lo seguro", systemImage: "sparkles") }
                    .controlSize(.small).disabled(discoOcupado)
                    .help("Borra solo lo de esta lista: compilaciones y símbolos viejos que Xcode vuelve a crear.")
            }
            Spacer()
        }
    }

    func filaDeDisco(_ h: Hallazgo, cuando: Double) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(h.titulo).font(.system(size: 12.5, weight: .medium)).lineLimit(2)
                    .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Text(tamanoDisco(h.tam_mb)).font(.system(size: 12, design: .rounded)).monospacedDigit()
            }
            if !h.detalle.isEmpty {
                Text(h.detalle).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(h.que_es).font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !h.consejo.isEmpty {
                Text(h.consejo).font(.caption)
                    .foregroundStyle(h.clase == "cuidado" ? Color.orange : Color.primary.opacity(0.85))
                    .fixedSize(horizontal: false, vertical: true)
            }
            if h.clase != "sola" { botonesDeFila(h, cuando: cuando) }
        }
        .help(h.ruta)
    }

    func botonesDeFila(_ h: Hallazgo, cuando: Double) -> some View {
        HStack(spacing: 6) {
            if let pedido = porConfirmar, pedido.marca == h.id, pedido.cuando == cuando {
                Text(h.accion == "papelera" ? "¿A la Papelera?" : "¿Borrar del todo?").font(.caption)
                Button("Sí") { porConfirmar = nil; m.aplicarDisco(pedido.ids, marca: h.id, cuando: pedido.cuando) }
                    .controlSize(.small).buttonStyle(.borderedProminent)
                Button("No") { porConfirmar = nil }.controlSize(.small)
            } else if m.aplicandoDisco == h.id {
                ProgressView().controlSize(.small)
                Text("Un momento…").font(.caption).foregroundStyle(.secondary)
            } else {
                if h.clase == "contigo", let accion = h.accion {
                    Button(accion == "papelera" ? "A la Papelera…" : "Borrar…") { porConfirmar = (h.id, [h.id], cuando) }
                        .controlSize(.small).disabled(discoOcupado)
                }
                if !h.ruta.isEmpty {
                    Button("Mostrar en el Finder") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: h.ruta)])
                    }
                    .controlSize(.small)
                }
            }
            Spacer()
        }
        .padding(.top, 1)
    }

    func areasDeDisco(_ informe: InformeDeDisco) -> some View {
        let zonas = m.zonasDeDisco
        let mayor = max(zonas.map(\.tam_mb).max() ?? 1, 1)
        return VStack(alignment: .leading, spacing: 7) {
            Divider()
            Text("Qué ocupa el disco").font(.system(size: 12, weight: .semibold))
            ForEach(zonas) { area in
                VStack(alignment: .leading, spacing: 2) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(area.nombre).font(.system(size: 12.5, weight: .medium))
                        Spacer(minLength: 4)
                        Text(tamanoDisco(area.tam_mb)).font(.system(size: 12, design: .rounded)).monospacedDigit()
                    }
                    Barra(parte: area.tam_mb / mayor, color: Color.accentColor.opacity(0.6), alto: 4)
                    Text(area.que_es).font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    if let detalle = area.detalle, !detalle.isEmpty {
                        Text(detalle).font(.caption).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
    }

    func resultadoDeDisco(_ r: ResultadoDeDisco) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(r.liberado_mb > 0 ? "Liberé \(tamanoDisco(r.liberado_mb))"
                     : (r.papelera_mb > 0 ? "A la Papelera: \(tamanoDisco(r.papelera_mb))" : "Disco"))
                    .font(.system(size: 12.5, weight: .semibold))
                Spacer()
                Button { m.resultadoDisco = nil } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help("Ocultar")
            }
            ForEach(r.lineas) { linea in
                HStack(alignment: .firstTextBaseline, spacing: 7) {
                    Image(systemName: simbolo(linea.tipo)).foregroundStyle(colorDe(linea.tipo)).frame(width: 16)
                    Text(linea.texto).font(.caption).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color.primary.opacity(0.06)))
    }

    var botonDetalle: some View {
        Button { detalle.toggle() } label: {
            HStack(spacing: 4) {
                Text(detalle ? "Menos detalle" : "Más detalle")
                Image(systemName: detalle ? "chevron.up" : "chevron.down").font(.system(size: 9, weight: .bold))
            }
            .font(.system(size: 12, weight: .medium))
            .frame(maxWidth: .infinity)
            .padding(.vertical, 3)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(Color.accentColor)
        .help(detalle ? "Volver a la versión corta." : "Ver el desglose de la memoria, el swap, los ventiladores y la batería, toda la lista, lo automático y lo último que hizo.")
    }

    var tarjetaAutomatico: some View {
        Tarjeta(titulo: "Automático") {
            Toggle(isOn: Binding(get: { m.cierre }, set: { m.cambiar("cierre", $0) })) {
                VStack(alignment: .leading, spacing: 1) {
                    Text("Cerrar apps que no estás usando").font(.system(size: 12.5))
                    Text(m.cierre
                         ? "Si falta memoria y pasas una hora en la Mac sin abrirlas. Con cambios sin guardar, la app pregunta antes. Los navegadores y el correo, nunca."
                         : "Solo te avisa y tú decides.")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .disabled(m.guardandoInterruptor)
            if m.datos?.emulador != nil {
                Toggle(isOn: Binding(get: { m.emulador }, set: { m.cambiar("emulador", $0) })) {
                    Text("Cerrar emuladores de Android sin uso").font(.system(size: 12.5))
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .disabled(m.guardandoInterruptor)
            }
            if m.datos?.codex != nil {
                Toggle(isOn: Binding(get: { m.codex }, set: { m.cambiar("codex", $0) })) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Cerrar ayudantes de Codex sin uso").font(.system(size: 12.5))
                        Text(m.codex
                             ? "Los que Claude Code deja abiertos. Tras 30 min sin nadie conectado; con poca memoria, antes. Se abren solos si hacen falta."
                             : "Se quedan abiertos hasta que reinicies la Mac.")
                            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .disabled(m.guardandoInterruptor)
            }
            Toggle(isOn: Binding(get: { m.simuladores }, set: { m.cambiar("simuladores", $0) })) {
                VStack(alignment: .leading, spacing: 1) {
                    Text("Apagar simuladores sin uso").font(.system(size: 12.5))
                    Text(m.simuladores
                         ? "Tras \(m.minutosSimuladores) min sin pruebas ni actividad, aunque sobre memoria. Con poca memoria, antes."
                         : "Solo los apaga cuando falta memoria.")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .disabled(m.guardandoInterruptor)
            if m.hayDisco {
                Toggle(isOn: Binding(get: { m.disco }, set: { m.cambiar("disco", $0) })) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Limpiar el disco de los simuladores apagados").font(.system(size: 12.5))
                        Text(m.disco
                             ? "Borra los fondos de pantalla y registros que acumulan (pueden ser decenas de GB). Tus apps y sus datos quedan igual."
                             : "No limpia el disco de los simuladores.")
                            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .disabled(m.guardandoInterruptor)
            }
        }
        .toggleStyle(.switch)
        .controlSize(.small)
    }

    /// Quien guardó su clave en una versión anterior: ya no se usa para nada.
    var tarjetaClaveSobrante: some View {
        Tarjeta(titulo: "Clave de Claude") {
            HStack(spacing: 8) {
                Text("Ya no hace falta: Aligera decide sola. Tu clave sigue guardada, pero no la usa.")
                    .font(.system(size: 12.5)).fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Button("Borrarla", role: .destructive) { m.borrarClave() }.controlSize(.small)
            }
        }
    }

    var tarjetaClaude: some View {
        Tarjeta(titulo: "Mejorar las reglas") {
            Toggle(isOn: Binding(get: { m.consulta }, set: { m.cambiar("claude", $0) })) {
                VStack(alignment: .leading, spacing: 1) {
                    Text("Comparar las reglas con Claude").font(.system(size: 12.5))
                    Text("En los casos dudosos anota qué haría Claude. No cierra nada: deciden las reglas.")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .disabled(m.guardandoInterruptor || !m.hayClave)
            Divider()
            HStack(spacing: 6) {
                Image(systemName: m.hayClave ? "key.fill" : "key")
                    .foregroundStyle(m.hayClave ? Color.green : Color.orange)
                Text(m.hayClave ? "Clave de API guardada" : "Falta tu clave de API")
                    .font(.system(size: 12.5))
                Spacer()
                if !m.pidiendoClave {
                    Button(m.hayClave ? "Cambiar" : "Poner clave") { claveNueva = ""; m.avisoClave = nil; m.pidiendoClave = true }
                        .controlSize(.small)
                }
            }
            if m.pidiendoClave {
                SecureField("Pega aquí tu clave (sk-ant-…)", text: $claveNueva)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { m.guardar(clave: claveNueva); claveNueva = "" }
                HStack(spacing: 8) {
                    Button("Guardar") { m.guardar(clave: claveNueva); claveNueva = "" }
                        .buttonStyle(.borderedProminent)
                        .disabled(claveNueva.trimmingCharacters(in: .whitespaces).isEmpty)
                    Button("Cancelar") { claveNueva = ""; m.pidiendoClave = false }
                    Spacer()
                    if m.hayClave {
                        Button("Borrar la guardada", role: .destructive) { m.borrarClave(); m.pidiendoClave = false }
                    }
                }
                .controlSize(.small)
                Text("Se guarda solo en esta Mac, en un archivo que solo tu usuario puede leer.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Button("¿No tienes clave? Créala en platform.claude.com") {
                    if let url = URL(string: "https://platform.claude.com/settings/keys") { NSWorkspace.shared.open(url) }
                }
                .buttonStyle(.link).font(.caption)
            }
            if let aviso = m.avisoClave {
                Text(aviso).font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
        }
        .toggleStyle(.switch)
        .controlSize(.small)
    }

    func tarjetaHechos(_ hechos: [Hecho], cuantos: Int) -> some View {
        Tarjeta(titulo: "Lo último") {
            ForEach(hechos.prefix(cuantos)) { h in
                HStack(alignment: .firstTextBaseline, spacing: 7) {
                    Image(systemName: h.origen == "claude" ? "bubble.left.fill"
                          : (h.origen == "regla" ? "bolt.fill" : (h.origen == "disco" ? "internaldrive.fill" : "circle.fill")))
                        .font(.system(size: h.origen.isEmpty ? 5 : 10))
                        .foregroundStyle(h.origen == "claude" ? Color.purple
                                         : (h.origen == "regla" ? Color.green : (h.origen == "disco" ? Color.blue : Color.secondary)))
                        .frame(width: 14)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(h.texto).font(.system(size: 12)).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                        Text(hace(Date(timeIntervalSince1970: h.cuando))).font(.caption2).foregroundStyle(.secondary)
                    }
                }
                .help(h.texto)
            }
        }
    }

    func abrirAjustes() {
        correr("/usr/bin/open", ["-t", rutaAjustes.path])
    }

    var pie: some View {
        HStack(spacing: 6) {
            if m.encendido, m.pausa == nil, let fecha = m.ultimaRevision {
                Text("Revisó \(hace(fecha)). Mira la memoria cada minuto.").font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Menu {
                Toggle("Mostrar notificaciones", isOn: Binding(get: { m.avisos }, set: { m.cambiar("avisos", $0) }))
                    .disabled(m.guardandoInterruptor)
                Divider()
                Button("Buscar versiones nuevas ahora") { m.buscarVersion(manual: true) }
                Toggle("Buscar versiones nuevas cada mes", isOn: Binding(get: { m.buscarCadaMes }, set: { m.buscarCadaMes = $0 }))
                Divider()
                Button("Ver todo lo que ha hecho") { correr("/usr/bin/open", ["-t", rutaRegistro.path]) }
                Button("Ajustes avanzados…", action: abrirAjustes)
                Divider()
                Button(m.encendido ? "Apagar el vigilante" : "Encender el vigilante") { m.cambiarServicio() }
                Button("Salir de Aligera (el vigilante sigue)") { NSApp.terminate(nil) }
            } label: { Image(systemName: "ellipsis.circle") }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .help("Más opciones")
        }
        .padding(.horizontal, 2)
    }
}

// ------------------------------------------------------- panel estable
// El 2026-12-07 el usuario dijo que el panel «se mueve a la derecha y a veces baja».
// Causas: el chip cambiaba de ancho («87 %» → «100 %») y el globo crecía más que la
// pantalla, y macOS lo empujaba. Se probó una ventana propia, pero perdía la
// transición y el cierre con otro clic, que el usuario quiere como en ScreensControl.
// Ahora: globo nativo (animación y cierre de macOS), chip de ancho fijo y alto
// limitado a la pantalla; si el contenido no cabe, se desplaza por dentro.

struct AltoDelPanel: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = max(value, nextValue()) }
}

struct PanelConScroll: View {
    @ObservedObject var m: Modelo
    var alCambiarAlto: (CGFloat) -> Void

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            Panel(m: m)
                .fixedSize(horizontal: false, vertical: true)
                .background(GeometryReader { g in Color.clear.preference(key: AltoDelPanel.self, value: g.size.height) })
        }
        .frame(width: anchoDelPanel)
        .onPreferenceChange(AltoDelPanel.self) { alto in DispatchQueue.main.async { alCambiarAlto(alto) } }
    }
}

let anchoDelPanel: CGFloat = 372

// -------------------------------------------------------------------- icono

final class Icono: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    var item: NSStatusItem!
    var reloj: Timer?
    var relojVersiones: Timer?
    let modelo = Modelo()
    let globo = NSPopover()
    var ventanaDisco: NSWindow?

    func applicationDidFinishLaunching(_ aviso: Notification) {
        // Una sola copia en marcha (las pruebas, con argumentos, pueden abrir otra).
        // Al reiniciar, la copia vieja puede tardar en cerrarse: solo cuentan las que siguen vivas,
        // y se vuelve a mirar al rato para no apagar la nueva por error.
        func hayOtraCopia() -> Bool {
            guard CommandLine.arguments.count == 1, let id = Bundle.main.bundleIdentifier else { return false }
            return NSRunningApplication.runningApplications(withBundleIdentifier: id)
                .contains { $0 != NSRunningApplication.current && !$0.isTerminated }
        }
        if hayOtraCopia() {
            Thread.sleep(forTimeInterval: 2)
            if hayOtraCopia() { exit(0) }
        }
        ponerMenuDeEdicion()
        item = NSStatusBar.system.statusItem(withLength: anchoDelChip())
        item.button?.target = self
        item.button?.action = #selector(alternar as () -> Void)

        let anfitrion = NSHostingController(rootView: PanelConScroll(m: modelo) { [weak self] alto in self?.ajustarAlto(alto) })
        anfitrion.sizingOptions = []          // el tamaño lo pone ajustarAlto, no el contenido
        globo.contentViewController = anfitrion
        globo.contentSize = NSSize(width: anchoDelPanel, height: 560)
        globo.behavior = .transient            // un clic fuera, Esc u otro clic en el chip lo cierran
        globo.animates = true
        globo.delegate = self

        modelo.medidores.alMedir = { [weak self] in self?.ponerAyudaDelChip() }
        refrescar()
        ponerReloj(abierto: false)

        // Modos de comprobación (no los usa el icono normal).
        let args = CommandLine.arguments
        if let i = args.firstIndex(of: "--probar-guardado"), i + 1 < args.count {
            exit(guardarClave("texto-de-prueba", en: URL(fileURLWithPath: args[i + 1])) ? 0 : 1)
        }
        if args.count == 1 {
            modelo.actualizarSiHaceFalta()
            vigilarFrentes()
        }
        // Versiones nuevas: se mira al arrancar y cada 6 horas, pero solo pregunta a GitHub una vez al mes.
        if !args.contains("--abrir") { modelo.buscarVersion(manual: false) }
        relojVersiones = Timer.scheduledTimer(withTimeInterval: 6 * 3600, repeats: true) { [weak self] _ in
            self?.modelo.buscarVersion(manual: false)
        }
        if args.contains("--buscar-version") {   // solo para pruebas
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.modelo.buscarVersion(manual: true) }
        }
        if !modelo.instalado && !args.contains("--abrir") {   // primera vez: enseña el botón «Instalar»
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { if !self.globo.isShown { self.alternar() } }
        }
        if args.contains("--abrir") {            // abre el panel al arrancar
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                if args.contains("--clave") { self.modelo.pidiendoClave = true }
                self.alternar(activar: false)   // sin quitarle el teclado a la app que se esté usando
                if args.contains("--simulacro") { self.modelo.liberar(simular: true) }
            }
        }
        if let i = args.firstIndex(of: "--foto"), i + 1 < args.count {   // solo para pruebas: el panel entero, a un PNG
            modelo.cargar()
            ponerReloj(abierto: true)
            let espera = args.firstIndex(of: "--espera").flatMap { $0 + 1 < args.count ? Double(args[$0 + 1]) : nil } ?? 6
            DispatchQueue.main.asyncAfter(deadline: .now() + espera) {
                let vista = NSHostingView(rootView: Panel(m: self.modelo).frame(width: anchoDelPanel)
                    .fixedSize(horizontal: false, vertical: true)
                    .background(Color(nsColor: .windowBackgroundColor)))
                let ventana = NSWindow(contentRect: NSRect(origin: .zero, size: vista.fittingSize),
                                       styleMask: [.borderless], backing: .buffered, defer: false)
                ventana.backgroundColor = .windowBackgroundColor
                ventana.contentView = vista
                vista.layoutSubtreeIfNeeded()
                if let imagen = vista.bitmapImageRepForCachingDisplay(in: vista.bounds) {
                    vista.cacheDisplay(in: vista.bounds, to: imagen)
                    try? imagen.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: args[i + 1]))
                }
                exit(0)
            }
        }
        if let i = args.firstIndex(of: "--guion"), i + 1 < args.count {   // solo para pruebas: maneja la ventana «Disco»
            seguirGuion(args[i + 1])
        }
    }

    /// Con el panel abierto las cifras se mueven cada 2 segundos; cerrado basta con cada 15.
    func ponerReloj(abierto: Bool) {
        reloj?.invalidate()
        var vuelta = 0
        reloj = Timer.scheduledTimer(withTimeInterval: abierto ? 2 : 15, repeats: true) { [weak self] _ in
            vuelta += 1
            // «Memoria justa» se decide cada 15 s, como siempre: si cambiara cada 2, los botones bailarían.
            self?.refrescar(soloCifras: abierto && vuelta % 7 != 0)
        }
        reloj?.tolerance = abierto ? 0.2 : 5
        if abierto { refrescar() }
    }

    func popoverWillShow(_ notification: Notification) { ponerReloj(abierto: true) }
    func popoverDidClose(_ notification: Notification) {
        ponerReloj(abierto: false)
        modelo.medidores.panelCerrado()
    }

    /// El vigilante mira una vez por minuto qué app está delante, y un uso corto se le escapa.
    /// Además, al abrir este panel la app que se estaba usando deja de estar al frente.
    func vigilarFrentes() {
        for aviso in [NSWorkspace.didActivateApplicationNotification, NSWorkspace.didDeactivateApplicationNotification] {
            NSWorkspace.shared.notificationCenter.addObserver(forName: aviso, object: nil, queue: .main) { nota in
                let app = nota.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
                if let bundle = app?.bundleIdentifier { anotarFrente(bundle, en: rutaFrentes) }
            }
        }
    }

    /// Solo para pruebas: la ventana «Disco» fuera de la pantalla, siguiendo un guion de pasos
    /// (`seccion`, `busca`, `carpeta <ruta>`, `pulsa <botón>`, `clic <x> <y>`, `foto <png>`, `espera <s>`, `libre`, `estado`, `arbol`).
    /// Pulsar botones solo vale sobre una copia de prueba: con `--carpeta` y otra carpeta personal.
    func seguirGuion(_ ruta: String) {
        guard let texto = try? String(contentsOfFile: ruta, encoding: .utf8) else { exit(2) }
        let argumentos = CommandLine.arguments
        let deMentira = guionEnCopiaDePrueba(argumentos, entorno: ProcessInfo.processInfo.environment, carpeta: carpeta)
        let alto = argumentos.firstIndex(of: "--alto").flatMap { $0 + 1 < argumentos.count ? Double(argumentos[$0 + 1]) : nil } ?? 720
        let vista = NSHostingView(rootView: VentanaDisco(m: modelo).frame(width: 1040, height: alto))
        let ventana = VentanaDePrueba(contentRect: NSRect(x: -20000, y: -20000, width: 1040, height: alto),
                                      styleMask: [.borderless], backing: .buffered, defer: false)
        ventana.backgroundColor = .windowBackgroundColor
        ventana.contentView = vista
        ventana.makeKeyAndOrderFront(nil)
        var pasos = texto.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty && !$0.hasPrefix("#") }
        var intentos = 0
        func decir(_ algo: String) { FileHandle.standardOutput.write(Data((algo + "\n").utf8)) }
        func siguiente() {
            guard !pasos.isEmpty else { exit(0) }
            let paso = pasos.removeFirst()
            let partes = paso.split(separator: " ", maxSplits: 1).map(String.init)
            let resto = partes.count > 1 ? partes[1] : ""
            var espera = 0.7
            let m = self.modelo
            switch partes[0] {
            case "espera": espera = Double(resto) ?? 1
            case "libre":          // espera a que termine el análisis o el borrado (hasta 5 minutos)
                if m.discoOcupado && intentos < 600 { intentos += 1; pasos.insert(paso, at: 0); espera = 0.5 } else { intentos = 0 }
            case "foto":
                vista.layoutSubtreeIfNeeded()
                if let imagen = vista.bitmapImageRepForCachingDisplay(in: vista.bounds) {
                    vista.cacheDisplay(in: vista.bounds, to: imagen)
                    try? imagen.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: resto))
                }
            case "seccion": m.seccionDisco = resto
            case "busca": m.busquedaDisco = resto
            case "carpeta":        // lo mismo que hace «Agregar carpeta…» después de elegirla en el selector de macOS
                if !deMentira { decir("carpeta \(resto): REHUSADO (solo sobre una copia de prueba)") }
                else { m.cambiarCarpetaDeDisco("agregar", resto) }
            case "pulsa":
                if !deMentira { decir("pulsa «\(resto)»: REHUSADO (solo sobre una copia de prueba)") }
                else if let nodo = nodoAccesible(vista, resto) { decir("pulsa «\(resto)»: \(nodo.accessibilityPerformPress() ? "hecho" : "NO SE DEJÓ")") }
                else { decir("pulsa «\(resto)»: NO ENCONTRADO") }
            case "clic":           // un clic de ratón de verdad, en puntos desde la esquina de arriba a la izquierda
                let xy = resto.split(separator: " ").compactMap { Double($0) }
                if !deMentira || xy.count != 2 { decir("clic \(resto): REHUSADO (solo sobre una copia de prueba)") }
                else {
                    let punto = NSPoint(x: xy[0], y: Double(vista.bounds.height) - xy[1])
                    for tipo in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                        if let evento = NSEvent.mouseEvent(with: tipo, location: punto, modifierFlags: [],
                                                           timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: ventana.windowNumber,
                                                           context: nil, eventNumber: 0, clickCount: 1, pressure: tipo == .leftMouseDown ? 1 : 0) {
                            ventana.sendEvent(evento)
                        }
                    }
                }
            case "arbol": decir(arbolAccesible(vista).joined(separator: "\n"))
            case "estado":
                decir("estado: sección=\(m.seccionDisco) hallazgos=\(m.hallazgosDeDisco.count) elegidos=\(m.elegidosDisco.count) "
                      + "por-confirmar=\(m.confirmacionDisco?.ids.count ?? 0) ocupado=\(m.discoOcupado) "
                      + "ajustes=\(m.ajustesDisco.map { "\(Int($0.numeros["dias_proyecto"] ?? -1))d,\($0.comprobar_en_linea ? "en-línea" : "sin-línea"),\($0.carpetas.count)carpetas,\($0.cambiado ? "cambiado" : "de-fábrica")" } ?? "-") "
                      + "aviso=\(m.avisoAjustesDisco ?? "-") historial=\(m.historialDisco.count) "
                      + "resultado=\(m.resultadoDisco?.lineas.map { "[\($0.tipo)] \($0.texto)" }.joined(separator: " | ") ?? "-")")
            default: decir("paso desconocido: \(paso)")
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + espera) { siguiente() }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { siguiente() }
    }

    /// La ventana «Disco»: todo lo del disco, en grande. El panel del icono sigue siendo un globo.
    func abrirDisco() {
        if globo.isShown { globo.performClose(nil) }
        if ventanaDisco == nil {
            let ventana = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1040, height: 720),
                                   styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
            ventana.title = "Aligera · Disco"
            ventana.isReleasedWhenClosed = false
            ventana.contentViewController = NSHostingController(rootView: VentanaDisco(m: modelo))
            ventana.setContentSize(NSSize(width: 1040, height: 720))
            ventana.center()
            ventana.setFrameAutosaveName("AligeraDisco")
            ventanaDisco = ventana
        }
        modelo.cargarDisco()
        NSApp.activate(ignoringOtherApps: true)
        ventanaDisco?.makeKeyAndOrderFront(nil)
    }

    /// Si abren la app desde Aplicaciones o Spotlight estando ya en marcha, muestra el panel.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !globo.isShown { alternar() }
        return false
    }

    /// Sin un menú Edición, Cmd+V no pega en los cuadros de texto de una app sin Dock.
    func ponerMenuDeEdicion() {
        let principal = NSMenu()
        let raiz = NSMenuItem()
        principal.addItem(raiz)
        let edicion = NSMenu(title: "Edición")
        edicion.addItem(withTitle: "Cortar", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edicion.addItem(withTitle: "Copiar", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edicion.addItem(withTitle: "Pegar", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edicion.addItem(withTitle: "Seleccionar todo", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        edicion.addItem(withTitle: "Cerrar ventana", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        raiz.submenu = edicion
        NSApp.mainMenu = principal
    }

    @objc func alternar() { alternar(activar: true) }

    func alternar(activar: Bool) {
        guard let boton = item.button else { return }
        if globo.isShown {
            globo.performClose(nil)
            return
        }
        modelo.cargar()
        if !modelo.buscandoVersion { modelo.avisoVersion = nil }
        if activar { NSApp.activate(ignoringOtherApps: true) }
        globo.show(relativeTo: boton.bounds, of: boton, preferredEdge: .minY)
        if activar { globo.contentViewController?.view.window?.makeKey() }
    }

    /// El alto sigue al contenido, pero nunca más que la pantalla: así macOS no tiene que empujar el globo.
    func ajustarAlto(_ alto: CGFloat) {
        let pantalla = (item.button?.window?.screen ?? NSScreen.main)?.visibleFrame.height ?? 800
        let nuevo = min(ceil(alto), pantalla - 40)
        guard nuevo > 0, abs(nuevo - globo.contentSize.height) > 1 else { return }
        globo.contentSize = NSSize(width: anchoDelPanel, height: nuevo)
    }

    /// Ancho fijo del chip, el de «100 %» (más la flecha si hay versión nueva): no cambia con el número.
    func anchoDelChip() -> CGFloat {
        let texto = " 100 %" + (modelo.hayVersionNueva ? " ↑" : "")
        let letra = NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold)
        return ceil((texto as NSString).size(withAttributes: [.font: letra]).width) + 16 + 10
    }

    func refrescar(soloCifras: Bool = false) {
        if soloCifras { modelo.memoria = leerMemoria() } else { modelo.refrescarRapido() }
        modelo.medidores.medir(ram: modelo.memoria.totalMB > 0 ? 100 * modelo.memoria.usadaMB / modelo.memoria.totalMB : nil)
        guard let boton = item.button else { return }
        let ancho = anchoDelChip()
        if abs(item.length - ancho) > 0.5 { item.length = ancho }
        let m = modelo.memoria
        let simbolo = modelo.pausa != nil ? "pause.circle" : (modelo.presion ? "memorychip.fill" : "memorychip")
        let imagen = NSImage(systemSymbolName: simbolo, accessibilityDescription: "Aligera")
        imagen?.isTemplate = true
        boton.image = imagen
        boton.imagePosition = .imageLeading
        boton.attributedTitle = NSAttributedString(
            string: " \(m.usadaPct) %" + (modelo.hayVersionNueva ? " ↑" : ""),
            attributes: [.font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: modelo.presion ? .semibold : .regular)])
        ponerAyudaDelChip()
    }

    /// Al terminar cada medición, para que el procesador y la gráfica sean los de ahora.
    func ponerAyudaDelChip() {
        let m = modelo.memoria, u = modelo.medidores.ultima
        let partes = [u?.cpu.map { "procesador \(porciento($0))" + (u?.cpuGrados.map { " a \(grados($0))" } ?? "") },
                      u?.gpu.map { "gráfica \(porciento($0))" }].compactMap { $0 }
        item.button?.toolTip = "Aligera: \(m.usadaPct) % de memoria usada (\(tamano(m.usadaMB)) de \(Int((m.totalMB / 1024).rounded())) GB) · swap usado \(tamano(m.swapMB))"
            + partes.map { " · " + $0 }.joined()
            + (modelo.presion ? ", memoria justa" : "") + (modelo.pausa != nil ? " (en pausa)" : "")
            + (modelo.hayVersionNueva ? " · hay una versión nueva: \(modelo.versionNueva ?? "")" : "")
    }
}

// ------------------------------------------------------- solo para pruebas

final class VentanaDePrueba: NSWindow {
    override var canBecomeKey: Bool { true }
}

/// El botón, casilla… de una vista que se llama así, buscándolo como lo haría un lector de pantalla.
func nodoAccesible(_ raiz: Any, _ nombre: String, _ nivel: Int = 0) -> NSAccessibilityProtocol? {
    guard nivel < 80, let nodo = raiz as? NSAccessibilityProtocol else { return nil }
    if nodo.accessibilityLabel() == nombre || nodo.accessibilityTitle() == nombre { return nodo }
    for hijo in nodo.accessibilityChildren() ?? [] {
        if let hallado = nodoAccesible(hijo, nombre, nivel + 1) { return hallado }
    }
    return nil
}

func arbolAccesible(_ raiz: Any, _ nivel: Int = 0) -> [String] {
    guard nivel < 80, let nodo = raiz as? NSAccessibilityProtocol else { return [] }
    var lineas: [String] = []
    let nombre = nodo.accessibilityLabel() ?? nodo.accessibilityTitle() ?? ""
    let valor = (nodo.accessibilityValue() as? String) ?? ""
    if !nombre.isEmpty || !valor.isEmpty {
        lineas.append(String(repeating: " ", count: min(nivel, 20)) + "\(nodo.accessibilityRole()?.rawValue ?? "?") «\(nombre)» \(valor.prefix(60))")
    }
    for hijo in nodo.accessibilityChildren() ?? [] { lineas += arbolAccesible(hijo, nivel + 1) }
    return lineas
}

if CommandLine.arguments.contains("--medidores") {   // solo para comprobar: escribe las lecturas y sale
    let lector = LectorDeLaMac()
    for vuelta in 0..<4 {
        let inicio = Date()
        let mem = leerMemoria()
        let m = lector.medir(ram: 100 * mem.usadaMB / max(mem.totalMB, 1))
        print("— lectura \(vuelta + 1), en \(Int(Date().timeIntervalSince(inicio) * 1000)) ms")
        for hijo in Mirror(reflecting: m).children where hijo.label != "cuando" { print("  \(hijo.label ?? "?"): \(hijo.value)") }
        Thread.sleep(forTimeInterval: 2)
    }
    exit(0)
}
let app = NSApplication.shared
let icono = Icono()
app.delegate = icono
app.setActivationPolicy(.accessory)
app.run()
#endif
