// Dibuja el logo de Aligera (1024 px). Uso: xcrun swift logo.swift salida.png
// Un chip de memoria blanco con una hoja dentro, sobre un fondo verde azulado.
import AppKit

let salida = CommandLine.arguments[1]
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024, bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                           colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let ctx = NSGraphicsContext.current!.cgContext
func color(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> CGColor {
    CGColor(red: r / 255, green: g / 255, blue: b / 255, alpha: a)
}

// Fondo con las proporciones de los iconos de macOS.
let marco = CGRect(x: 100, y: 100, width: 824, height: 824)
ctx.saveGState()
ctx.addPath(CGPath(roundedRect: marco, cornerWidth: 186, cornerHeight: 186, transform: nil))
ctx.clip()
let degradado = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(),
                           colors: [color(52, 211, 153), color(13, 148, 136), color(14, 95, 130)] as CFArray,
                           locations: [0, 0.55, 1])!
ctx.drawLinearGradient(degradado, start: CGPoint(x: 300, y: 924), end: CGPoint(x: 724, y: 100),
                       options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
ctx.restoreGState()

// Patitas del chip.
ctx.setFillColor(color(255, 255, 255, 0.88))
for desplazamiento in [-126, -42, 42, 126] as [CGFloat] {
    for lado in 0..<4 {
        let largo: CGFloat = 74, ancho: CGFloat = 40, borde: CGFloat = 196
        var r: CGRect
        switch lado {
        case 0: r = CGRect(x: 512 + desplazamiento - ancho / 2, y: 512 + borde - 10, width: ancho, height: largo)
        case 1: r = CGRect(x: 512 + desplazamiento - ancho / 2, y: 512 - borde - largo + 10, width: ancho, height: largo)
        case 2: r = CGRect(x: 512 + borde - 10, y: 512 + desplazamiento - ancho / 2, width: largo, height: ancho)
        default: r = CGRect(x: 512 - borde - largo + 10, y: 512 + desplazamiento - ancho / 2, width: largo, height: ancho)
        }
        ctx.addPath(CGPath(roundedRect: r, cornerWidth: 18, cornerHeight: 18, transform: nil))
    }
}
ctx.fillPath()

// Cuerpo del chip, con sombra suave.
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -14), blur: 36, color: color(0, 40, 50, 0.35))
ctx.setFillColor(color(255, 255, 255))
ctx.addPath(CGPath(roundedRect: CGRect(x: 302, y: 302, width: 420, height: 420), cornerWidth: 84, cornerHeight: 84, transform: nil))
ctx.fillPath()
ctx.restoreGState()

// Hoja: ligereza.
ctx.saveGState()
ctx.translateBy(x: 512, y: 512)
ctx.rotate(by: -.pi / 4)
let hoja = CGMutablePath()
hoja.move(to: CGPoint(x: 0, y: -138))
hoja.addQuadCurve(to: CGPoint(x: 0, y: 150), control: CGPoint(x: 150, y: 0))
hoja.addQuadCurve(to: CGPoint(x: 0, y: -138), control: CGPoint(x: -150, y: 0))
ctx.addPath(hoja)
ctx.setFillColor(color(13, 148, 136))
ctx.fillPath()
ctx.setLineCap(.round)
ctx.setStrokeColor(color(13, 148, 136))
ctx.setLineWidth(20)
ctx.move(to: CGPoint(x: 0, y: -178)); ctx.addLine(to: CGPoint(x: 0, y: -120)); ctx.strokePath()
ctx.setStrokeColor(color(255, 255, 255))
ctx.setLineWidth(13)
ctx.move(to: CGPoint(x: 0, y: -110)); ctx.addLine(to: CGPoint(x: 0, y: 92)); ctx.strokePath()
ctx.setLineWidth(10)
for (y, largo) in [(-40, 34), (20, 30)] as [(CGFloat, CGFloat)] {
    ctx.move(to: CGPoint(x: 0, y: y)); ctx.addLine(to: CGPoint(x: largo, y: y + largo)); ctx.strokePath()
    ctx.move(to: CGPoint(x: 0, y: y)); ctx.addLine(to: CGPoint(x: -largo, y: y + largo)); ctx.strokePath()
}
ctx.restoreGState()

try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: salida))
