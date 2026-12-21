// In-memory local OCR. No filenames, command-line text or network calls.
import Foundation
import Vision
import ImageIO

let data=FileHandle.standardInput.readDataToEndOfFile()
guard data.count <= 32 * 1024 * 1024, let source=CGImageSourceCreateWithData(data as CFData,nil),
      let image=CGImageSourceCreateImageAtIndex(source,0,nil),
      image.width <= 4000, image.height <= 4000 else {exit(1)}
let request=VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans","en-US"]
request.usesLanguageCorrection=false
let pattern=try NSRegularExpression(pattern:"[0-9０-９][0-9０-９.,，． ]{3,}[0-9０-９]")
try VNImageRequestHandler(cgImage:image,options:[:]).perform([request])
var values=[[String:Any]]()
for obs in (request.results ?? []).prefix(600) {
    guard let top=obs.topCandidates(1).first else {continue}
    let line=top.string
    if line.count > 500 {continue}
    for m in pattern.matches(in:line,range:NSRange(line.startIndex...,in:line)) {
        guard let r=Range(m.range,in:line),
              let box=try? top.boundingBox(for:r) else {continue}
        let b=box.boundingBox
        let item:[String:Any]=["text":String(line[r]),"score":top.confidence,"x":b.minX,"y":1-b.maxY,"w":b.width,"h":b.height,
             "left":String(line[..<r.lowerBound].suffix(12)),"right":String(line[r.upperBound...].prefix(6))]
        values.append(item)
    }
}
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject:values))
