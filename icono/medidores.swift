// Medidores de la Mac: procesador, gráfica, RAM, temperatura y lo demás que macOS deja leer.
// (Pedido del usuario el 2026-12-16: «agregarle medidores de temperatura, gráfica, procesador, ram, etc.»)
//
// Todo se lee en esta Mac, sin contraseña y sin programas aparte:
//   - procesador: los contadores del kernel (los mismos del Monitor de Actividad);
//   - gráfica: lo que publica su controlador (IOAccelerator);
//   - temperaturas, ventiladores y consumo: el chip SMC. macOS no tiene una función pública
//     para esto, así que los nombres de los sensores cambian según el chip. Lo que una Mac
//     no informa se queda en `nil` y el panel lo dice o lo esconde: nunca se inventa.
// Solo mira: aquí no se cambia nada (ni siquiera la velocidad de los ventiladores).

import AppKit
import Darwin
import IOKit
import IOKit.ps
import SwiftUI

// -------------------------------------------------------------------- SMC

/// Un valor del SMC, según el tipo que él mismo dice. `nil` si no es un número conocido.
func valorDeSMC(tipo: String, bytes: [UInt8]) -> Double? {
    func entero(_ n: Int) -> UInt32? { bytes.count >= n ? bytes.prefix(n).reduce(0) { $0 << 8 | UInt32($1) } : nil }
    switch tipo {
    case "flt ":                                       // Apple Silicon: coma flotante, el byte bajo primero
        guard bytes.count >= 4 else { return nil }
        let v = Float(bitPattern: UInt32(bytes[0]) | UInt32(bytes[1]) << 8 | UInt32(bytes[2]) << 16 | UInt32(bytes[3]) << 24)
        return v.isFinite ? Double(v) : nil
    case "ui8 ": return entero(1).map(Double.init)
    case "ui16": return entero(2).map(Double.init)
    case "ui32": return entero(4).map(Double.init)
    case "sp78": return entero(2).map { Double(Int16(bitPattern: UInt16($0))) / 256 }   // temperaturas en Intel
    case "fpe2": return entero(2).map { Double($0) / 4 }                                // ventiladores en Intel
    default: return nil
    }
}

/// La conexión con el SMC, solo para leer.
final class LectorSMC {
    private struct Llave { var codigo: UInt32; var tam: UInt32; var tipo: String }
    private var conexion: io_connect_t = 0
    private var llaves: [String: Llave] = [:]
    private(set) var nombres: [String] = []

    init?() {
        let servicio = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleSMC"))
        guard servicio != 0 else { return nil }
        defer { IOObjectRelease(servicio) }
        guard IOServiceOpen(servicio, mach_task_self_, 0, &conexion) == KERN_SUCCESS else { return nil }
        // Los nombres de los sensores dependen del chip: se pide la lista una vez y se guardan los que sirven.
        for i in 0..<min(Int(leer("#KEY") ?? 0), 10_000) {
            var pedido = [UInt8](repeating: 0, count: 80)
            pedido[42] = 8                                        // «dime la llave número…»
            poner(UInt32(i), en: 44, de: &pedido)
            guard let r = llamar(pedido) else { continue }
            let nombre = texto(sacar(0, de: r))
            if "TFP".contains(nombre.prefix(1)) { nombres.append(nombre) }
        }
    }

    deinit { if conexion != 0 { IOServiceClose(conexion) } }

    func leer(_ nombre: String) -> Double? {
        guard let llave = ficha(nombre) else { return nil }
        var pedido = [UInt8](repeating: 0, count: 80)
        poner(llave.codigo, en: 0, de: &pedido)
        poner(llave.tam, en: 28, de: &pedido)
        pedido[42] = 5                                            // leer el valor
        guard let r = llamar(pedido) else { return nil }
        return valorDeSMC(tipo: llave.tipo, bytes: Array(r[48..<(48 + min(32, Int(llave.tam)))]))
    }

    private func ficha(_ nombre: String) -> Llave? {
        if let ya = llaves[nombre] { return ya }
        guard nombre.utf8.count == 4 else { return nil }
        let codigo = nombre.utf8.reduce(UInt32(0)) { $0 << 8 | UInt32($1) }
        var pedido = [UInt8](repeating: 0, count: 80)
        poner(codigo, en: 0, de: &pedido)
        pedido[42] = 9                                            // tamaño y tipo
        guard let r = llamar(pedido) else { return nil }
        let llave = Llave(codigo: codigo, tam: sacar(28, de: r), tipo: texto(sacar(32, de: r)))
        llaves[nombre] = llave
        return llave
    }

