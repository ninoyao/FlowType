import AppKit
import SwiftUI
import SQLite3

#if FLOWTYPE_PREVIEW
@main struct HubTests {
    private static func checkPolishing() throws {
        // FLOWTYPE_PREVIEW keeps both files in a unique temporary directory.
        defer {
            for name in ["config.json", "keys.json"] { try? FileManager.default.removeItem(at: Files.url(name)) }
        }
        try Files.store(["custom_config": "keep", "polish_level": "unknown"], "config.json")
        var prefs = Preferences()
        precondition(prefs.polishLevel == "natural" && prefs.appStyle && prefs.fastPath && prefs.learnFillers)
        prefs.appStyle = false
        prefs.fastPath = false
        prefs.learnFillers = false
        for level in Preferences.polishLevels {
            prefs.polishLevel = level
            try prefs.save()
            let stored = Files.dictionary("config.json")
            precondition(stored["custom_config"] as? String == "keep")
            precondition(stored["polish_level"] as? String == level)
            for key in ["app_style", "fast_path", "learn_fillers"] {
                precondition(stored[key] as? Bool == false)
            }
            precondition(Preferences() == prefs)
        }
        for preset in PolishPreset.allCases {
            preset.apply(to: &prefs)
            precondition(PolishPreset(prefs) == preset)
        }
        PolishPreset.deepseek.apply(to: &prefs)
        let deepseek = prefs.endpoint
        let previous = [deepseek: "old-example", Preferences.localQwenURL: "other-server"]
        try Files.store(previous, "keys.json")
        var changes = ModelKeyChanges()
        changes.enter("new-example", for: deepseek)
        PolishPreset.localQwen.apply(to: &prefs)
        precondition(prefs.provider == "openai" && prefs.model == "local-qwen3")
        precondition(prefs.endpoint == "http://127.0.0.1:49362/v1" && prefs.usesLocalQwen)
        precondition(changes.value(prefs.endpoint).isEmpty)
        try changes.save(for: prefs)
        changes.enter("ignored-example", for: prefs.endpoint)
        try changes.save(for: prefs)
        precondition(Files.dictionary("keys.json") as? [String:String] == previous)
        try prefs.save()
        precondition(PolishPreset(Preferences()) == .localQwen)
        prefs.base += "/"
        precondition(prefs.usesLocalQwen)
        // A custom model may use the same local port with its own API key.
        // Switching to the experimental preset must not store that draft.
        prefs.model = "another-model"
        precondition(PolishPreset(prefs) == .custom && changes.hasKey(prefs.endpoint))
        changes.enter("custom-draft", for: prefs.endpoint)
        PolishPreset.localQwen.apply(to: &prefs)
        try changes.save(for: prefs)
        precondition(Files.dictionary("keys.json") as? [String:String] == previous)
        changes.clearDraft()
        precondition(changes.value(prefs.endpoint).isEmpty)
        prefs.base = "https://example.com/v1"
        precondition(!prefs.usesLocalQwen && PolishPreset(prefs) == .custom)
        try changes.save(for: prefs)
        precondition(Files.dictionary("keys.json") as? [String:String] == previous)
        changes.enter("custom-example", for: prefs.endpoint)
        changes.remove(deepseek)
        try changes.save(for: prefs)
        let stored = Files.dictionary("keys.json") as? [String:String]
        precondition(stored == [Preferences.localQwenURL: "other-server", prefs.endpoint: "custom-example"])
        for code in ["zh-Hans", "en"] {
            L10n.apply(code)
            precondition(Preferences.polishLevels.map(L10n.polishTitle) ==
                         (code == "en" ? ["Verbatim", "Natural", "Concise"] : ["原样", "自然", "精简"]))
            let notes = LearningNotes(["fillers": ["就是说", "you know"]])
            precondition(notes.fillers == ["就是说", "you know"])
        }
        L10n.apply("zh-Hans")
    }

