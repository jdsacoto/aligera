// pruebas.py compila este archivo con -D PRUEBAS y ejecuta el modelo sin abrir la app.
import Foundation

private func comprobar(_ condicion: Bool, _ motivo: String) {
    if !condicion {
        FileHandle.standardError.write(Data((motivo + "\n").utf8))
        exit(1)
    }
}

private func esperar(_ condicion: () -> Bool) {
    let limite = Date().addingTimeInterval(5)
    while !condicion() && Date() < limite {
        RunLoop.main.run(until: Date().addingTimeInterval(0.01))
    }
    comprobar(condicion(), "El motor de prueba no terminó a tiempo.")
}

func probarModelo() {
    let caso = CommandLine.arguments.last
    if caso == "hogar" {
        let r = correr(python, ["-c", "import os; print(os.environ['HOME'])"])
        comprobar(r.codigo == 0, r.mensaje)
        print(r.salida.trimmingCharacters(in: .whitespacesAndNewlines))
        return
    }
    if caso == "frentes" {
        let dia = 86400.0
        anotarFrente("a.vieja", en: rutaFrentes, ahora: 10 * dia)
        anotarFrente("b.usada", en: rutaFrentes, ahora: 12 * dia - 5)
        anotarFrente("c.ahora", en: rutaFrentes, ahora: 12 * dia + 5)
        anotarFrente("b.usada", en: rutaFrentes, ahora: 12 * dia + 9)
        return
    }
    if caso == "medidores" { probarMedidores(); return }
    let m = Modelo(servicio: { false })
    switch caso {
    case "emulador":
        let viejo = #"{"total_gb":16,"credencial":false,"consulta":true,"cierre":true,"avisos":true,"ocupan":[{"nombre":"Android","mb":1200,"nota":"encendido","pct":8}],"hechos":[]}"#
        let nuevo = #"{"total_gb":16,"credencial":false,"consulta":true,"cierre":true,"avisos":true,"emulador":false,"codex":false,"ocupan":[{"nombre":"Android","mb":1200,"nota":"en uso","pct":8,"cerrar":"42 lunes a las 14"}],"hechos":[]}"#
        guard let anterior = try? JSONDecoder().decode(DatosPanel.self, from: Data(viejo.utf8)),
              let actual = try? JSONDecoder().decode(DatosPanel.self, from: Data(nuevo.utf8)),
              let fila = actual.ocupan.first, let identidad = fila.cerrar else {
            comprobar(false, "No se pudieron leer las dos versiones del panel.")
            return
        }
        comprobar(anterior.emulador == nil && anterior.codex == nil && anterior.ocupan.first?.cerrar == nil,
                  "Un motor antiguo apareció con controles de cierre.")
        comprobar(identidad == "42 lunes a las 14" && fila.id == identidad,
                  "La fila debe conservar la identidad que pasó el motor.")
        m.mostrarPanel(actual)
        comprobar(!m.emulador, "El interruptor debe reflejar la regla apagada del motor.")
        comprobar(!m.codex, "El interruptor de Codex debe reflejar la regla apagada.")
        m.cambiar("codex", true)
        comprobar(m.codex && !m.emulador, "Activar Codex debe dejar apagada la regla de emuladores.")
        esperar { !m.guardandoInterruptor }
        var conCodex = actual
        conCodex.codex = true
        m.mostrarPanel(conCodex)
        comprobar(m.codex && !m.emulador, "El panel debe leer cada regla por separado.")
        m.cerrarEmulador(identidad)
        comprobar(m.trabajando != nil, "El cierre debe bloquear los botones al momento.")
        esperar { m.trabajando == nil }
        comprobar(m.resultado?.lineas.first?.texto == "Se cerró el emulador de prueba.",
                  "El resultado del cierre debe llegar a la tarjeta de revisión.")
        esperar { m.datos?.ocupan.isEmpty == true }
    case "interruptor", "guardado":
        m.cambiar("claude", false)
        comprobar(!m.consulta && m.guardandoInterruptor, "El interruptor debe moverse y bloquearse al pulsarlo.")
        m.cambiar("cierre", false)
        comprobar(m.cierre, "Un segundo cambio entró durante el guardado.")
        let anterior = DatosPanel(total_gb: 16, credencial: false, consulta: true, cierre: true,
                                  avisos: true, ocupan: [], hechos: [])
        m.mostrarPanel(anterior)
        comprobar(!m.consulta, "Una lectura anterior deshizo el cambio pendiente.")
        esperar { !m.guardandoInterruptor }
        if caso == "guardado" {
            esperar { m.datos?.consulta == false }
            comprobar(!m.consulta && m.avisoAjuste == nil, "El cambio guardado debe conservarse.")
        } else {
            comprobar(m.consulta && m.avisoAjuste == "Mensaje del motor", "Faltó revertir el cambio o mostrar el motivo.")
        }
    case "recarga":
        m.avisoAjuste = "Mensaje del motor"
        let panel = DatosPanel(total_gb: 16, credencial: false, consulta: true, cierre: true,
                               avisos: true, error_config: "Todavía hay un error", ocupan: [], hechos: [])
        m.mostrarPanel(panel)
        comprobar(m.avisoAjuste != nil, "Se quitó el aviso con los ajustes todavía dañados.")
        m.cargar()
        esperar { m.datos?.error_config == nil }
        comprobar(m.avisoAjuste == nil, "El aviso siguió visible tras reparar los ajustes.")
    case "disco":
        comprobar(bytesLibres(0, 472) == 472, "Un cero para uso importante ocultó el espacio libre.")
        comprobar(bytesLibres(500, 472) == 500, "El espacio libre debe incluir lo que macOS puede soltar.")
        comprobar(bytesLibres(nil, 472) == 472, "Faltó contar el único dato disponible.")
        comprobar(bytesLibres(nil, nil) == 0, "Sin lecturas el espacio libre debe quedar en cero.")
        m.informeDisco = InformeDeDisco(cuando: 123, areas: [], hallazgos: [], sola_mb: 0, contigo_mb: 0)
        m.ajustesDisco = AjustesDeDisco(numeros: [:], de_fabrica: [:], comprobar_en_linea: false,
                                        carpetas: [], cambiado: false)
        m.cambiarComprobacionEnLinea(true)
        comprobar(m.comprobacionPendiente == true, "El interruptor de Disco no reflejó el cambio al pulsarlo.")
        m.cambiarComprobacionEnLinea(false)
        comprobar(m.comprobacionPendiente == true, "El interruptor de Disco aceptó dos cambios seguidos.")
        esperar { m.comprobacionPendiente == nil }
        comprobar(m.ajustesDisco?.comprobar_en_linea == false && m.avisoAjustesDisco == "Mensaje del motor",
                  "Al fallar Disco debe recuperar el valor anterior y mostrar el motivo.")
    default:
        comprobar(false, "Caso de prueba desconocido.")
    }
}

