// Render an emoji (or short text) onto a rounded-square PNG for use as a profile icon.
// Usage: swift scripts/emoji-icon.swift "⚠️" out.png [#RRGGBB background]
import AppKit

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: emoji-icon.swift <emoji> <out.png> [#RRGGBB]\n".data(using: .utf8)!)
    exit(2)
}
let glyph = args[1]
let out = URL(fileURLWithPath: args[2])
var hex = args.count > 3 ? args[3] : "#FFD60A"
if hex.hasPrefix("#") { hex.removeFirst() }
let rgb = Int(hex, radix: 16) ?? 0xFFD60A
let bg = NSColor(
    calibratedRed: CGFloat((rgb >> 16) & 0xFF) / 255,
    green: CGFloat((rgb >> 8) & 0xFF) / 255,
    blue: CGFloat(rgb & 0xFF) / 255,
    alpha: 1)

let size = 1024
guard let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
    samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
    bytesPerRow: 0, bitsPerPixel: 0)
else { exit(1) }

NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let rect = NSRect(x: 0, y: 0, width: size, height: size)
let inset = rect.insetBy(dx: 100, dy: 100)
bg.setFill()
NSBezierPath(roundedRect: inset, xRadius: 185, yRadius: 185).fill()

let attrs: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 560)]
let text = NSAttributedString(string: glyph, attributes: attrs)
let ts = text.size()
text.draw(at: NSPoint(x: (CGFloat(size) - ts.width) / 2, y: (CGFloat(size) - ts.height) / 2))
NSGraphicsContext.restoreGraphicsState()

guard let png = rep.representation(using: .png, properties: [:]) else { exit(1) }
try png.write(to: out)
print(out.path)