    @MainActor static func render<V: View>(_ screen: V, as name: String, size: CGSize? = nil, dark: Bool = false) throws {
        let host = NSHostingController(rootView: screen)
        host.sizingOptions = size == nil ? [.preferredContentSize, .intrinsicContentSize] : []
        let win = HubWindow(contentViewController: host)
        win.styleMask = [.closable, .titled, .fullSizeContentView]
        win.titleVisibility = .hidden
        win.titlebarAppearsTransparent = true
        win.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        win.setContentSize(size ?? host.view.fittingSize)
        win.alphaValue = 0
        win.ignoresMouseEvents = true
        win.orderFrontRegardless()
        RunLoop.main.run(until: Date().addingTimeInterval(0.23))
        let v = host.view
        v.layoutSubtreeIfNeeded()
        guard let bitmap = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { fatalError("Missing surface") }
        v.cacheDisplay(in: v.bounds, to:bitmap)
        let png = try bitmap.representation(using: .png, properties: [:]).unwrap()
        precondition(png.count > 5000 && v.bounds.width > 450)
        try png.write(to: URL(fileURLWithPath: ".build/hub-\(name).png"))
        win.orderOut(nil)
    }
    @MainActor static func main() throws {
        try FileManager.default.createDirectory(at: Files.home, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: Files.home) }
        try checkPolishing()
        if CommandLine.arguments.contains("--settings-only") {
            print("PASS polishing settings, preset selection and endpoint-scoped credentials")
            return
        }
        let app = NSApplication.shared
        _ = app.setActivationPolicy(.accessory)
        app.finishLaunching()
        var profile = WritingProfile()
        profile.add(WritingRule("replace", "Data Bricks", "Databricks"))
        try WritingTools.save(profile)
        let savedProfile = try WritingTools.profile()
        precondition(savedProfile.rules == profile.rules)
        try render(WritingEditor(key: "Data Bricks", value: "Databricks"), as: "writing")
        let model = HubModel(Preferences())
        precondition(model.prefs.vocabulary.isEmpty)
        precondition(L10n.resolve("system", preferred: ["en-US", "zh-Hans-FI"]) == "en")
        precondition(L10n.resolve("system", preferred: ["zh_CN", "en"]) == "zh-Hans")
        precondition(L10n.resolve("system", preferred: ["fi", "zh-TW"]) == "zh-Hans")
        precondition(L10n.resolve("zh-Hans", preferred: ["en"]) == "zh-Hans")
        precondition(L10n.resolve("en", preferred: ["zh_CN"]) == "en")
        precondition(L10n.resolve("system", preferred: []) == "en")
        var prefs = model.prefs
        prefs.language = "zh-Hans"
        prefs.microphone = "demo"
        prefs.vocabulary = ["FlowType", "SwiftUI", "Apple Silicon"]
        prefs.dual = true
        try model.commit(prefs)
        precondition(Preferences() == prefs)
        model.ready = true; model.online = true
        model.devices = [MicSource(id: "demo", name: "USB Microphone")]
        model.mic = ""
        model.level = { 0.6 }
        model.notes = LearningNotes(["hotwords":["Qwen", "FlowType"], "preferences":["中英文之间留空格"],
                                     "fillers":["就是说", "you know"], "samples":3, "edits":1])
        var db: OpaquePointer?
        precondition(sqlite3_open(Files.url("history.sqlite3").path, &db) == SQLITE_OK)
        precondition(sqlite3_exec(db, """
            CREATE TABLE history(id TEXT,created REAL,raw TEXT,output TEXT,final TEXT,mode TEXT,status TEXT,
                                 asr_ms INTEGER,total_ms INTEGER,ax_confirmed INTEGER,audio_ms INTEGER);
            INSERT INTO history VALUES('1',\(Date().timeIntervalSince1970-40),'明天下午三点开会','明天下午三点开会。','明天下午四点开会。','dictate','ok',192,278,1,3450);
            INSERT INTO history VALUES('2',\(Date().timeIntervalSince1970-145),'今天测试一下 FlowType。','今天测试一下 FlowType。',NULL,'dictate','offline',171,254,1,3690);
            INSERT INTO history VALUES('3',\(Date().timeIntervalSince1970-86400),'周一见','See you on Monday.',NULL,'translate','ok',165,509,1,1120);
            """, nil, nil, nil) == SQLITE_OK)
        sqlite3_close(db)
        model.summary = try model.store.summary()
        precondition(model.summary.count == 3 && model.summary.medianMS == 278)
        precondition(model.summary.audioMS == 8260 && model.summary.charactersPerMinute != nil)
        precondition(Overview.duration(0).0 == "—" && Overview.duration(3680000).1 == "小时 1 分")
        for code in ["zh-Hans", "en"] {
            prefs.language = code
            try model.commit(prefs)
            precondition(L10n.code == code && Preferences().language == code)
            precondition(model.notes.words == ["Qwen", "FlowType"])
            precondition(model.notes.fillers == ["就是说", "you know"])
            precondition(model.notes.preferences.first == L("中英文之间留空格", "Add spaces between Chinese and English."))
            precondition(HubPage.activity.title == L("历史记录", "History"))
            model.page = .overview
            let prefix = code == "en" ? "en-" : ""
            let normal = CGSize(width: 1170, height: 775)
            try render(HubView(model: model), as: prefix + "home", size: normal)
            model.prefs.appearance = "dark"
            try render(HubView(model: model), as: prefix + "dark", size: CGSize(width: 925, height: 630), dark: true)
            model.prefs.appearance = "system"
            model.page = .activity
            try render(HubView(model: model), as: prefix + "history", size: normal)
            model.page = .lexicon
            try render(HubView(model: model), as: prefix + "terms", size: normal)
            for option in OptionsTab.allCases {
                model.optionTab = option
                try render(OptionsView(model: model), as: prefix + "\(option)")
            }
            try render(AddWords(model: model), as: prefix + "add")
        }
        prefs.language = "zh-Hans"
        try model.commit(prefs)
        precondition(!L10n.english && HubPage.lexicon.title == "词典")
        print("PASS language switch, isolated preferences, home, dark mode, library, dictionary, new terms and four settings pages")
    }
}
private extension Optional {
    func unwrap() throws -> Wrapped {
        guard let self else { throw CocoaError(.fileReadUnknown) }
        return self
    }
}
#endif
