import SwiftUI
import UniformTypeIdentifiers

private struct SearchBox: View {
    @Binding var text: String
    @FocusState private var active: Bool
    private let placeholder = L("搜索", "Search")
    var body: some View {
        HStack(spacing: 8) {
            Button { active = true } label: { Image(systemName: "magnifyingglass") }
                .buttonStyle(.plain).keyboardShortcut("f", modifiers: .command).accessibilityLabel(placeholder)
            TextField(placeholder, text: $text).textFieldStyle(.plain).focused($active)
                .foregroundStyle(.primary)
            if !text.isEmpty {
                Button { text = "" } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).accessibilityLabel(L("清除搜索", "Clear Search"))
            }
        }.foregroundStyle(.secondary).padding(.horizontal, 10).frame(width: L10n.english ? 168 : 190, height: 32)
            .background(Color.panelTint, in: RoundedRectangle(cornerRadius: 9))
            .overlay(RoundedRectangle(cornerRadius: 9).stroke(active ? Color.flowBlue.opacity(0.7) : .clear))
    }
}

private struct FilterStrip: View {
    let labels: [(String, String)]
    @Binding var selected: String
    @Binding var query: String
    var body: some View {
        HStack(spacing: 4) {
            ForEach(labels, id: \.0) { tag, title in
                Button {
                    selected = tag
                } label: {
                    Text(title).font(.system(size: 13, weight: selected == tag ? .medium : .regular))
                        .lineLimit(1).padding(.horizontal, L10n.english ? 9 : 12).frame(height: 30)
                        .foregroundStyle(Color.primary.opacity(selected == tag ? 1 : 0.60))
                        .background(Color.primary.opacity(selected == tag ? 0.065 : 0), in: Capsule())
                        .contentShape(Capsule())
                }.buttonStyle(.plain).accessibilityAddTraits(selected == tag ? .isSelected : [])
            }
            Spacer()
            SearchBox(text: $query)
        }
    }
}

private struct Transcript: View {
    let item: DictationRecord
    let copy: (String) -> Void
    @Environment(\.locale) private var locale
    @State private var expanded = false
    @State private var hovering = false
    private var display: String { item.final ?? item.output }
    private var timeWidth: CGFloat { L10n.english ? 70 : 46 }
    private var time: String {
        let style: Date.FormatStyle = L10n.english ? .dateTime.hour().minute() :
            .dateTime.hour(.twoDigits(amPM: .omitted)).minute()
        return item.created.formatted(style.locale(locale))
    }
    private var badges: String {
        var result = [String]()
        if item.mode == "translate" {
            result.append(item.status == "ok" ? L("译英", "Translated to English") :
                L("翻译未完成 · 原稿", "Translation unavailable · Original transcript"))
        }
        if item.mode == "dictate" {
            switch item.status {
            case "snippet": result.append(L("快捷短语", "Snippet"))
            case "fast": result.append(L("短句加速", "Fast path"))
            case "raw": result.append(L("原样", "Verbatim"))
            case "guarded": result.append(L("校验回退", "Safety fallback"))
            case "timeout", "error": result.append(L("本地回退", "Local fallback"))
            case "offline" where item.raw != item.output: result.append(L("本地整理", "Local cleanup"))
            default: break
            }
        }
        if item.final != nil { result.append(L("已改写", "Edited")) }
        return result.joined(separator: "  ·  ")
    }
    private var latency: String {
        let recognition = L("本地识别 \(item.asrMS) ms", "Local transcription \(item.asrMS) ms")
        guard let ms = item.totalMS else { return recognition }
        return recognition + "   ·   " + L("停录到输入 \(ms) ms", "Input delay \(ms) ms")
    }
    private func version(_ title: String, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(title).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary)
                Button { copy(text) } label: { Image(systemName: "doc.on.doc").font(.caption) }
                    .buttonStyle(.plain).accessibilityLabel(L("复制\(title)", "Copy \(title)"))
            }
            Text(text).font(.system(size: 13)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 15) {
                Text(time).font(.system(size: 12)).monospacedDigit().foregroundStyle(.secondary)
                    .lineLimit(1).frame(width: timeWidth, alignment: .leading)
                VStack(alignment: .leading, spacing: 7) {
                    if item.mode == "translate" || item.final != nil {
                        Text(badges).foregroundStyle(Color.flowBlue).font(.caption)
                    }
                    Text(display).font(.system(size: 15)).lineSpacing(4).lineLimit(expanded ? nil : 4)
                        .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                }.frame(maxWidth: .infinity, alignment: .leading)
                Button { copy(display) } label: { Image(systemName: "doc.on.doc").frame(width: 23, height: 24) }
                    .help(L("复制文本", "Copy Text")).accessibilityLabel(L("复制文本", "Copy Text"))
                Button { expanded.toggle() } label: {
                    Image(systemName: expanded ? "chevron.up" : "chevron.down").frame(width: 23, height: 24)
                }.help(expanded ? L("收起", "Collapse") : L("查看原稿与耗时", "Show Transcript and Timing"))
                    .accessibilityLabel(expanded ? L("收起", "Collapse") : L("查看原稿与耗时", "Show Transcript and Timing"))
            }.buttonStyle(.plain)
            if expanded {
                Button(L("添加纠错…","Add correction…")) {
                    WritingTools.show(item.final == nil ? item.raw : item.output, display)
                }
                VStack(alignment: .leading, spacing: 12) {
                    if item.final != nil { version(L("输入时", "Text Before Edits"), item.output) }
                    if item.raw != item.output { version(L("识别原稿", "Original Transcript"), item.raw) }
                    Text(latency).font(.caption).foregroundStyle(.secondary)
                }.padding(.leading, timeWidth + 15)
            }
        }.padding(12)
            .background(hovering || expanded ? Color.panelTint : Color.clear, in: RoundedRectangle(cornerRadius: 10))
            .onHover { hovering = $0 }
            .contextMenu {
                Button(L("复制文本", "Copy Text")) { copy(display) }
                Button(L("复制识别原稿", "Copy Original Transcript")) { copy(item.raw) }
                if item.final != nil { Button(L("复制输入时的文本", "Copy Text Before Edits")) { copy(item.output) } }
            }
    }
}

