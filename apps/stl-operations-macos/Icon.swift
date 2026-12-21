import AppKit
import Foundation

let size = 1024
let rep = NSBitmapImageRep(
  bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
  samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0,
  bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let frame = NSRect(x: 82, y: 82, width: 860, height: 860)
let paper = NSBezierPath(roundedRect: frame, xRadius: 188, yRadius: 188)
NSColor(srgbRed: 0.969, green: 0.957, blue: 0.933, alpha: 1).setFill()
paper.fill()
NSColor(srgbRed: 0.839, green: 0.820, blue: 0.780, alpha: 1).setStroke()
paper.lineWidth = 4
paper.stroke()
let brand = NSImage(contentsOfFile: CommandLine.arguments[2])!
let width: CGFloat = 670
let height = width * 154 / 230
NSGraphicsContext.current?.imageInterpolation = .high
brand.draw(
  in: NSRect(x: (1024 - width) / 2, y: (1024 - height) / 2, width: width, height: height),
  from: .zero, operation: .sourceOver, fraction: 1)
try rep.representation(using: .png, properties: [:])!.write(
  to: URL(fileURLWithPath: CommandLine.arguments[1]))