private func probarMedidores() {
    func casi(_ a: Double?, _ b: Double) -> Bool { a.map { abs($0 - b) < 0.01 } ?? false }
    // SMC: cada tipo con sus bytes, y lo que no se entiende no se inventa.
    comprobar(casi(valorDeSMC(tipo: "flt ", bytes: [0, 0, 0xA4, 0x42]), 82), "flt: el byte bajo va primero.")
    comprobar(valorDeSMC(tipo: "flt ", bytes: [0x01, 0x80, 0xA4, 0x42]) == Double(Float(bitPattern: 0x42A48001)), "flt: los cuatro bytes en su sitio.")
    comprobar(casi(valorDeSMC(tipo: "sp78", bytes: [0x3A, 0x80]), 58.5), "sp78: temperatura de Intel.")
    comprobar(casi(valorDeSMC(tipo: "sp78", bytes: [0xFF, 0x00]), -1), "sp78 lleva signo.")
    comprobar(casi(valorDeSMC(tipo: "fpe2", bytes: [0x1F, 0x40]), 2000), "fpe2: rpm de Intel.")
    comprobar(casi(valorDeSMC(tipo: "ui32", bytes: [0, 0, 9, 58]), 2362), "ui32: el byte alto va primero.")
    comprobar(valorDeSMC(tipo: "flt ", bytes: [1, 2]) == nil && valorDeSMC(tipo: "ch8*", bytes: [1, 2, 3, 4]) == nil
              && valorDeSMC(tipo: "flt ", bytes: [0, 0, 0x80, 0x7F]) == nil, "Un valor ilegible debe quedar sin dato.")
    // Temperaturas: un núcleo apagado (0) o un sensor roto (-12, 900) no mueven la media.
    let t = resumirTemperaturas([60, 80, 0, 8.4, 13.4, -12, 900])
    comprobar(casi(t?.media, 70) && casi(t?.maxima, 80), "La media cuenta solo los sensores creíbles.")
    comprobar(resumirTemperaturas([0, 0]) == nil && resumirTemperaturas([]) == nil, "Sin sensores no hay temperatura.")
    // Procesador: entre dos lecturas, también cuando el contador da la vuelta.
    let antes = [Ticks(ocupado: 100, total: 1000), Ticks(ocupado: UInt32.max - 4, total: UInt32.max - 49)]
    let luego = [Ticks(ocupado: 110, total: 1100), Ticks(ocupado: 85, total: 50)]
    comprobar(casi(usoDeCPU(antes, luego), 50), "10 de 100 y 90 de 100 son un 50 %.")
    comprobar(casi(usoDeCPU(antes, luego, nucleos: [0]), 10) && casi(usoDeCPU(antes, luego, nucleos: [1]), 90), "Por grupo de núcleos.")
    comprobar(usoDeCPU([], luego) == nil && usoDeCPU(luego, luego) == nil && usoDeCPU(antes, luego, nucleos: [7]) == nil,
              "Sin lectura anterior, sin tiempo entre las dos o sin esos núcleos, no hay porcentaje.")
    // Disco y red.
    let d = ritmo(Contador(entra: 1000, sale: 0), Contador(entra: 5000, sale: 2000), segundos: 2)
    comprobar(d == Ritmo(entra: 2000, sale: 1000), "Bytes por segundo.")
    comprobar(ritmo(Contador(entra: 9, sale: 9), Contador(entra: 1, sale: 9), segundos: 2) == nil && ritmo(nil, nil, segundos: 2) == nil,
              "Al quitar un disco no se sabe la velocidad.")
    let cuatroGB = UInt64(UInt32.max)
    let r = ritmoDeRed(["en0": Contador(entra: cuatroGB - 999, sale: 10), "en5": Contador(entra: 7, sale: 7)],
                       ["en0": Contador(entra: 1000, sale: 2010), "en7": Contador(entra: 5_000_000, sale: 0)], segundos: 2)
    comprobar(r == Ritmo(entra: 1000, sale: 1000), "La red da la vuelta a los 4 GB, y una interfaz recién llegada no cuenta: \(String(describing: r))")
    for segundos in [2.0, 15, 3600] {
        comprobar(ritmoDeRed(["en0": Contador(entra: 3_000_000, sale: 0)], ["en0": Contador(entra: 0, sale: 0)], segundos: segundos) == nil,
                  "Una interfaz que se reinicia no es una descarga de 4 GB (\(segundos) s).")
    }
    // Sensores: cada chip llama a los suyos de otra manera.
    let todos = ["TC0D", "TG0D", "Te05", "Tp01", "Tp0P", "Tg0f", "Tf04", "Tf06", "Tf4A", "Tf14", "Tf2A"]
    let m2 = sensoresDelChip("Apple M2 Pro", todos), m3 = sensoresDelChip("Apple M3 Max", todos)
    let intel = sensoresDelChip("Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz", todos)
    comprobar(Set(m2.cpu) == ["Te05", "Tp01", "Tp0P"] && m2.gpu == ["Tg0f"], "Sensores del M2: \(m2)")
    comprobar(Set(m3.cpu) == ["Te05", "Tf04", "Tf4A"] && m3.gpu == ["Tf14", "Tf2A"], "Sensores del M3: \(m3)")
    comprobar(intel.cpu == ["TC0D"] && intel.gpu == ["TG0D"], "En Intel, Tp es la fuente de alimentación: \(intel)")
    let raro = sensoresDelChip("Apple M9", ["Te05", "Tf04"])
    comprobar(raro.cpu.isEmpty && raro.gpu.isEmpty, "Sin los núcleos rápidos no se da una temperatura a medias.")
    // Línea: se corta donde no se midió.
    let cero = Date(timeIntervalSince1970: 1000)
    let puntos = [0.0, 15, 30, 300, 302].map { Punto(cuando: cero.addingTimeInterval($0), valor: $0) }
    comprobar(tramos(puntos).map(\.count) == [3, 2] && tramos([]).isEmpty, "La Mac dormida deja un hueco, no una raya.")
    comprobar(puntoSenalado(puntos, fin: cero.addingTimeInterval(600), parte: 0.04)?.valor == 30
              && puntoSenalado(puntos, fin: cero.addingTimeInterval(600), parte: 1)?.valor == 302 && puntoSenalado([], fin: cero, parte: 1) == nil,
              "El ratón señala el punto más cercano.")
    comprobar(notaDeGrafica(uso: 0, grados: nil) == "en reposo" && notaDeGrafica(uso: 40, grados: nil) == ""
              && notaDeGrafica(uso: nil, grados: nil) == "" && notaDeGrafica(uso: 0, grados: 49) == "49°", "La gráfica apagada está en reposo.")
    comprobar(casi(resumirTemperaturas([12], minimo: 1)?.media, 12), "Una batería puede estar a 12 grados.")
    comprobar(notaDeTemperatura(hayGrados: true, .nominal) == "Normal" && notaDeTemperatura(hayGrados: false, .nominal) == "esta Mac no la da"
              && notaDeTemperatura(hayGrados: false, .serious) == "Alta", "El aviso de calor de macOS se ve aunque no haya sensores.")
    // Historia: diez minutos, en orden y sin repetir aunque el reloj vuelva atrás.
    let med = Medidores()
    for s in stride(from: 0.0, through: 900, by: 15) { med.agregar(Muestra(cuando: cero.addingTimeInterval(s), cpu: s)) }
    comprobar(med.historia.count == 40 && med.ultima?.cpu == 900, "Guarda solo los últimos 10 minutos: \(med.historia.count)")
    med.agregar(Muestra(cuando: cero.addingTimeInterval(600), cpu: 1))
    comprobar(med.historia.allSatisfy { $0.cuando <= cero.addingTimeInterval(600) } && med.ultima?.cpu == 1, "Si el reloj vuelve atrás, la línea sigue en orden.")
    // Textos.
    comprobar(grados(71.6) == "72°" && grados(nil) == "—" && porciento(6.4) == "6 %" && porciento(nil) == "—", "Cifras del panel.")
    comprobar([0, 999, 1500, 999_499, 999_500, 12_440_000, 99_960_000, 740_000_000].map(velocidad)
              == ["0 KB/s", "0 KB/s", "2 KB/s", "999 KB/s", "1,0 MB/s", "12,4 MB/s", "100 MB/s", "740 MB/s"], "Velocidades.")
    comprobar(textoDeVentiladores([]) == nil && textoDeVentiladores([0, 0]) == "parados" && textoDeVentiladores([1777.4, 1900.6]) == "1901 rpm", "Ventiladores.")
    comprobar(textoDeBateria(Bateria(pct: 58, cargando: false, enchufada: true)) == "58 % · enchufada, sin cargar"
              && textoDeBateria(Bateria(pct: 58, cargando: false, enchufada: false)) == "58 % · en uso", "Batería.")
    // La Mac de verdad: lo que conteste debe ser creíble; lo que no tenga, sin dato (una máquina virtual casi no informa nada).
    let lector = LectorDeLaMac()
    _ = lector.medir(ram: 50)
    Thread.sleep(forTimeInterval: 0.3)
    let real = lector.medir(ram: 50)
    comprobar(real.cpu.map { $0 >= 0 && $0 <= 100 } ?? false, "El uso del procesador se puede leer en cualquier Mac.")
    for g in [real.cpuGrados, real.cpuMaxima, real.gpuGrados, real.discoGrados, real.bateriaGrados].compactMap({ $0 }) {
        comprobar(g >= 1 && g <= 130, "Temperatura imposible: \(g)")
    }
    comprobar(real.gpu.map { $0 >= 0 && $0 <= 100 } ?? true, "Uso imposible de la gráfica.")
    comprobar((real.cpuMaxima ?? 1) >= (real.cpuGrados ?? 0), "El punto más caliente no puede estar por debajo de la media.")
}
