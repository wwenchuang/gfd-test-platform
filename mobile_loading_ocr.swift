// Local Vision recognition for the mobile page-loading probe. No remote OCR.
import Foundation
import Vision

for filename in CommandLine.arguments.dropFirst() {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.usesLanguageCorrection = false
    do {
        try VNImageRequestHandler(url: URL(fileURLWithPath: filename)).perform([request])
        let rows = (request.results ?? []).compactMap { observation -> [String: Any]? in
            guard let text = observation.topCandidates(1).first?.string else { return nil }
            let box = observation.boundingBox
            return ["text": text, "x": box.midX, "y": 1 - box.midY,
                    "bounds": [box.minX, 1 - box.maxY, box.maxX, 1 - box.minY]]
        }
        let data = try JSONSerialization.data(withJSONObject: rows)
        print(String(decoding: data, as: UTF8.self))
    } catch {
        FileHandle.standardError.write(Data("OCR unavailable\n".utf8))
        exit(2)
    }
}
