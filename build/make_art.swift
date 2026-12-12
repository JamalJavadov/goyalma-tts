// Generates GöyAlma TTS artwork: app icon (blue apple + sound wave), installer images, DMG background.
// Usage: swift make_art.swift <out-dir>
import AppKit
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

func rgb(_ hex: UInt32, _ a: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: a)
}

func shade(_ c: CGContext, _ shape: CGPath, _ colors: [UInt32], _ from: CGPoint, _ to: CGPoint) {
    let g = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: colors.map { rgb($0) } as CFArray, locations: nil)!
    c.saveGState(); c.addPath(shape); c.clip()
    c.drawLinearGradient(g, start: from, end: to, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    c.restoreGState()
}

/// The logo in a 1024 coordinate space (y up), same geometry as GöyAlmaStudio's mark.
func drawLogo(_ c: CGContext, tile: Bool = true) {
    if tile {
        let t = CGPath(roundedRect: CGRect(x: 64, y: 64, width: 896, height: 896), cornerWidth: 208, cornerHeight: 208, transform: nil)
        shade(c, t, [0x1D4299, 0x06164D, 0x0B1220], CGPoint(x: 185, y: 950), CGPoint(x: 830, y: 100))
        c.addPath(t); c.setStrokeColor(rgb(0x5279C2, 0.55)); c.setLineWidth(5); c.strokePath()
    }
    let apple = CGMutablePath()
    apple.move(to: CGPoint(x: 512, y: 670))
    apple.addQuadCurve(to: CGPoint(x: 391, y: 697), control: CGPoint(x: 449, y: 697))
    apple.addCurve(to: CGPoint(x: 268, y: 441), control1: CGPoint(x: 271, y: 697), control2: CGPoint(x: 217, y: 576))
    apple.addCurve(to: CGPoint(x: 425, y: 241), control1: CGPoint(x: 310, y: 329), control2: CGPoint(x: 367, y: 241))
    apple.addQuadCurve(to: CGPoint(x: 512, y: 259), control: CGPoint(x: 464, y: 241))
    apple.addQuadCurve(to: CGPoint(x: 599, y: 241), control: CGPoint(x: 560, y: 241))
    apple.addCurve(to: CGPoint(x: 756, y: 441), control1: CGPoint(x: 657, y: 241), control2: CGPoint(x: 714, y: 329))
    apple.addCurve(to: CGPoint(x: 633, y: 697), control1: CGPoint(x: 807, y: 576), control2: CGPoint(x: 753, y: 697))
    apple.addQuadCurve(to: CGPoint(x: 512, y: 670), control: CGPoint(x: 575, y: 697))
    apple.closeSubpath()
    shade(c, apple, [0x89BEFF, 0x347AFF, 0x1C4FD5], CGPoint(x: 367, y: 720), CGPoint(x: 654, y: 246))
    let leaf = CGMutablePath()
    leaf.move(to: CGPoint(x: 514, y: 716))
    leaf.addQuadCurve(to: CGPoint(x: 664, y: 818), control: CGPoint(x: 540, y: 824))
    leaf.addQuadCurve(to: CGPoint(x: 514, y: 716), control: CGPoint(x: 633, y: 706))
    leaf.closeSubpath()
    shade(c, leaf, [0xDCEAFF, 0x69A8FF], CGPoint(x: 621, y: 822), CGPoint(x: 536, y: 715))
    c.setFillColor(rgb(0xF8FAFF))
    for (x, h) in [(397.0, 90.0), (447, 170), (497, 240), (547, 170), (597, 90)] {
        let r = CGRect(x: x, y: 464 - h / 2, width: 30, height: h)
        c.addPath(CGPath(roundedRect: r, cornerWidth: 15, cornerHeight: 15, transform: nil)); c.fillPath()
    }
}

func context(_ w: Int, _ h: Int, opaque: Bool = false) -> CGContext {
    CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
              bitmapInfo: (opaque ? CGImageAlphaInfo.noneSkipLast : CGImageAlphaInfo.premultipliedLast).rawValue)!
}

func save(_ c: CGContext, _ url: URL) {
    let d = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(d, c.makeImage()!, nil)
    precondition(CGImageDestinationFinalize(d))
}

func text(_ c: CGContext, _ s: String, x: CGFloat, y: CGFloat, size: CGFloat, weight: NSFont.Weight = .regular,
          color: UInt32 = 0xF8FAFF, alpha: CGFloat = 1, center: Bool = false, width: CGFloat = 0) {
    let ns = NSGraphicsContext(cgContext: c, flipped: false)
    NSGraphicsContext.saveGraphicsState(); NSGraphicsContext.current = ns
    let para = NSMutableParagraphStyle(); para.alignment = center ? .center : .left; para.lineSpacing = size * 0.25
    let attrs: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: size, weight: weight),
        .foregroundColor: NSColor(cgColor: rgb(color, alpha))!, .paragraphStyle: para]
    let str = NSAttributedString(string: s, attributes: attrs)
    if width > 0 {
        let rect = str.boundingRect(with: NSSize(width: width, height: 1000), options: [.usesLineFragmentOrigin])
        str.draw(with: NSRect(x: x, y: y - rect.height, width: width, height: rect.height), options: [.usesLineFragmentOrigin])
    } else {
        let size = str.size()
        str.draw(at: NSPoint(x: center ? x - size.width / 2 : x, y: y))
    }
    NSGraphicsContext.restoreGraphicsState()
}

