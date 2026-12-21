// Offline OCR for a local reading copy. No source pixels leave this process.
import Foundation
import Vision
import CoreGraphics
import ImageIO

let source = URL(fileURLWithPath: CommandLine.arguments[1])
let indices = CommandLine.arguments[2].split(separator: ",").compactMap { Int($0) }
let isPDF = source.pathExtension == "pdf"
let document = isPDF ? CGPDFDocument(source as CFURL) : nil

func raster(_ number: Int) -> CGImage? {
    if !isPDF {
        guard let image = CGImageSourceCreateWithURL(source as CFURL, nil) else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 2200
        ]
        return CGImageSourceCreateThumbnailAtIndex(image, 0, options as CFDictionary)
    }
    guard let page = document?.page(at: number) else { return nil }
    let box = page.getBoxRect(.cropBox)
    guard box.width.isFinite, box.height.isFinite, box.width > 0, box.height > 0 else { return nil }
    let ratio = 2000.0 / max(box.width, box.height)
    let rotated = abs(page.rotationAngle) % 180 == 90
    let w = max(1, Int((rotated ? box.height : box.width) * ratio))
    let h = max(1, Int((rotated ? box.width : box.height) * ratio))
    guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                              space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
    let frame = CGRect(x: 0, y: 0, width: w, height: h)
    ctx.setFillColor(CGColor(gray: 1, alpha: 1))
    ctx.fill(frame)
    ctx.concatenate(page.getDrawingTransform(.cropBox, rect: frame, rotate: 0, preserveAspectRatio: true))
    ctx.drawPDFPage(page)
    return ctx.makeImage()
}
for n in indices {
    autoreleasepool {
        guard let image = raster(n) else { return }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
        request.usesLanguageCorrection = false
        do {
            try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
            let lines = (request.results ?? []).compactMap { observation -> String? in
                guard let t = observation.topCandidates(1).first, t.confidence >= 0.6 else { return nil }
                return t.string
            }
            let row: [String: Any] = ["page": n, "text": lines.joined(separator: "\n")]
            let data = try JSONSerialization.data(withJSONObject: row)
            FileHandle.standardOutput.write(data)
            FileHandle.standardOutput.write(Data([10]))
        } catch { /* Caller marks unreadable pages explicitly. */ }
    }
}