    private func llamar(_ pedido: [UInt8]) -> [UInt8]? {
        var respuesta = [UInt8](repeating: 0, count: 80)
        var tam = respuesta.count
        let r = IOConnectCallStructMethod(conexion, 2, pedido, pedido.count, &respuesta, &tam)
        return r == KERN_SUCCESS && respuesta[40] == 0 ? respuesta : nil
    }

    private func poner(_ v: UInt32, en: Int, de b: inout [UInt8]) {
        for k in 0..<4 { b[en + k] = UInt8(truncatingIfNeeded: v >> (8 * UInt32(k))) }
    }
    private func sacar(_ en: Int, de b: [UInt8]) -> UInt32 {
        (0..<4).reduce(UInt32(0)) { $0 | UInt32(b[en + $1]) << (8 * UInt32($1)) }
    }
    private func texto(_ c: UInt32) -> String {
        String(decoding: [UInt8(c >> 24), UInt8(c >> 16 & 255), UInt8(c >> 8 & 255), UInt8(c & 255)], as: UTF8.self)
    }
}

/// En algunos chips M1 las temperaturas de los núcleos no están en el SMC, sino en los sensores HID.
func temperaturasHID() -> [(nombre: String, grados: Double)] {
    typealias Crear = @convention(c) (CFAllocator?) -> Unmanaged<AnyObject>?
    typealias Elegir = @convention(c) (AnyObject, CFDictionary) -> Int32
    typealias Servicios = @convention(c) (AnyObject) -> Unmanaged<CFArray>?
    typealias Propiedad = @convention(c) (AnyObject, CFString) -> Unmanaged<AnyObject>?
    typealias Evento = @convention(c) (AnyObject, Int64, Int32, Int64) -> Unmanaged<AnyObject>?
    typealias Valor = @convention(c) (AnyObject, Int32) -> Double
    guard let h = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_NOW),
          let crear = dlsym(h, "IOHIDEventSystemClientCreate"), let elegir = dlsym(h, "IOHIDEventSystemClientSetMatching"),
          let servicios = dlsym(h, "IOHIDEventSystemClientCopyServices"), let propiedad = dlsym(h, "IOHIDServiceClientCopyProperty"),
          let evento = dlsym(h, "IOHIDServiceClientCopyEvent"), let valor = dlsym(h, "IOHIDEventGetFloatValue"),
          let cliente = unsafeBitCast(crear, to: Crear.self)(kCFAllocatorDefault)?.takeRetainedValue() else { return [] }
    _ = unsafeBitCast(elegir, to: Elegir.self)(cliente, ["PrimaryUsagePage": 0xff00, "PrimaryUsage": 5] as CFDictionary)
    let lista = unsafeBitCast(servicios, to: Servicios.self)(cliente)?.takeRetainedValue() as? [AnyObject] ?? []
    return lista.compactMap { s in
        guard let nombre = unsafeBitCast(propiedad, to: Propiedad.self)(s, "Product" as CFString)?.takeRetainedValue() as? String,
              let e = unsafeBitCast(evento, to: Evento.self)(s, 15, 0, 0)?.takeRetainedValue() else { return nil }
        return (nombre, unsafeBitCast(valor, to: Valor.self)(e, 15 << 16))
    }
}

func nombreDelChip() -> String {
    var tam = 0
    guard sysctlbyname("machdep.cpu.brand_string", nil, &tam, nil, 0) == 0, tam > 0 else { return "" }
    var letras = [CChar](repeating: 0, count: tam)
    return sysctlbyname("machdep.cpu.brand_string", &letras, &tam, nil, 0) == 0 ? String(cString: letras) : ""
}

/// Qué sensores son del procesador y cuáles de la gráfica. Apple no lo publica y cambia con el chip:
///   - M1, M2, M4 y siguientes: «Tp» (núcleos rápidos), «Te» (de bajo consumo) y «Tg» (gráfica);
///   - M3: los rápidos y la gráfica están entre los «Tf», con nombres sueltos;
///   - Intel: «TC…» y «TG…». Allí «Tp» es la fuente de alimentación, no un núcleo.
/// Si no se encuentran los núcleos rápidos no se usa ninguno: con solo los de bajo consumo, la cifra saldría baja.
func sensoresDelChip(_ chip: String, _ nombres: [String]) -> (cpu: [String], gpu: [String]) {
    func solo(_ lista: String) -> [String] { let l = Set(lista.split(separator: " ").map(String.init)); return nombres.filter(l.contains) }
    func con(_ inicio: String) -> [String] { nombres.filter { $0.hasPrefix(inicio) } }
    guard chip.hasPrefix("Apple") else { return (solo("TC0P TC0D TC0E TC0F"), solo("TG0P TG0D")) }
    let esM3 = chip.split(separator: " ").contains("M3")
    let rapidos = esM3 ? solo("Tf04 Tf09 Tf0A Tf0B Tf0D Tf0E Tf44 Tf49 Tf4A Tf4B Tf4D Tf4E") : con("Tp")
    let grafica = esM3 ? solo("Tf14 Tf18 Tf19 Tf1A Tf24 Tf28 Tf29 Tf2A") : con("Tg")
    return (rapidos.isEmpty ? [] : rapidos + con("Te"), grafica)
}