func background(_ c: CGContext, _ w: CGFloat, _ h: CGFloat) {
    let rect = CGPath(rect: CGRect(x: 0, y: 0, width: w, height: h), transform: nil)
    shade(c, rect, [0x0B1220, 0x06164D, 0x0A1A55], CGPoint(x: 0, y: 0), CGPoint(x: w, y: h))
    // soft glow
    let g = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                       colors: [rgb(0x1E5BFF, 0.35), rgb(0x1E5BFF, 0)] as CFArray, locations: [0, 1])!
    c.drawRadialGradient(g, startCenter: CGPoint(x: w * 0.85, y: h * 1.05), startRadius: 0,
                         endCenter: CGPoint(x: w * 0.85, y: h * 1.05), endRadius: max(w, h) * 0.75, options: [])
}

let out = URL(fileURLWithPath: CommandLine.arguments[1])
let iconset = out.appendingPathComponent("AppIcon.iconset")
try FileManager.default.createDirectory(at: iconset, withIntermediateDirectories: true)

// macOS iconset
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let px = size * scale
        let c = context(px, px); c.scaleBy(x: CGFloat(px) / 1024, y: CGFloat(px) / 1024); drawLogo(c)
        save(c, iconset.appendingPathComponent("icon_\(size)x\(size)\(scale == 2 ? "@2x" : "").png"))
    }
}
// Windows icon sources (tile fills more of the square on Windows)
for px in [16, 24, 32, 48, 64, 128, 256] {
    let c = context(px, px)
    let k = CGFloat(px) / 896
    c.scaleBy(x: k, y: k); c.translateBy(x: -64, y: -64); drawLogo(c)
    save(c, out.appendingPathComponent("win-icon-\(px).png"))
}
// NSIS welcome/finish image 164x314 (drawn at 2x then downscaled by the build)
do {
    let w = 328, h = 628
    let c = context(w, h, opaque: true); background(c, CGFloat(w), CGFloat(h))
    c.saveGState(); c.translateBy(x: 54, y: 340); c.scaleBy(x: 220.0 / 1024, y: 220.0 / 1024); drawLogo(c); c.restoreGState()
    text(c, "GöyAlma", x: CGFloat(w) / 2, y: 270, size: 40, weight: .bold, center: true)
    text(c, "TTS", x: CGFloat(w) / 2, y: 222, size: 34, weight: .semibold, color: 0xDCEAFF, alpha: 0.85, center: true)
    text(c, "Azərbaycan dilində\nlokal səsləndirmə", x: 24, y: 190, size: 21, color: 0xDCEAFF, alpha: 0.75, center: true, width: CGFloat(w) - 48)
    save(c, out.appendingPathComponent("nsis-welcome.png"))
}
// NSIS header 150x57 (at 2x)
do {
    let w = 300, h = 114
    let c = context(w, h, opaque: true)
    c.setFillColor(rgb(0xFFFFFF)); c.fill(CGRect(x: 0, y: 0, width: w, height: h))
    c.saveGState(); c.translateBy(x: 186, y: 7); c.scaleBy(x: 100.0 / 1024, y: 100.0 / 1024); drawLogo(c); c.restoreGState()
    save(c, out.appendingPathComponent("nsis-header.png"))
}
// DMG background 660x420 @1x and @2x
for scale in [1, 2] {
    let W = 660, H = 420
    let c = context(W * scale, H * scale, opaque: true)
    c.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
    background(c, CGFloat(W), CGFloat(H))
    text(c, "GöyAlma TTS", x: 330, y: 360, size: 26, weight: .bold, center: true)
    text(c, "Azərbaycan dilində lokal səsləndirmə", x: 330, y: 334, size: 13, color: 0xDCEAFF, alpha: 0.75, center: true)
    // arrow between the two icon slots (icons sit at x=170 and x=490, y=200 from top)
    c.setStrokeColor(rgb(0x89BEFF, 0.9)); c.setLineWidth(4); c.setLineCap(.round); c.setLineJoin(.round)
    c.move(to: CGPoint(x: 262, y: 220)); c.addLine(to: CGPoint(x: 398, y: 220)); c.strokePath()
    c.move(to: CGPoint(x: 382, y: 234)); c.addLine(to: CGPoint(x: 398, y: 220)); c.addLine(to: CGPoint(x: 382, y: 206)); c.strokePath()
    text(c, "Proqramı Applications qovluğuna sürükləyin", x: 330, y: 92, size: 14, weight: .semibold, center: true)
    text(c, "İlk açılışda: proqrama sağ klik → «Open» → «Open».\nmacOS icazə verməsə: System Settings → Privacy & Security → «Open Anyway».",
         x: 40, y: 78, size: 11.5, color: 0xDCEAFF, alpha: 0.72, center: true, width: 580)
    save(c, out.appendingPathComponent("dmg-background\(scale == 2 ? "@2x" : "").png"))
}
print("art ok")
