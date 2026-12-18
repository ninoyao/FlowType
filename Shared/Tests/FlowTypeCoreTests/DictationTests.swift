import Foundation
import FlowTypeCore

// Runnable with Command Line Tools alone, including installations without XCTest.
@main struct DictationTests {
    static func main() throws {
        var p = WritingProfile()
        p.add(WritingRule("replace","Data","Other"))
        p.add(WritingRule("replace","Data Bricks","Databricks"))
        p.add(WritingRule("snippet","hello","Line one\nLine two"))
        try p.validate()
        equal(p.expand("在data bricks看DataSet"), "在Databricks看DataSet")
        equal(p.expand("Hello。"), "Line one\nLine two")
        equal(p.expand("hello world"), "hello world")
        testSegments()
        try testWireFormat()
        try testRecovery()
        print("PASS shared core request, reply, fallback, context boundaries and segment join")
    }
    static func equal<T: Equatable>(_ a: T, _ b: T) { precondition(a == b) }
    static func testSegments() {
        equal(TranscriptSegments.join([" hello ", " ", "world", "！", "明天", "见"]), "hello world！明天见")
    }

    static func testWireFormat() throws {
        let request = FinishRequest(id: UUID(), mode: .dictate, raw: "你好", surface: .chat,
                                    context: ["before": String(repeating: "A", count: 500), "token": "ignored",
                                              "style": "untrusted"], asrMS: 25, elapsedMS: 70)
        let object = try JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as! [String: Any]
        equal(object["schema"] as? Int, 1)
        equal(object["asr_ms"] as? Int, 25)
        equal(object["elapsed_ms"] as? Int, 70)
        precondition(object["audio_ms"] == nil)
        equal(object["context"] as? [String:String], ["before": String(repeating: "A", count: 480), "style": "chat"])
    }

    static func testRecovery() throws {
        let req = FinishRequest(id: UUID(), mode: .dictate, raw: "ok", asrMS: 0, elapsedMS: 0)
        func reply(_ status: String) throws -> FinishReply {
            try JSONDecoder().decode(FinishReply.self, from: Data("""
            {"output":"","polish_ms":1,"status":"\(status)"}
            """.utf8))
        }
        equal(try reply("error").insertion(for: req), "ok")
        equal(try reply("duplicate").insertion(for: req), nil)
        equal(try reply("fast").usedFallback(for: .dictate), false)
        equal(try reply("offline").usedFallback(for: .translate), true)
        equal(try reply("guarded").usedFallback(for: .dictate), true)
    }
}