/// Media y punto más caliente de un grupo de sensores. Los valores imposibles no cuentan.
/// En el chip el mínimo es 20: un núcleo apagado no calla, marca 0 o un resto de hasta unos 14 grados.
func resumirTemperaturas(_ grados: [Double], minimo: Double = 20) -> (media: Double, maxima: Double)? {
    let buenas = grados.filter { $0 >= minimo && $0 <= 130 }
    guard let maxima = buenas.max() else { return nil }
    return (buenas.reduce(0, +) / Double(buenas.count), maxima)
}

// ---------------------------------------------------------------- lecturas

struct Ticks: Equatable { var ocupado: UInt32; var total: UInt32 }

/// Contadores del kernel por núcleo.
func leerTicks() -> [Ticks] {
    var nucleos: natural_t = 0
    var info: processor_info_array_t?
    var cuantos: mach_msg_type_number_t = 0
    let puerto = mach_host_self()
    defer { mach_port_deallocate(mach_task_self_, puerto) }
    guard host_processor_info(puerto, PROCESSOR_CPU_LOAD_INFO, &nucleos, &info, &cuantos) == KERN_SUCCESS, let info = info else { return [] }
    defer { vm_deallocate(mach_task_self_, vm_address_t(bitPattern: info), vm_size_t(Int(cuantos) * MemoryLayout<integer_t>.stride)) }
    return (0..<Int(nucleos)).map { n in
        let t = (0..<Int(CPU_STATE_MAX)).map { UInt32(bitPattern: info[n * Int(CPU_STATE_MAX) + $0]) }
        let ocupado = t[Int(CPU_STATE_USER)] &+ t[Int(CPU_STATE_SYSTEM)] &+ t[Int(CPU_STATE_NICE)]
        return Ticks(ocupado: ocupado, total: ocupado &+ t[Int(CPU_STATE_IDLE)])
    }
}

/// Porcentaje de uso entre dos lecturas, de todos los núcleos o solo de algunos.
func usoDeCPU(_ antes: [Ticks], _ ahora: [Ticks], nucleos: [Int]? = nil) -> Double? {
    guard !ahora.isEmpty, antes.count == ahora.count else { return nil }
    var ocupado = 0.0, total = 0.0
    for n in nucleos ?? Array(ahora.indices) where ahora.indices.contains(n) {
        ocupado += Double(ahora[n].ocupado &- antes[n].ocupado)     // los contadores dan la vuelta: &-
        total += Double(ahora[n].total &- antes[n].total)
    }
    return total > 0 ? min(100, 100 * ocupado / total) : nil
}

private func cadaServicio(_ clase: String, _ hacer: (io_registry_entry_t) -> Void) {
    var lista: io_iterator_t = 0
    guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching(clase), &lista) == KERN_SUCCESS else { return }
    defer { IOObjectRelease(lista) }
    while case let s = IOIteratorNext(lista), s != 0 { hacer(s); IOObjectRelease(s) }
}

