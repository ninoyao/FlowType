import Foundation

// Shared with future app and keyboard targets. No access to files, identity,
// UI, network, microphone or other apps. Callers explicitly supply context.
public enum DictationMode: String, Codable, Sendable {
    case dictate, translate
}

public enum WritingSurface: String, Codable, Sendable {
    case general, chat, developer, email
}

public struct FinishRequest: Encodable, Sendable {
    public let id: UUID
    public let mode: DictationMode
    public let raw: String
    public let context: [String: String]
    public let asrMS: Int
    public let elapsedMS: Int
    public let audioMS: Int?
    public let benchmark: Bool
    public let schema = 1

    private enum CodingKeys: String, CodingKey {
        case id, mode, raw, context, benchmark, schema
        case asrMS = "asr_ms", elapsedMS = "elapsed_ms", audioMS = "audio_ms"
    }

    public init(id: UUID, mode: DictationMode, raw: String, surface: WritingSurface = .general,
                context: [String: String] = [:], asrMS: Int, elapsedMS: Int, audioMS: Int? = nil,
                benchmark: Bool = false) {
        self.id = id
        self.mode = mode
        self.raw = raw
        self.asrMS = asrMS
        self.elapsedMS = elapsedMS
        self.audioMS = audioMS
        self.benchmark = benchmark
        var limited = ["style": surface.rawValue]
        if let app = context["app"] { limited["app"] = String(app.prefix(60)) }
        if let title = context["title"] { limited["title"] = String(title.prefix(120)) }
        if let before = context["before"] { limited["before"] = String(before.suffix(480)) }
        if let ocr = context["ocr"] { limited["ocr"] = String(ocr.suffix(1200)) }
        self.context = limited
    }
}

public struct FinishReply: Decodable, Sendable {
    public let status: String
    public let output: String
    public let polishMS: Int

    private enum CodingKeys: String, CodingKey {
        case status, output
        case polishMS = "polish_ms"
    }

    public func insertion(for request: FinishRequest) -> String? {
        if status == "duplicate" { return nil }
        return output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? request.raw : output
    }

    public func usedFallback(for mode: DictationMode) -> Bool {
        if mode == .translate { return status != "ok" }
        return !["ok", "raw", "fast", "offline", "snippet"].contains(status)
    }
}

public enum TranscriptSegments {
    // The recorder must order its segments before calling this method.
    public static func join(_ parts: [String]) -> String {
        var text = ""
        for part in parts {
            let item = part.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !item.isEmpty else { continue }
            if let a = text.last, let b = item.first,
               a.isASCII && b.isASCII && (a.isLetter || a.isNumber || ".,!?;:)".contains(a)) && (b.isLetter || b.isNumber) {
                text += " "
            }
            text += item
        }
        return text
    }
}
