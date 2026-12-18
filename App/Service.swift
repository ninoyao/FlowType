import Foundation

typealias JSON = [String: Any]

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

final class LocalService {
    private let session: URLSession
    private let auth: String
    init() {
        let options = URLSessionConfiguration.ephemeral
        options.connectionProxyDictionary = [:]
        options.urlCache = nil
        options.httpCookieStorage = nil
        options.waitsForConnectivity = false
        options.httpShouldSetCookies = false
        options.httpMaximumConnectionsPerHost = 4
        options.timeoutIntervalForResource = 180
        session = URLSession(configuration: options, delegate: NoRedirect(), delegateQueue: nil)
        let token = (try? String(contentsOf: Files.url(".token"), encoding: .utf8)) ?? ""
        auth = "Bearer " + token.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    func call(_ route: String, json: JSON? = nil, wav: Data? = nil, timeout: Double = 3,
              completion: @escaping (JSON?) -> Void = { _ in }) {
        send(route, json: json, wav: wav, timeout: timeout) { value, _ in completion(value) }
    }
    func send(_ route: String, json: JSON? = nil, wav: Data?, timeout: Double,
              completion: @escaping (JSON?, Bool) -> Void) {
        let data = json.flatMap { try? JSONSerialization.data(withJSONObject: $0) }
        request(route, wav: wav, json: data, timeout: timeout) { data, retry in
            let value = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? JSON }
            completion(value, retry)
        }
    }

    func finish(_ body: FinishRequest, timeout: Double, completion: @escaping (FinishReply?) -> Void) {
        guard let json = try? JSONEncoder().encode(body) else { completion(nil); return }
        request("finish", wav: nil, json: json, timeout: timeout) { data, _ in
            completion(data.flatMap { try? JSONDecoder().decode(FinishReply.self, from: $0) })
        }
    }

    private func request(_ route: String, wav: Data?, json: Data?, timeout: Double,
                         completion: @escaping (Data?, Bool) -> Void) {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:49361/" + route)!)
        request.timeoutInterval = timeout
        request.setValue(auth, forHTTPHeaderField: "Authorization")
        if let body = wav ?? json {
            request.httpMethod = "POST"
            request.setValue(wav != nil ? "audio/wav" : "application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        session.dataTask(with: request) { data, response, error in
            let result = (response as? HTTPURLResponse)?.statusCode == 200 ? data : nil
            let retry = (error as? URLError).map { [.cannotConnectToHost, .networkConnectionLost, .notConnectedToInternet].contains($0.code) } ?? false
            DispatchQueue.main.async { completion(result, retry) }
        }.resume()
    }
}

// One confirmed take. Retain the WAVs only until all segments have succeeded.
// If the local process is down, preserve this take privately for manual retry.
final class Utterance {
    enum Phase { case pending, recording, stopping, recognizing, polishing, pasting }
    var phase: Phase = .pending
    let id = UUID()
    var translating = false
    var editing = false
    var mute = false
    var requestedCueVolume: Double?
    var cueVolume: Double?
    var startedStop = DispatchTime.now()
    var wavs = [Data]()
    var results = [Int:String]()
    var cost = 0
    var expected: Int?
    var recovering = false
    var recovery: URL?
    var failed = false
    var ready: Bool { expected == results.count }
    // DictationTake.popWAV always emits a 44-byte header and mono 16 kHz
    // signed 16-bit PCM. Sum before rounding, ignoring empty final markers.
    var audioMS: Int { wavs.reduce(0) { $0 + max(0, $1.count - 44) } / 32 }
    var elapsed: Int { Int((DispatchTime.now().uptimeNanoseconds - startedStop.uptimeNanoseconds) / 1_000_000) }
    var text: String { Self.join((0..<results.count).compactMap { results[$0] }) }
    static func join(_ parts: [String]) -> String { TranscriptSegments.join(parts) }

    static var pending: [URL] {
        let dirs = (try? FileManager.default.contentsOfDirectory(at: Files.url("pending"), includingPropertiesForKeys: nil)) ?? []
        return dirs.filter { UUID(uuidString: $0.lastPathComponent) != nil }.sorted { $0.path < $1.path }
    }
    func preserve() throws {
        if recovery != nil { return }
        let dir = Files.url("pending").appendingPathComponent(id.uuidString)
        let staging = dir.deletingLastPathComponent().appendingPathComponent("." + id.uuidString)
        let fm = FileManager.default
        try fm.createDirectory(at: staging, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: staging) }
        for (number, wav) in wavs.enumerated() {
            try wav.write(to: staging.appendingPathComponent(String(format: "%08d.wav", number)), options: .atomic)
        }
        if translating { try Data().write(to: staging.appendingPathComponent("translate")) }
        try fm.moveItem(at: staging, to: dir)
        recovery = dir
    }
    func restore(_ dir: URL) throws -> [Data] {
        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
        let values = try files.filter { $0.pathExtension == "wav" }.sorted { $0.path < $1.path }.map { try Data(contentsOf: $0) }
        translating = files.contains { $0.lastPathComponent == "translate" }
        recovery = dir
        return values
    }
}
