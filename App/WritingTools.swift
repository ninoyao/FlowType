import SwiftUI
import UniformTypeIdentifiers

enum WritingTools {
    static let path = "writing.json"
    static var panel: NSWindow?
    static var key: String { UserDefaults.standard.string(forKey: "editShortcut") ?? "" }

    static func profile() throws -> WritingProfile {
        guard FileManager.default.fileExists(atPath: Files.url(path).path) else { return WritingProfile() }
        return try read(Files.url(path))
    }
    static func read(_ url: URL) throws -> WritingProfile {
        guard try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0 <= 8_000_000 else {
            throw CocoaError(.fileReadTooLarge)
        }
        let p = try JSONDecoder().decode(WritingProfile.self, from: Data(contentsOf: url))
        try p.validate()
        return p
    }
    static func save(_ p: WritingProfile) throws {
        try p.validate()
        let data = try JSONEncoder().encode(p)
        guard data.count <= 8_000_000 else { throw CocoaError(.fileWriteOutOfSpace) }
        try data.write(to: Files.url(path), options: .atomic)
    }
    static func show(_ from: String = "", _ to: String = "") {
        if let panel, panel.isVisible {
            if !from.isEmpty {
                NotificationCenter.default.post(name: .writingDraft, object: [from, to])
            }
            panel.makeKeyAndOrderFront(nil)
            return
        }
        let w = NSWindow(contentViewController: NSHostingController(rootView: WritingEditor(key: from, value: to)))
        w.title = L("写作工具", "Writing tools")
        w.isReleasedWhenClosed = false
        w.center()
        panel = w
        NSApp.activate()
        w.makeKeyAndOrderFront(nil)
    }
    static func news() {
        let alert = NSAlert()
        alert.messageText = L("FlowType 1.4 更新说明", "What’s new in FlowType 1.4")
        alert.informativeText = L("""
        在「词典 → 写作工具」添加指定纠错、快捷短语、翻译术语和写作模式。历史记录可直接添加纠错。

        开启列表、分段或编程模式。选中一段文字，用自选快捷键口述修改要求，预览后再替换。

        普通听写仍可离线使用。启用云模型后，语音编辑会发送所选文字和指令。
        """, """
        Open Dictionary → Writing tools to add replacements, snippets, translation terms and writing modes. Save corrections from History.

        Try lists, paragraphs and coding rules. Enable an edit shortcut, select text and speak an instruction. Review before replacing.

        Dictation still works offline. Cloud editing sends selected text and the instruction to your provider.
        """)
        alert.runModal()
    }
}