struct ActivityPage: View {
    @ObservedObject var model: HubModel
    @State private var filter = "all"
    @State private var query = ""
    @State private var rows = [DictationRecord]()
    @State private var request = UUID()
    @State private var loading = true
    @State private var more = false
    @State private var failed = false
    @State private var pageSize = 50
    private let calendar = Calendar.current
    private func fetch(append: Bool = false, debounce: Bool = false) {
        let marker = UUID()
        request = marker
        loading = true
        failed = false
        let offset = append ? rows.count : 0
        let size = append ? pageSize : min(max(rows.count, pageSize), 500)
        let term = query, kind = filter
        DispatchQueue.main.asyncAfter(deadline: .now() + (debounce ? 0.15 : 0)) {
            guard request == marker else { return }
            model.queue.async { [store = model.store] in
                let page = try? store.records(query: term, filter: kind, limit: size + 1, offset: offset)
                DispatchQueue.main.async {
                    guard request == marker else { return }
                    loading = false
                    guard let page else { failed = true; more = false; return }
                    let entries = page.prefix(size)
                    if append {
                        let existing = Set(rows.map(\.id))
                        rows.append(contentsOf: entries.filter { !existing.contains($0.id) })
                    } else { rows = Array(entries) }
                    more = page.count > size
                }
            }
        }
    }
    private func dayTitle(_ date: Date) -> String {
        if calendar.isDateInToday(date) { return L("今天", "Today") }
        if calendar.isDateInYesterday(date) { return L("昨天", "Yesterday") }
        return date.formatted(.dateTime.year().month().day().locale(L10n.locale))
    }
    private var groups: [(Date, [DictationRecord])] {
        let days = Dictionary(grouping: rows) { calendar.startOfDay(for: $0.created) }
        return days.sorted { $0.key > $1.key }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack {
                Text(L("历史记录", "History")).font(.system(size: 34, weight: .bold))
                let count = model.summary.count.formatted(.number.locale(L10n.locale))
                Text(L("\(count) 条", model.summary.count == 1 ? "\(count) entry" : "\(count) entries"))
                    .foregroundStyle(.secondary).padding(.leading, 5)
                Spacer()
                Label(L("仅保存在这台 Mac 上", "Saved only on this Mac"), systemImage: "lock")
                    .foregroundStyle(.secondary).font(.system(size: 12))
                Button { model.refresh() } label: { Image(systemName: "arrow.clockwise") }
                    .buttonStyle(.plain).accessibilityLabel(L("刷新", "Refresh")).keyboardShortcut("r", modifiers: .command)
            }
            FilterStrip(labels: [("all", L("全部", "All")), ("dictate", L("听写", "Dictation")),
                                 ("translate", L("翻译", "Translation")), ("edited", L("已改写", "Edited"))],
                        selected: $filter, query: $query)
            if failed {
                ContentUnavailableView {
                    Label(L("暂时无法读取历史记录", "Couldn’t Load History"), systemImage: "tray")
                } actions: { Button(L("重试", "Try Again")) { fetch() } }
            } else if rows.isEmpty && !loading {
                ContentUnavailableView(query.isEmpty ? L("暂无记录", "No History Yet") : L("没有匹配的记录", "No Matching Entries"),
                    systemImage: "clock.arrow.circlepath", description: Text(query.isEmpty ?
                        L("用 \(model.primary) 完成听写后，文字会出现在这里。", "Dictate with \(model.primary) to see your text here.") :
                        L("试试搜索原稿中的词语。", "Try a word from the original transcript.")))
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 4) {
                        ForEach(groups, id: \.0) { date, list in
                            Text(dayTitle(date)).font(.system(size: 16, weight: .semibold)).padding(.vertical, 9)
                            ForEach(list) { item in
                                Transcript(item: item, copy: model.copy)
                                Divider().opacity(0.52)
                            }
                        }
                        if loading {
                            ProgressView().controlSize(.small).frame(maxWidth: .infinity)
                                .accessibilityLabel(L("正在载入历史记录", "Loading history"))
                        } else if more {
                            Button(L("加载更多", "Load More")) { fetch(append: true) }.frame(maxWidth: .infinity).padding()
                        }
                    }.padding(.bottom, 30)
                }.id([query, filter])
            }
        }.padding(.horizontal, 52).padding(.top, 48)
            .onAppear { fetch() }
            .onChange(of: model.revision) { fetch() }
            .onChange(of: query) { fetch(debounce: true) }
            .onChange(of: filter) { fetch() }
            .onDisappear { request = UUID() }
    }
}