private func propiedad(_ s: io_registry_entry_t, _ nombre: String) -> Any? {
    IORegistryEntryCreateCFProperty(s, nombre as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue()
}

/// Qué núcleos son de rendimiento («P») y cuáles de eficiencia («E»). Vacío si la Mac no los distingue.
func clasesDeNucleo() -> [String: [Int]] {
    var clases: [String: [Int]] = [:]
    let raiz = IORegistryEntryFromPath(kIOMainPortDefault, "IODeviceTree:/cpus")
    guard raiz != 0 else { return [:] }
    defer { IOObjectRelease(raiz) }
    var lista: io_iterator_t = 0
    guard IORegistryEntryGetChildIterator(raiz, "IODeviceTree", &lista) == KERN_SUCCESS else { return [:] }
    defer { IOObjectRelease(lista) }
    while case let s = IOIteratorNext(lista), s != 0 {
        if let tipo = propiedad(s, "cluster-type") as? Data, let letra = tipo.first,
           let n = propiedad(s, "logical-cpu-id") as? NSNumber {
            clases[String(UnicodeScalar(letra)), default: []].append(n.intValue)
        }
        IOObjectRelease(s)
    }
    return clases
}

func leerGrafica() -> Double? {
    var uso: Double?
    cadaServicio("IOAccelerator") { s in
        guard let datos = propiedad(s, "PerformanceStatistics") as? [String: Any],
              let v = (datos["Device Utilization %"] ?? datos["GPU Activity(%)"]) as? NSNumber else { return }
        uso = max(uso ?? 0, min(100, v.doubleValue))            // con dos gráficas, la más ocupada
    }
    return uso
}

struct Contador: Equatable { var entra: UInt64; var sale: UInt64 }

/// Bytes leídos y escritos por los discos desde que arrancó la Mac. Las imágenes de disco (los .dmg y los
/// simuladores de iOS) no cuentan: lo suyo ya pasa por el disco de verdad.
func leerDiscos() -> Contador? {
    var c: Contador?
    cadaServicio("IOBlockStorageDriver") { s in
        let via = IORegistryEntrySearchCFProperty(s, kIOServicePlane, "Protocol Characteristics" as CFString, kCFAllocatorDefault,
                                                  IOOptionBits(kIORegistryIterateRecursively | kIORegistryIterateParents)) as? [String: Any]
        guard via?["Physical Interconnect"] as? String != "Virtual Interface",
              let datos = propiedad(s, "Statistics") as? [String: Any] else { return }
        let lee = (datos["Bytes (Read)"] as? NSNumber)?.uint64Value ?? 0
        let escribe = (datos["Bytes (Write)"] as? NSNumber)?.uint64Value ?? 0
        c = Contador(entra: (c?.entra ?? 0) &+ lee, sale: (c?.sale ?? 0) &+ escribe)
    }
    return c
}

/// Bytes recibidos y enviados por Wi-Fi y cable (en0, en1…). Una VPN pasa por ellas: no se cuenta dos veces.
func leerRed() -> [String: Contador] {
    var pedido: [Int32] = [CTL_NET, PF_ROUTE, 0, 0, NET_RT_IFLIST2, 0]
    var tam = 0
    guard sysctl(&pedido, 6, nil, &tam, nil, 0) == 0, tam > 0 else { return [:] }
    tam += 4096                                                   // por si aparece una interfaz entre las dos llamadas
    var datos = [UInt8](repeating: 0, count: tam)
    guard sysctl(&pedido, 6, &datos, &tam, nil, 0) == 0 else { return [:] }
    var c: [String: Contador] = [:]
    datos.withUnsafeBytes { b in
        var pos = 0
        while pos + MemoryLayout<if_msghdr>.size <= tam {
            let cabeza = b.loadUnaligned(fromByteOffset: pos, as: if_msghdr.self)
            guard cabeza.ifm_msglen > 0 else { break }
            if Int32(cabeza.ifm_type) == RTM_IFINFO2, pos + MemoryLayout<if_msghdr2>.size <= tam {
                let m = b.loadUnaligned(fromByteOffset: pos, as: if_msghdr2.self)
                var nombre = [CChar](repeating: 0, count: Int(IF_NAMESIZE))
                if if_indextoname(UInt32(m.ifm_index), &nombre) != nil, case let en = String(cString: nombre), en.hasPrefix("en") {
                    c[en] = Contador(entra: m.ifm_data.ifi_ibytes, sale: m.ifm_data.ifi_obytes)
                }
            }
            pos += Int(cabeza.ifm_msglen)
        }
    }
    return c
}

struct Ritmo: Equatable { var entra: Double; var sale: Double }   // bytes por segundo

func ritmo(_ antes: Contador?, _ ahora: Contador?, segundos: Double) -> Ritmo? {
    // Si se desconecta un disco, la suma baja: esa vez no se puede saber.
    guard let a = antes, let b = ahora, segundos > 0, b.entra >= a.entra, b.sale >= a.sale else { return nil }
    return Ritmo(entra: Double(b.entra - a.entra) / segundos, sale: Double(b.sale - a.sale) / segundos)
}

/// macOS corta los contadores de red a 32 bits: cada 4 GB vuelven a empezar. Se mira interfaz por interfaz.
func ritmoDeRed(_ antes: [String: Contador], _ ahora: [String: Contador], segundos: Double) -> Ritmo? {
    func avance(_ a: UInt64, _ b: UInt64) -> Double? {
        if b >= a { return Double(b - a) / segundos }
        guard a <= UInt64(UInt32.max) else { return nil }
        let vuelta = b + (1 << 32) - a
        return vuelta < 1 << 31 ? Double(vuelta) / segundos : nil  // un salto tan grande no es una vuelta: la interfaz se reinició
    }
    guard segundos > 0 else { return nil }
    var suma: Ritmo?
    for (nombre, b) in ahora {
        guard let a = antes[nombre], let entra = avance(a.entra, b.entra), let sale = avance(a.sale, b.sale) else { continue }
        suma = Ritmo(entra: (suma?.entra ?? 0) + entra, sale: (suma?.sale ?? 0) + sale)
    }
    return suma
}

struct Bateria: Equatable { var pct: Int; var cargando: Bool; var enchufada: Bool }

func leerBateria() -> Bateria? {
    guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
          let fuentes = IOPSCopyPowerSourcesList(info)?.takeRetainedValue() as? [CFTypeRef] else { return nil }
    for f in fuentes {
        guard let d = IOPSGetPowerSourceDescription(info, f)?.takeUnretainedValue() as? [String: Any],
              d[kIOPSTypeKey] as? String == kIOPSInternalBatteryType,
              let carga = d[kIOPSCurrentCapacityKey] as? Int, let total = d[kIOPSMaxCapacityKey] as? Int, total > 0 else { continue }
        return Bateria(pct: Int((100 * Double(carga) / Double(total)).rounded()),
                       cargando: d[kIOPSIsChargingKey] as? Bool ?? false,
                       enchufada: d[kIOPSPowerSourceStateKey] as? String == kIOPSACPowerValue)
    }
    return nil
}

// ----------------------------------------------------------------- muestra

struct Muestra {
    var cuando: Date
    var cpu: Double?                 // % de todos los núcleos
    var cpuRendimiento: Double?
    var cpuEficiencia: Double?
    var gpu: Double?
    var ram: Double?
    var cpuGrados: Double?           // media de los sensores de los núcleos
    var cpuMaxima: Double?           // el punto más caliente
    var gpuGrados: Double?
    var discoGrados: Double?
    var bateriaGrados: Double?
    var ventiladores: [Double] = []  // rpm
    var vatios: Double?
    var bateria: Bateria?
    var red: Ritmo?
    var disco: Ritmo?
    var calor: ProcessInfo.ThermalState = .nominal
}

/// Lee todo y recuerda la lectura anterior, que hace falta para los porcentajes y las velocidades.
/// No es seguro entre hilos: se usa siempre desde la misma cola.
final class LectorDeLaMac {
    private lazy var smc = LectorSMC()
    private lazy var clases = clasesDeNucleo()
    private lazy var sensores = sensoresDelChip(nombreDelChip(), smc?.nombres ?? [])
    private lazy var deBateria = (smc?.nombres ?? []).filter { $0.hasPrefix("TB") && $0.hasSuffix("T") }
    private var ticks: [Ticks] = []
    private var contadores: (cuando: Double, red: [String: Contador], disco: Contador?)?

    func medir(ram: Double?) -> Muestra {
        var m = Muestra(cuando: Date(), ram: ram)
        let ahora = leerTicks()
        m.cpu = usoDeCPU(ticks, ahora)
        if let p = clases["P"], let e = clases["E"] {
            m.cpuRendimiento = usoDeCPU(ticks, ahora, nucleos: p)
            m.cpuEficiencia = usoDeCPU(ticks, ahora, nucleos: e)
        }
        ticks = ahora
        m.gpu = leerGrafica()

        let leer = { (llaves: [String]) in llaves.compactMap { self.smc?.leer($0) } }
        var cpu = resumirTemperaturas(leer(sensores.cpu)), gpu = resumirTemperaturas(leer(sensores.gpu))
        if cpu == nil {
            let hid = temperaturasHID()
            cpu = resumirTemperaturas(hid.filter { $0.nombre.hasPrefix("pACC") || $0.nombre.hasPrefix("eACC") }.map(\.grados))
            gpu = gpu ?? resumirTemperaturas(hid.filter { $0.nombre.hasPrefix("GPU MTR") }.map(\.grados))
        }
        m.cpuGrados = cpu?.media
        m.cpuMaxima = cpu?.maxima
        m.gpuGrados = gpu?.media
        m.discoGrados = resumirTemperaturas(leer(["TH0x", "TH0a", "TH0P"]), minimo: 1)?.maxima
        m.bateriaGrados = resumirTemperaturas(leer(deBateria), minimo: 1)?.maxima
        m.ventiladores = (0..<min(8, Int(smc?.leer("FNum") ?? 0))).compactMap { smc?.leer("F\($0)Ac") }
            .filter { $0 >= 0 && $0 < 20_000 }
        m.vatios = smc?.leer("PSTR").flatMap { $0 > 0 && $0 < 1000 ? $0 : nil }
        m.bateria = leerBateria()

        let reloj = Double(clock_gettime_nsec_np(CLOCK_MONOTONIC)) / 1e9
        let red = leerRed(), disco = leerDiscos()
        if let antes = contadores {
            m.red = ritmoDeRed(antes.red, red, segundos: reloj - antes.cuando)
            m.disco = ritmo(antes.disco, disco, segundos: reloj - antes.cuando)
        }
        contadores = (reloj, red, disco)
        m.calor = ProcessInfo.processInfo.thermalState
        return m
    }
}

/// Las muestras de los últimos minutos. Con el panel cerrado se toma una cada 15 s; abierto, cada 2.
final class Medidores: ObservableObject {
    static let ventana: TimeInterval = 600
    @Published private(set) var historia: [Muestra] = []
    var ultima: Muestra? { historia.last }
    private let cola = DispatchQueue(label: "aligera.medidores", qos: .utility)
    private let lector = LectorDeLaMac()
    private var midiendo = false
    var alMedir: (() -> Void)?
    @Published private(set) var cierres = 0               // sube al cerrar el panel, para soltar lo señalado con el ratón
    func panelCerrado() { cierres += 1 }

    func medir(ram: Double?) {
        guard !midiendo else { return }                       // si una lectura se atrasa, no se amontonan
        midiendo = true
        cola.async {
            let m = self.lector.medir(ram: ram)
            DispatchQueue.main.async {
                self.midiendo = false
                self.agregar(m)
                self.alMedir?()
            }
        }
    }

    func agregar(_ m: Muestra) {
        historia = historia.filter { $0.cuando > m.cuando.addingTimeInterval(-Medidores.ventana) && $0.cuando < m.cuando } + [m]
    }
}

// ------------------------------------------------------------------ textos

func grados(_ v: Double?) -> String { v.map { "\(Int($0.rounded()))°" } ?? "—" }
func porciento(_ v: Double?) -> String { v.map { "\(Int($0.rounded())) %" } ?? "—" }

private let conDecimal: NumberFormatter = {
    let f = NumberFormatter()
    f.locale = Locale(identifier: "es_ES")
    f.numberStyle = .decimal
    f.maximumFractionDigits = 1
    f.minimumFractionDigits = 1
    return f
}()

func velocidad(_ bytes: Double) -> String {
    if bytes < 1000 { return "0 KB/s" }
    if bytes < 999_500 { return "\(Int((bytes / 1000).rounded())) KB/s" }
    let mb = bytes / 1_000_000
    return mb < 99.95 ? (conDecimal.string(from: NSNumber(value: mb)) ?? "\(mb)") + " MB/s" : "\(Int(mb.rounded())) MB/s"
}

func textoDeVentiladores(_ rpm: [Double]) -> String? {
    guard let mayor = rpm.max() else { return nil }
    return mayor < 100 ? "parados" : "\(Int(mayor.rounded())) rpm"
}

/// Lo que dice macOS del calor, en palabras.
func textoDelCalor(_ c: ProcessInfo.ThermalState) -> String {
    switch c {
    case .nominal: return "Normal"
    case .fair: return "Algo alta"
    case .serious: return "Alta"
    case .critical: return "Muy alta"
    @unknown default: return "Sin dato"
    }
}

func textoDeBateria(_ b: Bateria) -> String {
    "\(b.pct) % · " + (b.cargando ? "cargando" : (b.enchufada ? "enchufada, sin cargar" : "en uso"))
}

// ------------------------------------------------------------------ dibujo

struct Punto: Equatable { var cuando: Date; var valor: Double }

/// Parte la línea donde falten datos (la Mac dormida, un sensor que no contestó): no se dibuja lo que no se midió.
func tramos(_ puntos: [Punto], huecoMaximo: TimeInterval = 45) -> [[Punto]] {
    var salida: [[Punto]] = []
    for p in puntos {
        if let previo = salida.last?.last, p.cuando.timeIntervalSince(previo.cuando) <= huecoMaximo {
            salida[salida.count - 1].append(p)
        } else { salida.append([p]) }
    }
    return salida
}

/// El punto más cercano al ratón. `parte` va de 0 (hace 10 minutos) a 1 (ahora).
func puntoSenalado(_ puntos: [Punto], fin: Date, parte: Double) -> Punto? {
    let momento = fin.addingTimeInterval((parte - 1) * Medidores.ventana)
    return puntos.min { abs($0.cuando.timeIntervalSince(momento)) < abs($1.cuando.timeIntervalSince(momento)) }
}

/// La palabra junto a la temperatura: lo que dice macOS. Sin sensores y sin calor, se dice que no hay dato.
func notaDeTemperatura(hayGrados: Bool, _ calor: ProcessInfo.ThermalState) -> String {
    hayGrados || calor != .nominal ? textoDelCalor(calor) : "esta Mac no la da"
}

/// Cuando la gráfica no trabaja, macOS la apaga y sus sensores callan: no es que falte el dato.
func notaDeGrafica(uso: Double?, grados g: Double?) -> String {
    g != nil ? grados(g) : ((uso ?? 100) < 1 ? "en reposo" : "")
}

#if !PRUEBAS
/// La línea de los últimos 10 minutos, con una marca donde está el ratón.
struct Linea10: View {
    var puntos: [Punto]
    var fin: Date
    var escala: ClosedRange<Double>
    var senalado: Punto?
    @Binding var raton: Double?          // dónde está el ratón, de 0 a 1; el punto se busca en cada dibujo

    private func x(_ d: Date, _ ancho: CGFloat) -> CGFloat {
        ancho * CGFloat(1 + d.timeIntervalSince(fin) / Medidores.ventana)
    }
    private func y(_ v: Double, _ alto: CGFloat) -> CGFloat {
        let parte = (min(max(v, escala.lowerBound), escala.upperBound) - escala.lowerBound) / (escala.upperBound - escala.lowerBound)
        return 1 + (alto - 2) * CGFloat(1 - parte)            // 1 punto de margen para que no se corte el trazo
    }

    var body: some View {
        GeometryReader { g in
            let w = g.size.width, h = g.size.height
            ZStack(alignment: .topLeading) {
                Path { p in p.move(to: CGPoint(x: 0, y: h - 0.5)); p.addLine(to: CGPoint(x: w, y: h - 0.5)) }
                    .stroke(Color.primary.opacity(0.14), lineWidth: 1)
                ForEach(Array(tramos(puntos).enumerated()), id: \.offset) { _, t in
                    Path { p in
                        p.move(to: CGPoint(x: x(t[0].cuando, w), y: h))
                        t.forEach { p.addLine(to: CGPoint(x: x($0.cuando, w), y: y($0.valor, h))) }
                        p.addLine(to: CGPoint(x: x(t[t.count - 1].cuando, w), y: h))
                    }.fill(Color.blue.opacity(0.12))
                    Path { p in
                        p.move(to: CGPoint(x: x(t[0].cuando, w), y: y(t[0].valor, h)))
                        t.dropFirst().forEach { p.addLine(to: CGPoint(x: x($0.cuando, w), y: y($0.valor, h))) }
                    }.stroke(Color.blue, style: StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round))
                }
                if let p = senalado {
                    let px = x(p.cuando, w)
                    Path { c in c.move(to: CGPoint(x: px, y: 0)); c.addLine(to: CGPoint(x: px, y: h)) }
                        .stroke(Color.primary.opacity(0.35), lineWidth: 1)
                    Circle().fill(Color.blue).frame(width: 6, height: 6).position(x: px, y: y(p.valor, h))
                }
            }
            .contentShape(Rectangle())
            .onContinuousHover { fase in
                if case .active(let donde) = fase, w > 0 { raton = Double(donde.x / w) } else { raton = nil }
            }
        }
        .frame(height: 26)
    }
}