struct WritingEditor: View {
    @State var key: String
    @State var value: String
    @State private var p = WritingProfile()
    @State private var kind = "replace"
    @State private var message = ""
    @State private var locked = false
    @State private var shortcut = WritingTools.key
    private var kinds: [(String,String,String)] { [
        ("replace", L("指定纠错","Replacement"), "Data Bricks → Databricks"),
        ("snippet", L("快捷短语","Snippet"), L("单独说出触发词，插入整段内容","Speak the trigger alone to insert a template")),
        ("glossary", L("翻译术语","Translation"), "皇室战争 → Clash Royale"),
        ("mode", L("写作模式","Mode"), L("模式名称 → 风格提示词（需要文字模型）","Mode name → style prompt (requires a text model)")),
        ("app", L("应用规则","App"), L("应用名 → 模式名称，如 Slack → Brief","App name → mode name, e.g. Slack → Brief")),
        ("project", L("项目词汇","Project"), "player ID → player_id")
    ] }
    private func attempt(_ work: () throws -> Void) {
        do { try work() } catch { message = L("无法读写，请检查格式和长度。","Check the format, size and file permissions.") }
    }
    private func save(_ copy: WritingProfile) {
        attempt {
            try WritingTools.save(copy)
            p = copy
            message = L("已保存，下次听写生效","Saved for your next dictation")
        }
    }
    private func add() {
        let rule = WritingRule(kind, key.trimmingCharacters(in: .whitespacesAndNewlines),
                               value.trimmingCharacters(in: .whitespacesAndNewlines))
        var next = p
        next.add(rule)
        save(next)
        if p.rules.last == rule { key = ""; value = "" }
    }
    private func load(_ project: Bool, sync: Bool = false) {
        let dialog = NSOpenPanel()
        dialog.allowsMultipleSelection = project
        if !project { dialog.allowedContentTypes = [.json] }
        guard dialog.runModal() == .OK, let url = dialog.url else { return }
        attempt {
            var next = p
            if project {
                for file in dialog.urls {
                    let name = file.lastPathComponent
                    next.add(WritingRule("project", name.replacingOccurrences(of: ".", with: " dot ")
                        .replacingOccurrences(of: "_", with: " "), name))
                }
            } else {
                let imported = try WritingTools.read(url)
                let prompt = NSAlert()
                prompt.messageText = L("合并 \(imported.rules.count) 条规则？","Merge \(imported.rules.count) rules?")
                prompt.informativeText = L("同名规则将更新。仅导入可信文件，提示词和模板可能影响输出。","Matching rules will be updated. Import only trusted files. Prompts and templates can change output.")
                if sync {
                    prompt.informativeText = L("仅选择你信任的同步文件。文件中的同名规则和选项优先。合并后的本机词典、短语和提示词也会写回该文件。","Use a trusted sync file. File rules and options win conflicts. This writes your merged dictionary, snippets and prompts back to the file.")
                }
                prompt.addButton(withTitle: sync ? L("同步","Sync") : L("合并","Merge"))
                prompt.addButton(withTitle: L("取消","Cancel"))
                guard prompt.runModal() == .alertFirstButtonReturn else { return }
                for rule in imported.rules { next.add(rule) }
                if sync {
                    next.lists = imported.lists
                    next.paragraphs = imported.paragraphs
                    next.active = imported.active
                    next.coding = imported.coding
                }
                try next.validate()
                if let words = imported.vocabulary {
                    var prefs = Preferences()
                    prefs.vocabulary = TermList.merge(words, into: prefs.vocabulary)
                    try prefs.save()
                    NotificationCenter.default.post(name: .writingVocabulary, object: nil)
                }
            }
            try WritingTools.save(next)
            p = next
            if sync {
                try writeExport(next, url)
                message = L("已同步","Synced")
            } else { message = L("已合并","Merged") }
        }
    }
    private func writeExport(_ profile: WritingProfile, _ url: URL) throws {
        var copy = profile
        copy.vocabulary = Preferences().vocabulary
        let data = try JSONEncoder().encode(copy)
        guard data.count <= 8000000 else { throw CocoaError(.fileWriteOutOfSpace) }
        try data.write(to: url, options: .atomic)
    }
    private func export() {
        let dialog = NSSavePanel()
        dialog.nameFieldStringValue = "FlowType-writing.json"
        guard dialog.runModal() == .OK, let url = dialog.url else { return }
        attempt {
            try writeExport(p, url)
            message = L("已导出词典和规则","Exported dictionary and rules")
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(L("写作工具","Writing tools")).font(.title.bold())
                Spacer()
                Button(L("同步文件","Sync file")) { load(false, sync: true) }
                Button(L("导入","Import")) { load(false) }
                Button(L("导出词典和规则","Export dictionary & rules"), action: export)
            }
            Picker("", selection: $kind) {
                ForEach(kinds, id: \.0) { item in Text(item.1).tag(item.0) }
            }.labelsHidden().pickerStyle(.segmented).onChange(of: kind) { key = ""; value = "" }
            HStack {
                Text(kinds.first { $0.0 == kind }?.2 ?? "").foregroundStyle(.secondary)
                Spacer()
                if kind == "project" { Button(L("从文件名添加","Add filenames")) { load(true) } }
            }
            TextField(L("触发词或名称","Trigger or name"), text: $key).textFieldStyle(.roundedBorder)
            TextEditor(text: $value).font(.body).frame(height: 65).padding(5)
                .background(.background, in: RoundedRectangle(cornerRadius: 6))
            HStack {
                Text(message).foregroundStyle(.secondary)
                Spacer()
                Button(L("添加或更新","Add or update"), action: add).buttonStyle(.borderedProminent)
                    .disabled(key.isEmpty || value.isEmpty)
            }
            List {
                ForEach(p.rules.indices.filter { p.rules[$0].kind == kind }, id: \.self) { i in
                    let r = p.rules[i]
                    HStack {
                        Text(r.key).frame(width: 175, alignment: .leading)
                        Image(systemName: "arrow.right").foregroundStyle(.secondary)
                        Text(r.value).lineLimit(1)
                        Spacer()
                        Button(L("编辑","Edit")) { key = r.key; value = r.value }
                        Button(role: .destructive) {
                            var next = p
                            next.rules.remove(at: i)
                            save(next)
                        } label: { Image(systemName: "trash") }
                    }.buttonStyle(.borderless)
                }
            }.frame(height: 140)
            HStack {
                Toggle(L("编号列表","Lists"), isOn: $p.lists)
                Toggle(L("分段","Paragraphs"), isOn: $p.paragraphs)
                Toggle(L("开发工具编程规则","Coding in IDEs"), isOn: $p.coding)
                Spacer()
                Picker(L("默认模式","Default mode"), selection: $p.active) {
                    Text(L("标准","Standard")).tag("")
                    ForEach(p.rules.filter { $0.kind == "mode" }, id: \.key) { Text($0.key).tag($0.key) }
                }.frame(width: 210)
            }
            HStack {
                Picker(L("语音编辑","Voice edit"), selection: $shortcut) {
                    Text(L("关闭","Off")).tag("")
                    ForEach(["E","J","K"], id: \.self) { Text("⌃ ⌘ " + $0).tag($0) }
                }.frame(width: 180)
                Spacer()
                Button(L("保存选项","Save options")) {
                    UserDefaults.standard.set(shortcut, forKey: "editShortcut")
                    save(p)
                }
            }
            Text(L("选中文字，按编辑快捷键说出指令，再按一次。云端编辑会发送所选文字和指令。原样听写跳过规则。","Select text, press the edit shortcut, speak and press again. Cloud edits send the selection and instruction. Verbatim skips rules."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }.padding(22).frame(width: 670).background(Color(nsColor: .windowBackgroundColor)).disabled(locked)
        .onReceive(NotificationCenter.default.publisher(for: .writingDraft)) { note in
            guard let draft = note.object as? [String], draft.count == 2 else { return }
            kind = "replace"
            DispatchQueue.main.async { key = draft[0]; value = draft[1] }
        }
        .onReceive(NotificationCenter.default.publisher(for: .writingUpdated)) { _ in
            attempt { p = try WritingTools.profile() }
        }
        .onAppear {
            do { p = try WritingTools.profile() }
            catch { locked = true; message = L("规则文件损坏，已阻止覆盖","Invalid rules file. Overwrite disabled.") }
        }
    }
}
extension Notification.Name {
    static let writingVocabulary = Notification.Name("FlowTypeWritingVocabulary")
    static let writingUpdated = Notification.Name("FlowTypeWritingUpdated")
    static let writingDraft = Notification.Name("FlowTypeWritingDraft")
}