struct LexiconPage: View {
    @ObservedObject var model: HubModel
    @State private var filter = "all"
    @State private var query = ""
    @State private var removing: String?
    private var manual: [String] { model.prefs.vocabulary }
    private struct Term: Identifiable {
        let name: String
        let learned: Bool
        var id: String { name }
    }
    private var terms: [Term] {
        var seen = Set<String>()
        var items = [Term]()
        func include(_ word: String, learned: Bool) {
            guard seen.insert(word.lowercased()).inserted,
                  filter == "all" || filter == (learned ? "auto" : "manual"),
                  query.isEmpty || word.localizedCaseInsensitiveContains(query) else { return }
            items.append(Term(name: word, learned: learned))
        }
        for word in manual.reversed() { include(word, learned: false) }
        for word in model.notes.words { include(word, learned: true) }
        return items
    }
    private func change(_ term: Term) {
        guard term.learned else { removing = term.name; return }
        do {
            try model.changeVocabulary(TermList.merge([term.name], into: manual))
            model.alert(L("已加入手动词典", "Added to custom terms"))
        } catch { model.alert(L("词条保存失败", "Couldn’t save the term")) }
    }
    var body: some View {
        let list = terms
        VStack(alignment: .leading, spacing: 22) {
            HStack {
                Text(L("词典", "Dictionary")).font(.system(size: 34, weight: .bold))
                Spacer()
                Button(L("写作工具","Writing tools")) { WritingTools.show() }
                Button { model.newWord = true } label: { Label(L("新词", "New Term"), systemImage: "plus").padding(.horizontal, 5) }
                    .buttonStyle(.borderedProminent).controlSize(.large).keyboardShortcut("n", modifiers: .command)
            }
            FilterStrip(labels: [("all", L("所有", "All")), ("auto", L("自动添加", "Learned")),
                                 ("manual", L("手动添加", "Custom"))],
                        selected: $filter, query: $query)
            if list.isEmpty {
                ContentUnavailableView {
                    Label(query.isEmpty ? L("还没有词条", "No Terms Yet") : L("没有匹配的词条", "No Matching Terms"),
                          systemImage: "book.closed")
                } description: {
                    Text(filter == "auto"
                        ? L("每天从近 7 天的本地听写中提取高频词。",
                            "Each day, FlowType finds frequent terms in the past seven days of dictation on this Mac.")
                        : L("添加常用的人名、产品或专业术语，下一次听写就能用。",
                            "Add names, products or technical terms to use in your next dictation."))
                } actions: {
                    if filter != "auto" { Button(L("添加新词", "Add a Term")) { model.newWord = true } }
                }
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(list) { term in
                            HStack(spacing: 15) {
                                Text(term.name).font(.system(size: 15, weight: .medium)).textSelection(.enabled)
                                Spacer()
                                Text(term.learned ? L("近期热词", "Learned recently") : L("手动添加", "Custom term"))
                                    .foregroundStyle(.secondary).font(.system(size: 12)).fixedSize()
                                Button { change(term) } label: {
                                    Image(systemName: term.learned ? "pin" : "trash").frame(width: 28, height: 30)
                                }.buttonStyle(.plain)
                                    .help(term.learned ? L("固定到手动词典", "Pin to Custom Terms") : L("移除手动词条", "Remove Term"))
                                    .accessibilityLabel(term.learned
                                        ? L("将「\(term.name)」固定到手动词典", "Pin “\(term.name)” to custom terms")
                                        : L("移除手动词条「\(term.name)」", "Remove “\(term.name)” from custom terms"))
                            }.padding(.vertical, 9)
                            Divider().opacity(0.55)
                        }
                    }
                }
            }
        }.padding(.horizontal, 52).padding(.top, 48).padding(.bottom, 22)
            .onChange(of: manual) { old, new in
                if new.count >= old.count { filter = "all"; query = "" }
            }
            .alert(L("移除手动词条？", "Remove Term?"), isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
                   presenting: removing) { word in
                Button(L("取消", "Cancel"), role: .cancel) {}
                Button(L("移除", "Remove"), role: .destructive) {
                    do { try model.changeVocabulary(manual.filter { $0 != word }) }
                    catch { model.alert(L("词条保存失败", "Couldn’t save the change")) }
                }
            } message: { word in Text(L("「\(word)」将从手动词典移除。", "“\(word)” will be removed from your custom terms.")) }
    }
}