/// Un medidor: la cifra de ahora y su línea. Al pasar el ratón por la línea, la cifra dice lo que había en ese momento.
struct Medidor: View {
    var nombre: String
    var simbolo: String
    var valor: String
    var nota: String
    var puntos: [Punto]
    var fin: Date
    var escala: ClosedRange<Double> = 0...100
    var alerta = false
    var ayuda: String
    var cierres: Int
    var texto: (Double) -> String
    @State private var raton: Double?

    var body: some View {
        let senalado = raton.flatMap { puntoSenalado(puntos, fin: fin, parte: $0) }
        return VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 4) {
                Image(systemName: simbolo).font(.system(size: 10)).frame(width: 13)
                Text(nombre).font(.system(size: 11.5, weight: .medium))
            }
            .foregroundStyle(.secondary)
            .help(ayuda)
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                Text(senalado.map { texto($0.valor) } ?? valor)
                    .font(.system(size: 19, weight: .semibold, design: .rounded)).monospacedDigit().lineLimit(1)
                Spacer(minLength: 0)
                if alerta && senalado == nil {
                    Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 9)).foregroundStyle(.orange)
                }
                Text(senalado.map { hace($0.cuando) } ?? nota)
                    .font(.caption).foregroundStyle(.secondary).monospacedDigit().lineLimit(1).minimumScaleFactor(0.8)
            }
            .help(ayuda)
            Linea10(puntos: puntos, fin: fin, escala: escala, senalado: senalado, raton: $raton)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onChange(of: cierres) { raton = nil }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(nombre)
        .accessibilityValue(nota.isEmpty ? valor : "\(valor), \(nota)")
    }
}

