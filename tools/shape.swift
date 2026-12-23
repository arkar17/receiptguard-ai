// Render a batch of isolated single-script labels to fixed grayscale strips.
// Detect fallback per glyph run, including a nominally available but wrong font.
import Foundation
import CoreText
import CoreGraphics

struct Label: Decodable {
    let text: String
    let size: Int
    let myanmar: Bool
}

enum RenderError: Error { case font, glyph, shaping, context }

func render(_ label: Label, probe: Bool = false) throws {
    let name = label.myanmar ? "NotoSansMyanmar-Regular" : "ArialMT"
    let font = CTFontCreateWithName(name as CFString, CGFloat(label.size), nil)
    let string = NSAttributedString(string: label.text, attributes: [
        NSAttributedString.Key(kCTFontAttributeName as String): font
    ])
    let line = CTLineCreateWithAttributedString(string)
    var indices: [CFIndex] = []
    for run in CTLineGetGlyphRuns(line) as! [CTRun] {
        let attrs = CTRunGetAttributes(run) as NSDictionary
        let actual = attrs[kCTFontAttributeName] as! CTFont
        guard CTFontCopyPostScriptName(actual) as String == name else { throw RenderError.font }
        let count = CTRunGetGlyphCount(run)
        var glyphs = [CGGlyph](repeating: 0, count: count)
        CTRunGetGlyphs(run, CFRange(), &glyphs)
        guard !glyphs.contains(0) else { throw RenderError.glyph }
        var offsets = [CFIndex](repeating: 0, count: count)
        CTRunGetStringIndices(run, CFRange(), &offsets)
        indices += offsets
    }
    if probe {
        // U+1000 U+1031 must visually place the vowel before the base.
        guard indices == [1, 0] else { throw RenderError.shaping }
        return
    }
    let width = 960, height = 100
    guard let context = CGContext(data: nil, width: width, height: height,
        bitsPerComponent: 8, bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
        bitmapInfo: CGImageAlphaInfo.none.rawValue) else { throw RenderError.context }
    context.setFillColor(gray: 1, alpha: 1)
    context.fill(CGRect(x: 0, y: 0, width: width, height: height))
    context.setFillColor(gray: 0, alpha: 1)
    context.setShouldSmoothFonts(false)
    context.textPosition = CGPoint(x: 12, y: 38)
    CTLineDraw(line, context)
    guard let data = context.data else { throw RenderError.context }
    FileHandle.standardOutput.write(Data(bytes: data, count: width * height))
}

do {
    try render(Label(text: "ကေ", size: 32, myanmar: true), probe: true)
    let input = FileHandle.standardInput.readDataToEndOfFile()
    for label in try JSONDecoder().decode([Label].self, from: input) {
        try render(label)
    }
} catch {
    FileHandle.standardError.write(Data("CoreText validation failed: \(error)\n".utf8))
    exit(1)
}
