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
    let m = Modelo(servicio: { false })
    switch caso {
    case "emulador":
        let viejo = #"{"total_gb":16,"credencial":false,"consulta":true,"cierre":true,"avisos":true,"ocupan":[{"nombre":"Android","mb":1200,"nota":"encendido","pct":8}],"hechos":[]}"#
        let nuevo = #"{"total_gb":16,"credencial":false,"consulta":true,"cierre":true,"avisos":true,"emulador":false,"ocupan":[{"nombre":"Android","mb":1200,"nota":"en uso","pct":8,"cerrar":"42 lunes a las 14"}],"hechos":[]}"#
        guard let anterior = try? JSONDecoder().decode(DatosPanel.self, from: Data(viejo.utf8)),
              let actual = try? JSONDecoder().decode(DatosPanel.self, from: Data(nuevo.utf8)),
              let fila = actual.ocupan.first, let identidad = fila.cerrar else {
            comprobar(false, "No se pudieron leer las dos versiones del panel.")
            return
        }
        comprobar(anterior.emulador == nil && anterior.ocupan.first?.cerrar == nil,
                  "Un motor antiguo apareció con controles de cierre.")
        comprobar(identidad == "42 lunes a las 14" && fila.id == identidad,
                  "La fila debe conservar la identidad que pasó el motor.")
        m.mostrarPanel(actual)
        comprobar(!m.emulador, "El interruptor debe reflejar la regla apagada del motor.")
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
