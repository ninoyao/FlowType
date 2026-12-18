import AppKit
import AVFoundation
import SwiftUI

final class FlowType: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate {
    private var prefs = Preferences() // No HTTP dependency for startup or configuration.
    private let api = LocalService()
    private let mic = AudioCapture()
    private let context = ContextBridge()
    private let keys = Hotkeys()
    private var pill: Pill!
    private var item: NSStatusItem!
    private var window: HubWindow?
    private var hub: HubModel?
    private var take: Utterance?
    private var recent = [String]()
    private var online = false
    private var cloud = false
    private var localTextReady = false
    private var trusted = false
    private var retryMonitor: Timer?
    private var healthMonitor: Timer?
    private var sigterm: DispatchSourceSignal?
    private var ramQueue = [Utterance]()
    private let sounds = InteractionSounds()
    private var startPlays = 0
    private var endPlays = 0
    private var soundFailures = 0
    private var hasMic: Bool { AVCaptureDevice.authorizationStatus(for: .audio) == .authorized }
    private var dormant = false
    private var screenAllowed = false
    #if FLOWTYPE_BENCHMARK
    private let benchmark = LatencyRun()
    #endif

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        L10n.apply(prefs.language)
        pill = Pill()
        pill.onStop = { [weak self] in self?.stop() }
        pill.onCancel = { [weak self] in self?.abortTake() }
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        applyTrigger()
        icon()
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        keys.intent = { [weak self] in
            guard let self, !self.dormant else { return .ignore }
            if let take = self.take { return take.phase == .recording ? .stop : .ignore }
            return .start
        }
        keys.onAction = { [weak self] in self?.action($0) }
        keys.onEscape = { [weak self] in self?.cancel() ?? false }
        keys.onReturn = { [weak self] in self?.context.beforeReturn() }
        NotificationCenter.default.addObserver(forName: .writingVocabulary, object: nil, queue: .main) { [weak self] _ in
            self?.prefs = Preferences()
            self?.hub?.prefs = Preferences()
        }
        keys.onEditCommand = { [weak self] code in
            guard let self, !self.dormant, [14:"E", 38:"J", 40:"K"][code] == WritingTools.key else { return false }
            if self.take == nil {
                let t = Utterance()
                t.editing = true
                self.take = t
                self.context.begin(t.id, ocrLines: 0)
                self.action(.toggle(false))
            } else if self.take?.editing == true { self.action(.finish) }
            return true
        }
        keys.onRepaste = { [weak self] in self?.repaste() }
        mic.onReady = { [weak self] id in self?.inputReady(id) }
        mic.onReleased = { [weak self] in self?.syncHub(); self?.diagnose() }
        mic.onLevel = { [weak self] in self?.pill.meter($0) }
        mic.onStopped = { [weak self] id in
            guard let self, let current = self.take, current.id == id, let volume = current.cueVolume else { return }
            self.sounds.play(.finish, volume: volume) { [weak self] ok in
                if ok { self?.endPlays += 1 } else { self?.soundFailures += 1 }
            }
        }
        mic.onError = { [weak self] message in
            guard let self else { return }
            _ = self.cancel()
            #if FLOWTYPE_BENCHMARK
            if self.benchmark.active { self.benchmark.fail(message); return }
            #endif
            self.pill.show(message, seconds: 2)
        }
        mic.onSegment = { [weak self] id, index, wav, last in
            guard let self, let current = self.take, current.id == id else { return }
            self.segment(current, index, wav, last)
        }
        context.onInserted = { [weak self] id, ns in
            guard let self, let current = self.take, current.id == id, current.phase == .pasting,
                  !current.wavs.isEmpty, ns >= current.startedStop.uptimeNanoseconds else { return }
            let elapsed = Int((ns - current.startedStop.uptimeNanoseconds) / 1_000_000)
            #if FLOWTYPE_BENCHMARK
            if self.benchmark.active { self.benchmark.inserted = elapsed; return }
            #endif
            self.api.call("delivered", json: ["id": id.uuidString, "total_ms": elapsed]) { [weak self] _ in
                self?.hub?.refresh()
            }
        }
        context.onEdit = { [weak self] id, final in
            self?.api.call("edit", json: ["id": id.uuidString, "final": final]) { [weak self] reply in
                if let pair = reply?["suggestion"] as? [String], pair.count == 2 {
                    self?.suggestion = pair
                    if self?.take == nil { self?.pill.show(L("可在菜单中记住这次纠错", "Save this correction in the menu"), seconds: 2) }
                }
                self?.hub?.refresh()
            }
        }
        screenAllowed = CGPreflightScreenCaptureAccess()
        healthMonitor = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in
            guard self?.dormant == false else { return }
            self?.screenAllowed = CGPreflightScreenCaptureAccess()
            self?.refresh()
        }
        healthMonitor?.tolerance = 3
        permissions()
        retryMonitor = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.permissions() }
        retryMonitor?.tolerance = 0.6
        let center = NSWorkspace.shared.notificationCenter
        for event in [NSWorkspace.willSleepNotification, NSWorkspace.sessionDidResignActiveNotification, NSWorkspace.screensDidSleepNotification] {
            center.addObserver(self, selector: #selector(sleeping), name: event, object: nil)
        }
        for event in [NSWorkspace.didWakeNotification, NSWorkspace.sessionDidBecomeActiveNotification, NSWorkspace.screensDidWakeNotification] {
            center.addObserver(self, selector: #selector(awake), name: event, object: nil)
        }
        NotificationCenter.default.addObserver(self, selector: #selector(localeChanged),
                                               name: NSLocale.currentLocaleDidChangeNotification, object: nil)
        signal(SIGTERM, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        source.setEventHandler { NSApp.terminate(nil) }
        source.resume()
        sigterm = source
        #if FLOWTYPE_BENCHMARK
        benchmark.connect(start: { [weak self] in
            guard let self, self.take == nil, self.hasMic, !self.mic.receiving, self.online, !self.cloud,
                  self.keys.enabled, CGPreflightPostEventAccess() else { return false }
            self.action(.preRecord)
            self.action(.toggle(false))
            return self.take?.phase == .recording
        }, stop: { [weak self] in
            self?.action(.finish)
        }, abort: { [weak self] in _ = self?.cancel() })
        #endif
        if !FileManager.default.fileExists(atPath: Files.url(".onboarded").path) {
            // The system can present the two TCC prompts sequentially.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
                self?.requestAX()
                _ = FileManager.default.createFile(atPath: Files.url(".onboarded").path, contents: nil)
            }
        }
        diagnose()
        if !CommandLine.arguments.contains("--background") {
            DispatchQueue.main.async { [weak self] in self?.openHome() }
        }
    }

    @objc private func sleeping() {
        dormant = true
        keys.uninstall()
        _ = cancel()
        healthMonitor?.fireDate = .distantFuture
        retryMonitor?.fireDate = .distantFuture
        diagnose()
    }
    @objc private func awake() {
        dormant = false
        retryMonitor?.fireDate = Date().addingTimeInterval(2)
        healthMonitor?.fireDate = Date().addingTimeInterval(15)
        permissions()
    }
    private func permissions() {
        guard !dormant else { return }
        let ax = AXIsProcessTrusted()
        if ax && !keys.enabled { keys.install() }
        if !ax && trusted { keys.uninstall(); _ = cancel() }
        if !hasMic, take?.phase == .recording { _ = cancel() }
        if trusted != ax { trusted = ax; icon() }
        syncHub()
        if !online { refresh() }
        diagnose()
    }
    private func diagnose() {
        let snapshot: JSON = ["language": L10n.code, "microphone": hasMic, "accessibility": trusted, "hotkey": keys.enabled,
                              "service": online, "cloudConfigured": cloud, "localTextReady": localTextReady,
                              "sound": prefs.sound, "startPlays": startPlays,
                              "endPlays": endPlays, "soundFailures": soundFailures,
                              "lastDelivery": context.lastDelivery, "recording": take?.phase == .recording,
                              "triggerKey": prefs.triggerKey, "fnPresses": keys.fnPresses,
                              "audioActive": mic.receiving, "screenCapture": screenAllowed,
                              "postEvent": CGPreflightPostEventAccess(), "listenEvent": CGPreflightListenEventAccess(),
                              "pid": ProcessInfo.processInfo.processIdentifier]
        if !NSDictionary(dictionary: snapshot).isEqual(to: Files.dictionary("status.json")) {
            try? Files.store(snapshot, "status.json")
        }
    }
    @objc private func requestMic() {
        if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
            AVCaptureDevice.requestAccess(for: .audio) { [weak self] _ in
                DispatchQueue.main.async { self?.permissions() }
            }
        } else { privacy("Microphone") }
    }
    @objc private func requestAX() {
        let options = ["AXTrustedCheckOptionPrompt": true] as CFDictionary
        if !AXIsProcessTrustedWithOptions(options), Files.dictionary("status.json")["accessibility"] != nil,
           FileManager.default.fileExists(atPath: Files.url(".onboarded").path) { privacy("Accessibility") }
    }
    @objc private func requestKeys() { privacy("ListenEvent") }
    @objc private func requestScreen() {
        if !CGRequestScreenCaptureAccess() { privacy("ScreenCapture") }
    }
    private func privacy(_ section: String) {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_" + section) {
            NSWorkspace.shared.open(url)
        }
    }
    private func refresh() {
        api.call("health") { [weak self] response in
            guard let self else { return }
            self.online = response?["ready"] as? Bool ?? false
            self.cloud = response?["cloud"] as? Bool ?? false
            self.localTextReady = response?["local_text_ready"] as? Bool ?? false
            self.syncHub()
            if self.online && self.recent.isEmpty { self.history() }
            self.diagnose()
        }
    }
    private func history() {
        api.call("history") { [weak self] response in
            guard let items = response?["items"] as? [JSON], !items.isEmpty else { return }
            self?.recent = items.compactMap { $0["output"] as? String }
        }
    }
    private func applyTrigger() {
        L10n.apply(prefs.language)
        installEditMenu()
        pill.localize()
        mic.preferInput(prefs.microphone)
        keys.dual = prefs.dual
        keys.useFn = prefs.triggerKey == "fn"
        let hotkey = keys.useFn ? "Fn / 🌐" : L("左 Option", "Left Option")
        item.button?.toolTip = "FlowType · " + hotkey + L(" 开关录音", " to start or stop")
    }
    private func icon() {
        let active = take?.phase == .recording
        let image = NSImage(systemSymbolName: active ? "waveform.circle.fill" : "waveform", accessibilityDescription: "FlowType")
        image?.isTemplate = true
        item.button?.image = image
    }

    private func action(_ action: TriggerGesture.Action) {
        switch action {
        case .preRecord:
            guard take == nil else { return }
            let current = Utterance()
            take = current
            // OCR supplies terms only to the language model. Don't capture
            // anything while the user is dictating entirely locally.
            context.begin(current.id, ocrLines: cloud && !prefs.usesLocalQwen && prefs.polishLevel != "raw" && screenAllowed ? prefs.lines : 0,
                          pasteApps: prefs.pasteApps)
        case .discard:
            if take?.phase == .pending { _ = cancel() }
        case .toggle(let translate), .hold(let translate):
            guard let current = take, current.phase == .pending else { return }
            guard hasMic else {
                _ = cancel()
                if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined { requestMic() }
                else { pill.show(L("请先允许麦克风访问", "Allow microphone access first"), seconds: 1.8) }
                return
            }
            current.translating = translate
            current.phase = .recording
            current.mute = prefs.mute
            current.requestedCueVolume = prefs.sound ? prefs.soundVolume : nil
            mic.begin(current.id, mute: current.mute && !prefs.sound)
            pill.starting()
            icon()
        case .finish:
            guard let current = take, current.phase == .recording else { return }
            current.phase = .stopping
            current.startedStop = .now()
            #if FLOWTYPE_BENCHMARK
            if benchmark.active { benchmark.stopNS = current.startedStop.uptimeNanoseconds }
            #endif
            mic.finish(current.id, silenceMS: prefs.silence, tailSeconds: prefs.tail)
            pill.finishing()
            icon()
        }
    }

    private func inputReady(_ id: UUID) {
        guard let current = take, current.id == id, current.phase == .recording else { return }
        pill.show(current.editing ? L("说出修改要求","Speak your edit") : current.translating ? L("译为英文", "Translating to English") : L("录音中", "Recording"), recording: true, translating: current.translating)
        let mute = current.mute
        if let volume = current.requestedCueVolume {
            current.cueVolume = volume
            sounds.play(.start, volume: volume) { [weak self] ok in
                guard let self else { return }
                if ok { self.startPlays += 1 } else { self.soundFailures += 1 }
                if mute { self.mic.muteAfterCue(id, delay: ok ? Cue.start.duration + 0.045 : 0) }
            }
        }
        #if FLOWTYPE_BENCHMARK
        if benchmark.active { benchmark.inputReady() }
        #endif
        syncHub()
        diagnose()
    }

    private func cancel() -> Bool {
        guard let current = take, current.phase != .pasting else { return false }
        take = nil
        mic.cancel(current.id)
        context.cancel(current.id)
        if current.phase != .pending { pill.hide(); icon() }
        return true
    }
    private func segment(_ t: Utterance, _ index: Int, _ wav: Data, _ last: Bool) {
        t.wavs.append(wav)
        if last {
            if t.phase == .recording { t.startedStop = .now() }
            #if FLOWTYPE_BENCHMARK
            if benchmark.active { benchmark.audioMS = t.elapsed }
            #endif
            t.expected = index + 1
            t.phase = .recognizing
            pill.show(L("识别中…", "Transcribing…"))
            icon()
        }
        if wav.count <= 44 && index > 0 {
            t.results[index] = ""
            finalize(t)
        } else {
            recognize(t, index, attempt: 0)
        }
    }
    private func recognize(_ t: Utterance, _ index: Int, attempt: Int) {
        guard take === t else { return }
        let timeout = min(90, 6 + Double(t.wavs[index].count) / 160_000)
        api.send("asr", wav: t.wavs[index], timeout: timeout) { [weak self, weak t] response, retry in
            guard let self, let t, self.take === t else { return }
            if let text = response?["text"] as? String {
                t.cost += response?["ms"] as? Int ?? 0
                t.results[index] = text
            } else if retry && attempt < 4 {
                DispatchQueue.main.asyncAfter(deadline: .now() + [0.25, 0.6, 1.5, 3.0][attempt]) {
                    self.recognize(t, index, attempt: attempt + 1)
                }
                return
            } else {
                t.failed = true
                t.results[index] = ""
            }
            self.finalize(t)
        }
    }
    private func finalize(_ t: Utterance) {
        guard t.ready, take === t, t.phase == .recognizing else { return }
        if t.failed && t.editing { _ = cancel(); pill.show(L("未修改","Edit canceled"), seconds: 2); return }
        if t.failed {
            context.cancel(t.id)
            take = nil
            do {
                try t.preserve()
                pill.show(L("本地识别失败 · 已暂存，可从菜单重试", "Transcription failed. Retry from the menu."), seconds: 3)
            } catch {
                ramQueue.append(t)
                pill.show(L("录音仅在内存，退出前请从菜单重试", "Audio is only in memory. Retry before quitting."), seconds: 3)
            }
            return
        }
        let raw = t.text
        guard !raw.isEmpty else {
            _ = cancel()
            #if FLOWTYPE_BENCHMARK
            if benchmark.active { benchmark.fail("No speech detected"); return }
            #endif
            pill.show(L("没有识别到语音", "No speech detected"), seconds: 1.4)
            return
        }
        t.phase = .polishing
        if t.editing { command(t, raw); return }
        if cloud && (t.translating || prefs.polishLevel != "raw") { pill.show(t.translating ? L("翻译中…", "Translating…") : L("润色中…", "Polishing…")) }
        context.collect(t.id) { [weak self] data in
            guard let self, self.take === t else { return }
            var benchmark = false
            #if FLOWTYPE_BENCHMARK
            if self.benchmark.active {
                guard self.benchmark.checkTarget(), data["title"] == "FlowType Paste Test" else {
                    self.benchmark.fail("Target focus changed or AX unavailable"); return
                }
                benchmark = true
                self.benchmark.asrMS = t.cost
            }
            #endif
            let surface = WritingSurface(rawValue: data["style"] ?? "") ?? .general
            let body = FinishRequest(id: t.id, mode: t.translating ? .translate : .dictate, raw: raw,
                                     surface: self.prefs.appStyle ? surface : .general,
                                     context: self.prefs.polishLevel == "raw" && !t.translating ? [:] : data,
                                     asrMS: t.cost, elapsedMS: t.elapsed, audioMS: t.audioMS > 0 ? t.audioMS : nil,
                                     benchmark: benchmark)
            self.api.finish(body, timeout: Double(self.prefs.timeout)/1000 + 0.55) { [weak self] result in
                guard let self, self.take === t else { return }
                if result?.status == "duplicate" {
                    _ = self.cancel()
                    self.pill.show(L("输入框已有这段文字", "Already in the text field"), seconds: 1.4)
                    return
                }
                let text = result?.insertion(for: body) ?? raw
                #if FLOWTYPE_BENCHMARK
                if self.benchmark.active {
                    guard self.benchmark.checkTarget() else { self.benchmark.fail("Target lost focus"); return }
                    self.benchmark.readyMS = t.elapsed
                    self.paste(t, text, fallback: false)
                    return
                }
                #endif
                self.hub?.refresh()
                self.recent.insert(text, at: 0)
                self.recent = Array(self.recent.prefix(5))
                let fallback = result?.usedFallback(for: body.mode) ?? true
                if t.recovering {
                    self.take = nil
                    let board = NSPasteboard.general
                    board.clearContents()
                    if board.setString(text, forType: .string) {
                        if let dir = t.recovery { try? FileManager.default.removeItem(at: dir) }
                        self.pill.show(fallback ? L("本地结果已复制到剪贴板", "Local result copied to clipboard") : L("已复制到剪贴板", "Copied to clipboard"), seconds: 1.6)
                    } else { self.pill.show(L("已恢复，请在菜单中复制", "Recovered. Copy from the menu."), seconds: 2) }
                } else {
                    self.paste(t, text, fallback: fallback)
                }
            }
        }
    }
    private func command(_ t: Utterance, _ raw: String) {
        pill.show(L("正在编辑…","Editing…"))
        context.selected(t.id) { [weak self] selection in
            guard let self, self.take === t else { return }
            guard let selection else {
                _ = self.cancel()
                self.pill.show(L("请先在可编辑区域选中文字","Select text in an editable field first"), seconds: 2)
                return
            }
            self.api.call("command", json: ["instruction":raw, "selection":selection],
                          timeout: Double(self.prefs.timeout)/1000 + 1) { [weak self] result in
                guard let self, self.take === t else { return }
                guard result?["status"] as? String == "ok", let output = result?["output"] as? String,
                      !output.isEmpty else {
                    _ = self.cancel()
                    self.pill.show(L("未修改，请检查文字模型","No change. Check the text model."), seconds: 2)
                    return
                }
                self.context.selected(t.id) { [weak self] check in
                    guard let self, self.take === t else { return }
                    guard check == selection else { _ = self.cancel(); return }
                    self.pill.hide()
                    let original = NSWorkspace.shared.frontmostApplication
                    let alert = NSAlert()
                    alert.messageText = L("替换选中文字？","Replace selected text?")
                    let scroll = NSTextView.scrollableTextView()
                    scroll.frame = NSRect(x: 0, y: 0, width: 440, height: 190)
                    if let view = scroll.documentView as? NSTextView {
                        view.isEditable = false
                        view.string = output
                    }
                    alert.accessoryView = scroll
                    alert.addButton(withTitle: L("取消","Cancel"))
                    alert.addButton(withTitle: L("替换","Replace"))
                    NSApp.activate()
                    let replace = alert.runModal() == .alertSecondButtonReturn
                    guard self.take === t else { return }
                    if NSApp.isActive { original?.activate(options: []) }
                    guard replace else { _ = self.cancel(); return }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                        guard self.take === t else { return }
                        self.context.selected(t.id) { check in
                            guard self.take === t else { return }
                            if check == selection { self.paste(t, output, fallback: false) }
                            else { _ = self.cancel(); self.pill.show(L("选区已变，未修改","Selection changed. Edit canceled."), seconds: 2) }
                        }
                    }
                }
            }
        }
    }
    private func paste(_ t: Utterance, _ text: String, fallback: Bool) {
        t.phase = .pasting
        pill.hide()
        context.paste(text, id: t.id) { [weak self] pasted in
            guard let self, self.take === t else { return }
            self.take = nil
            #if FLOWTYPE_BENCHMARK
            if self.benchmark.active {
                self.benchmark.complete(pasted: pasted, text: text)
                return
            }
            #endif
            if let dir = t.recovery { try? FileManager.default.removeItem(at: dir) }
            if !pasted { self.pill.show(fallback ? L("本地结果已复制到剪贴板", "Local result copied to clipboard") : L("已复制到剪贴板", "Copied to clipboard"), seconds: 1.6) }
            else if fallback { self.pill.show(t.translating ? L("翻译不可用 · 已输入原稿", "Translation unavailable. Inserted original.") : L("已使用本地结果", "Used local result"), seconds: 1.5) }
        }
    }
    @objc private func recover() {
        guard take == nil else { return }
        let t = Utterance()
        let wavs: [Data]
        if !ramQueue.isEmpty {
            let saved = ramQueue.removeFirst()
            t.translating = saved.translating
            wavs = saved.wavs
        }
        else if let dir = Utterance.pending.first, let data = try? t.restore(dir) { wavs = data }
        else { return }
        guard !wavs.isEmpty else { return }
        take = t
        t.recovering = true
        for (i, wav) in wavs.enumerated() { segment(t, i, wav, i == wavs.count - 1) }
    }
    @objc private func repaste() {
        guard take == nil else { return }
        guard let last = recent.first else { pill.show(L("暂无转写", "No recent transcripts"), seconds: 1.4); return }
        let t = Utterance()
        t.phase = .pasting
        take = t
        context.begin(t.id, ocrLines: 0, pasteApps: prefs.pasteApps)
        context.collect(t.id) { [weak self] _ in self?.paste(t, last, fallback: false) }
    }

    private var suggestion: [String]?
    @objc private func rememberEdit() {
        guard let pair = suggestion else { return }
        do {
            var profile = try WritingTools.profile()
            profile.add(WritingRule("replace", pair[0], pair[1]))
            try WritingTools.save(profile)
            NotificationCenter.default.post(name: .writingUpdated, object: nil)
            suggestion = nil
            pill.show(L("已记住纠错","Correction saved"), seconds: 2)
        } catch { pill.show(L("无法保存","Couldn’t save"), seconds: 2) }
    }
    @objc private func openWriting() { WritingTools.show() }
    @objc private func news() { WritingTools.news() }
    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        func row(_ title: String, _ action: Selector? = nil, _ key: String = "") -> NSMenuItem {
            let entry = NSMenuItem(title: title, action: action, keyEquivalent: key)
            entry.target = self
            menu.addItem(entry)
            return entry
        }
        let status: String
        if !online {
            status = L("等待识别服务", "Waiting for transcription service")
        } else if prefs.polishLevel == "raw" {
            status = L("原样听写", "Verbatim dictation")
        } else if prefs.usesLocalQwen {
            status = localTextReady ? L("本地 Qwen3 润色", "Local Qwen3 polishing")
                                    : L("本地模型未就绪 · 规则清理", "Model not ready · Local rules")
            if !localTextReady { refresh() }
        } else {
            status = cloud ? L("听写与润色", "Dictation and polishing") : L("本地听写", "On-device dictation")
        }
        let open = row(L("打开 FlowType", "Open FlowType"), #selector(openHome))
        open.image = NSImage(systemSymbolName: "waveform", accessibilityDescription: nil)
        _ = row(take?.phase == .recording ? L("录音中", "Recording") : status)
        if keys.useFn && !NSRunningApplication.runningApplications(withBundleIdentifier: "now.typeless.desktop").isEmpty {
            _ = row(L("Typeless 也已启动 · Fn 可能冲突", "Typeless may also use Fn"))
        }
        if hasMic && trusted && keys.enabled && take == nil {
            let key = keys.useFn ? "Fn" : L("左 ⌥", "Left ⌥")
            _ = row(L("开始听写    ", "Start Dictation    ") + key, #selector(beginFromMenu(_:)))
            if cloud {
                row(L("翻译为英文    ⇧ ", "Translate to English    ⇧ ") + key, #selector(beginFromMenu(_:))).tag = 1
            }
        }
        if !hasMic { _ = row(L("允许麦克风…", "Allow Microphone…"), #selector(requestMic)) }
        if !trusted { _ = row(L("允许辅助功能…", "Allow Accessibility…"), #selector(requestAX)) }
        else if !keys.enabled { _ = row(L("允许输入监控…", "Allow Input Monitoring…"), #selector(requestKeys)) }
        if cloud && !prefs.usesLocalQwen && prefs.polishLevel != "raw" && prefs.lines > 0 && !CGPreflightScreenCaptureAccess() {
            _ = row(L("允许聊天区识别…", "Allow Chat Recognition…"), #selector(requestScreen))
        }
        if !Utterance.pending.isEmpty || !ramQueue.isEmpty { _ = row(L("重试暂存录音", "Retry Saved Recording"), #selector(recover)) }
        if let take, take.phase != .pending && take.phase != .pasting {
            if take.phase == .recording { _ = row(L("完成并输入", "Finish and Insert"), #selector(stop)) }
            _ = row(L("取消    Esc", "Cancel    Esc"), #selector(abortTake))
        }
        if !recent.isEmpty {
            menu.addItem(.separator())
            if take == nil {
                let retry = row(L("重贴上次结果", "Paste Last Result"), #selector(repaste), "v")
                retry.keyEquivalentModifierMask = [.control, .command]
            }
            _ = row(L("最近输入 · 点按复制", "Recent · Click to copy"))
            for value in recent {
                let single = value.components(separatedBy: .newlines).joined(separator: " ")
                let entry = row(single.count > 18 ? String(single.prefix(17)) + "…" : single, #selector(copyResult(_:)))
                entry.representedObject = value
                entry.toolTip = L("点击复制", "Click to copy")
            }
        }
        menu.addItem(.separator())
        _ = row(L("历史记录…", "History…"), #selector(openActivity))
        if let pair = suggestion {
            _ = row(L("记住纠错","Remember") + " · " + pair.joined(separator: " → "), #selector(rememberEdit))
        }
        _ = row(L("写作工具…","Writing tools…"), #selector(openWriting))
        _ = row(L("1.4 更新说明…","What’s new in 1.4…"), #selector(news))
        _ = row(L("词典…", "Dictionary…"), #selector(openLexicon))
        if hub?.options != true {
            let soundItem = row(L("录音提示音", "Interaction Sounds"), #selector(toggleSounds))
            soundItem.state = prefs.sound ? .on : .off
            let languages = NSMenu()
            for (id, name) in [("system", L("跟随系统", "System default")), ("zh-Hans", "简体中文"), ("en", "English")] {
                let option = languages.addItem(withTitle: name, action: #selector(chooseLanguage(_:)), keyEquivalent: "")
                option.target = self
                option.representedObject = id
                option.state = prefs.language == id ? .on : .off
            }
            row(L("语言 / Language", "Language / 语言")).submenu = languages
        }
        _ = row(L("设置…", "Settings…"), #selector(settings), ",")
        _ = row(L("退出 FlowType", "Quit FlowType"), #selector(quit), "q")
        refresh()
    }
    @objc private func beginFromMenu(_ sender: NSMenuItem) {
        let translate = sender.tag == 1
        // Let the status menu dismiss before resolving the frontmost editor.
        DispatchQueue.main.async { [weak self] in
            guard let self, self.take == nil, !self.dormant else { return }
            self.action(.preRecord)
            self.action(.toggle(translate))
        }
    }
    @objc private func stop() { action(.finish) }
    @objc private func abortTake() { _ = cancel() }
    @objc private func copyResult(_ sender: NSMenuItem) {
        if let text = sender.representedObject as? String {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
            pill.show(L("已复制到剪贴板", "Copied to clipboard"), seconds: 1.3)
        }
    }
    @objc private func toggleSounds() {
        var config = Files.dictionary("config.json")
        guard !config.isEmpty else { return }
        config["sound"] = !prefs.sound
        do {
            try Files.store(config, "config.json")
            prefs.sound.toggle()
            hub?.prefs.sound = prefs.sound
            if prefs.sound && take == nil { sounds.preview(volume: prefs.soundVolume) }
        } catch { pill.show(L("提示音设置未能保存", "Couldn’t save sound settings"), seconds: 1.8) }
    }
    @objc private func localeChanged() {
        guard prefs.language == "system" else { return }
        applyTrigger()
        hub?.refresh()
    }
    @objc private func chooseLanguage(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, id != prefs.language else { return }
        do {
            var config = Files.dictionary("config.json")
            config["language"] = id
            try Files.store(config, "config.json")
            prefs.language = id
            applyTrigger()
            hub?.prefs.language = id
        } catch { pill.show(L("语言设置未能保存", "Couldn’t save language"), seconds: 1.8) }
    }
    private func installEditMenu() {
        let bar = NSMenu()
        let appMenu = NSMenu()
        let appRoot = bar.addItem(withTitle: "FlowType", action: nil, keyEquivalent: "")
        appRoot.submenu = appMenu
        appMenu.addItem(withTitle: L("设置…", "Settings…"), action: #selector(settings), keyEquivalent: ",").target = self
        appMenu.addItem(withTitle: L("关闭窗口", "Close Window"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(withTitle: L("退出 FlowType", "Quit FlowType"), action: #selector(quit), keyEquivalent: "q").target = self
        let edit = NSMenu(title: L("编辑", "Edit"))
        bar.addItem(withTitle: L("编辑", "Edit"), action: nil, keyEquivalent: "").submenu = edit
        for (title, command, key) in [(L("撤销", "Undo"),"undo:","z"), (L("重做", "Redo"),"redo:","Z"), (L("剪切", "Cut"),"cut:","x"),
                                     (L("复制", "Copy"),"copy:","c"), (L("粘贴", "Paste"),"paste:","v"), (L("全选", "Select All"),"selectAll:","a")] {
            edit.addItem(withTitle: title, action: NSSelectorFromString(command), keyEquivalent: key)
        }
        NSApp.mainMenu = bar
    }
    private func syncHub() {
        guard let hub else { return }
        let ready = trusted && keys.enabled && hasMic
        if hub.ready != ready { hub.ready = ready }
        if hub.online != online { hub.online = online }
        if hub.cloud != cloud { hub.cloud = cloud }
        let input = mic.activeInputName ?? ""
        if hub.mic != input { hub.mic = input; if hub.options { hub.scanInputs() } }
    }
    func windowWillClose(_ notification: Notification) {
        guard let closing = notification.object as? NSWindow, closing === window else { return }
        mic.setMetering(false)
        hub = nil
        window = nil
    }
    func windowDidBecomeKey(_ notification: Notification) {
        if let source = notification.object as? NSWindow, source === window { hub?.refresh() }
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        present(flag ? nil : .overview)
        return true
    }
    @objc private func settings() { present(nil, settings: true) }
    @objc private func openHome() { present(.overview) }
    @objc private func openActivity() { present(.activity) }
    @objc private func openLexicon() { present(.lexicon) }
    private func present(_ page: HubPage?, settings: Bool = false) {
        if window == nil {
            prefs = Preferences()
            applyTrigger()
            let model = HubModel(prefs)
            hub = model
            model.level = { [weak self] in
                guard let self, self.mic.receiving else { return nil }
                return self.mic.meter
            }
            model.metering = { [weak self] enabled in self?.mic.setMetering(enabled) }
            model.preview = { [weak self] volume in
                guard let self, self.take == nil else { return }
                self.sounds.preview(volume: volume)
            }
            model.applied = { [weak self] value in
                self?.prefs = value
                self?.applyTrigger()
                self?.refresh()
            }
            syncHub()
            let host = NSHostingController(rootView: HubView(model: model))
            host.sizingOptions = []
            let panel = HubWindow(contentViewController: host)
            panel.title = "FlowType"
            panel.titleVisibility = .hidden
            panel.titlebarAppearsTransparent = true
            panel.titlebarSeparatorStyle = .none
            panel.styleMask = [.titled, .closable, .resizable, .miniaturizable, .fullSizeContentView]
            panel.route = { [weak model] page in model?.page = page }
            panel.isReleasedWhenClosed = false
            let screen = NSScreen.main?.visibleFrame.size ?? CGSize(width: 1280, height: 800)
            panel.minSize = NSSize(width: min(924, screen.width), height: min(570, screen.height))
            panel.setContentSize(NSSize(width: min(1170, screen.width - 54), height: min(775, screen.height - 42)))
            panel.center()
            panel.setFrameAutosaveName("FlowType.Hub")
            panel.delegate = self
            window = panel
        }
        if let page, hub?.options == false && hub?.newWord == false { hub?.page = page }
        NSApp.activate(ignoringOtherApps: true)
        if window?.isMiniaturized == true { window?.deminiaturize(nil) }
        window?.makeKeyAndOrderFront(nil)
        if settings && hub?.options == false && hub?.newWord == false { hub?.setup() }
    }
    @objc private func quit() { NSApp.terminate(nil) }
    func applicationWillTerminate(_ notification: Notification) {
        keys.uninstall()
        context.shutdown()
        mic.shutdown()
    }
}

umask(0o077)
let app = NSApplication.shared
let delegate = FlowType()
app.delegate = delegate
app.run()
