import Foundation

public struct WritingRule: Codable, Equatable {
    public var kind, key, value: String
    public init(_ kind: String, _ key: String, _ value: String) {
        self.kind = kind
        self.key = key
        self.value = value
    }
}

public struct WritingProfile: Codable {
    public var version = 1
    public var rules: [WritingRule] = []
    public var lists = false
    public var paragraphs = false
    public var coding = false
    public var active = ""
    public var vocabulary: [String]?
    public init() {}

    public func validate() throws {
        let kinds = ["replace","snippet","glossary","mode","app","project"]
        guard version == 1, rules.count <= 1000, active.count <= 120,
              vocabulary?.allSatisfy({ !$0.isEmpty && $0.count <= 48 && !$0.contains("\0") && !$0.contains("<|") && !$0.contains("|>") }) ?? true,
              rules.allSatisfy({ rule in
                  kinds.contains(rule.kind) && !rule.key.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
                  !rule.value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
                  rule.key.unicodeScalars.count <= 120 && rule.value.unicodeScalars.count <= 4000 &&
                  !rule.key.contains(where: \.isNewline) && !(rule.key + rule.value).contains("\0")
              }) else { throw CocoaError(.fileReadCorruptFile) }
    }

    public mutating func add(_ rule: WritingRule) {
        rules.removeAll { $0.kind == rule.kind && $0.key.lowercased() == rule.key.lowercased() }
        rules.append(rule)
    }

    public func expand(_ text: String) -> String {
        let trigger = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "。.!！?？,，")).lowercased()
        if let snippet = rules.last(where: { $0.kind == "snippet" && $0.key.lowercased() == trigger }) {
            return snippet.value
        }
        let sorted = rules.filter { $0.kind == "replace" }.sorted { $0.key.count > $1.key.count }
        var result = "", start = text.startIndex
        func word(_ c: Character) -> Bool { c.isASCII && (c.isLetter || c.isNumber || c == "_") }
        while start < text.endIndex {
            let hit = sorted.lazy.compactMap { rule -> (String.Index, String)? in
                guard let match = text.range(of: rule.key, options: [.anchored, .caseInsensitive],
                                            range: start..<text.endIndex) else { return nil }
                if start > text.startIndex && word(text[start]) && word(text[text.index(before: start)]) { return nil }
                if match.upperBound < text.endIndex && word(text[match.upperBound]) &&
                    word(text[text.index(before: match.upperBound)]) { return nil }
                return (match.upperBound, rule.value)
            }.first
            if result.utf8.count > 64000 { return text }
            if let hit { start = hit.0; result += hit.1 }
            else { result.append(text[start]); start = text.index(after: start) }
        }
        return result
    }
}