struct AddWords: View {
    @ObservedObject var model: HubModel
    @State private var value = ""
    @State private var importing = false
    @State private var problem = ""
    @FocusState private var focused: Bool
    private func validated(_ text: String) -> [String]? {
        do { return try TermList.parse(text) }
        catch { problem = error.localizedDescription; return nil }
    }
    private func submit() {
        guard let words = validated(value) else { return }
        guard !words.isEmpty else { problem = L("请输入词条", "Enter at least one term."); return }
        do {
            try model.changeVocabulary(TermList.merge(words, into: model.prefs.vocabulary))
            model.newWord = false
            model.alert(L("词典已更新", "Dictionary updated"))
        } catch { problem = L("无法保存词典，请重试。", "Couldn’t save your dictionary. Try again.") }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(L("添加到词典", "Add to Dictionary")).font(.system(size: 21, weight: .semibold))
            Text(L("每行一个词，也可以用逗号分隔。每个词最多 48 个字符。",
                   "Enter one word or phrase per line, or separate them with commas. Each entry can have up to 48 characters."))
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            TextEditor(text: $value).font(.system(size: 15)).scrollContentBackground(.hidden).focused($focused)
                .frame(height: 90).padding(10).background(Color.panelTint, in: RoundedRectangle(cornerRadius: 10))
                .accessibilityLabel(L("添加新词", "Words and phrases"))
            if !problem.isEmpty { Text(problem).foregroundStyle(.red).lineLimit(3) }
            HStack {
                Button(L("导入 CSV", "Import CSV")) { importing = true }
                Spacer()
                Button(L("取消", "Cancel")) { model.newWord = false }.keyboardShortcut(.cancelAction)
                Button(L("添加词汇", "Add Terms"), action: submit).keyboardShortcut(.defaultAction)
                    .disabled(value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }.controlSize(.large)
        }.padding(25).frame(width: 460).background(Color.paper).onAppear { focused = true }
            .fileImporter(isPresented: $importing, allowedContentTypes: [.commaSeparatedText, .plainText]) { result in
                do {
                    let url = try result.get()
                    let access = url.startAccessingSecurityScopedResource()
                    defer { if access { url.stopAccessingSecurityScopedResource() } }
                    guard let size = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= 1_048_576 else {
                        problem = L("请选择不超过 1 MB 的 UTF-8 词表。", "Choose a UTF-8 word list no larger than 1 MB.")
                        return
                    }
                    let text = try String(contentsOf: url, encoding: .utf8)
                    guard validated(text) != nil else { return }
                    value += (value.isEmpty ? "" : "\n") + text
                    problem = ""
                } catch {
                    problem = L("无法读取词表，请选择 UTF-8 编码的 CSV 或文本文件。",
                                "Couldn’t read this file. Choose a UTF-8 CSV or text file.")
                }
            }
    }
}
