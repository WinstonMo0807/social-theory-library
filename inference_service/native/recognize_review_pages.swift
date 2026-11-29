// Produce page-image witnesses for the Mac candidate's damaged-text review.
import AppKit
import CryptoKit
import PDFKit
import Vision

struct ReviewError: Error, CustomStringConvertible {
    let description: String
    init(_ text: String) { description = text }
}
struct Observation: Encodable {
    let text: String
    let confidence: Float
    let bbox: [CGFloat]  // PDF image, normalized coordinates, origin at bottom left
}
struct PageWitness: Encodable {
    let pdfSha256: String
    let page: Int
    let observations: [Observation]
}

func recognize(_ page: PDFPage) throws -> [Observation] {
    let bounds = page.bounds(for: .mediaBox)
    let factor = min(3, 2400 / max(bounds.width, bounds.height))
    let size = CGSize(width: bounds.width * factor, height: bounds.height * factor)
    let image = page.thumbnail(of: size, for: .mediaBox)
    guard let bitmap = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        throw ReviewError("无法打开这页的图像。")
    }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: bitmap, options: [:]).perform([request])
    return (request.results ?? []).compactMap { observation in
        guard let result = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        return Observation(text: result.string, confidence: result.confidence,
                           bbox: [box.minX, box.minY, box.width, box.height])
    }
}

func run() throws {
    let args = CommandLine.arguments
    guard args.count >= 4 else { throw ReviewError("需要 PDF 文件、文件校验值和待核页码。") }
    let bytes = try Data(contentsOf: URL(fileURLWithPath: args[1]), options: .mappedIfSafe)
    let fingerprint = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
    guard fingerprint == args[2], let pdf = PDFDocument(data: bytes) else {
        throw ReviewError("PDF 与所选版本不符。")
    }
    let numbers = try args.dropFirst(3).map { token -> Int in
        guard let n = Int(token), n >= 1, n <= pdf.pageCount else { throw ReviewError("页码超出原文件。") }
        return n
    }
    let encoder = JSONEncoder()
    for n in Set(numbers).sorted() {
        try autoreleasepool {
            guard let page = pdf.page(at: n - 1) else { throw ReviewError("原文件缺少这页。") }
            let witness = PageWitness(pdfSha256: fingerprint, page: n, observations: try recognize(page))
            FileHandle.standardOutput.write(try encoder.encode(witness))
            FileHandle.standardOutput.write(Data([10]))
        }
    }
}

do { try run() } catch {
    FileHandle.standardError.write(Data("\(error)\n".utf8))
    exit(1)
}
