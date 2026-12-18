import Foundation

struct Handoff: Codable {
    let version: Int
    let id: UUID
    let expires: Date
    let text: String
    static var file: URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: "group.local.flowtype.mobile")?
            .appendingPathComponent("pending.json")
    }
    static func read() -> Self? {
        guard let file, let data = try? Data(contentsOf: file),
              let value = try? JSONDecoder().decode(Self.self, from: data),
              value.version == 1, value.expires > Date(), value.expires.timeIntervalSinceNow <= 120,
              !value.text.isEmpty, value.text.count <= 8000 else { return nil }
        return value
    }
}