struct TarjetaMedidores: View {
    @ObservedObject var medidores: Medidores
    var memoria: Memoria
    var detalle: Bool

    private func puntos(_ de: (Muestra) -> Double?) -> [Punto] {
        medidores.historia.compactMap { m in de(m).map { Punto(cuando: m.cuando, valor: $0) } }
    }

    private func fila(_ nombre: String, _ valor: String) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(nombre).font(.system(size: 12)).foregroundStyle(.secondary)
            Spacer()
            Text(valor).font(.system(size: 12, weight: .medium)).monospacedDigit()
        }
    }

    var body: some View {
        let u = medidores.ultima
        let fin = u?.cuando ?? Date()
        let calor = u?.calor ?? .nominal
        return Tarjeta(titulo: "Tu Mac ahora") {
            HStack(spacing: 16) {
                Medidor(nombre: "Procesador", simbolo: "cpu", valor: porciento(u?.cpu),
                        nota: u?.cpuGrados != nil ? grados(u?.cpuGrados) : "", puntos: puntos(\.cpu), fin: fin,
                        ayuda: "Cuánto trabajan todos los núcleos juntos (100 % es la Mac entera) y su temperatura.",
                        cierres: medidores.cierres, texto: porciento)
                Medidor(nombre: "Gráfica", simbolo: "display", valor: porciento(u?.gpu),
                        nota: notaDeGrafica(uso: u?.gpu, grados: u?.gpuGrados), puntos: puntos(\.gpu), fin: fin,
                        ayuda: "Cuánto trabaja la tarjeta gráfica (GPU) y su temperatura.",
                        cierres: medidores.cierres, texto: porciento)
            }
            HStack(spacing: 16) {
                Medidor(nombre: "RAM", simbolo: "memorychip", valor: "\(memoria.usadaPct) %",
                        nota: tamano(memoria.usadaMB), puntos: puntos(\.ram), fin: fin,
                        ayuda: "La memoria usada, igual que arriba, con su historia.",
                        cierres: medidores.cierres, texto: porciento)
                Medidor(nombre: "Temperatura", simbolo: "thermometer.medium", valor: grados(u?.cpuGrados),
                        nota: u == nil ? "" : notaDeTemperatura(hayGrados: u?.cpuGrados != nil, calor), puntos: puntos(\.cpuGrados), fin: fin,
                        escala: 20...110, alerta: calor.rawValue >= ProcessInfo.ThermalState.serious.rawValue,
                        ayuda: "Media de los sensores del procesador. La palabra es lo que dice macOS de toda la Mac: con «Alta» ya baja la velocidad para enfriarse.",
                        cierres: medidores.cierres, texto: grados)
            }
            .padding(.top, 4)
            if detalle, let u = u {
                Divider()
                VStack(spacing: 4) {
                    if let p = u.cpuRendimiento, let e = u.cpuEficiencia {
                        fila("Núcleos rápidos · de bajo consumo", "\(porciento(p)) · \(porciento(e))")
                    }
                    if let v = u.cpuMaxima { fila("Punto más caliente del procesador", grados(v)) }
                    if let v = textoDeVentiladores(u.ventiladores) { fila(u.ventiladores.count > 1 ? "Ventiladores" : "Ventilador", v) }
                    if let v = u.vatios { fila("Consumo de la Mac", "\(Int(v.rounded())) W") }
                    if let b = u.bateria { fila("Batería", textoDeBateria(b) + (u.bateriaGrados.map { " · \(grados($0))" } ?? "")) }
                    if let v = u.discoGrados { fila("Temperatura del disco", grados(v)) }
                    fila("Disco", u.disco.map { "lee \(velocidad($0.entra)) · escribe \(velocidad($0.sale))" } ?? "—")
                    fila("Red", u.red.map { "baja \(velocidad($0.entra)) · sube \(velocidad($0.sale))" } ?? "—")
                }
            }
            Text("Líneas: últimos 10 minutos. Pasa el ratón para ver cada momento.").font(.caption).foregroundStyle(.secondary)
        }
    }
}
#endif
