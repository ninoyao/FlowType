import SwiftUI
import Speech
import AVFoundation
import UniformTypeIdentifiers

final class Recorder: ObservableObject {
    @Published var text = ""
    @Published var notice = ""
    @Published var active = false
    @Published var language = "zh-CN"
    private let audio = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var job: SFSpeechRecognitionTask?
    private var token = UUID()
    private var tap = false
    private var rules = WritingProfile()
    private var profileURL: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("rules.json")
    }
    init() {
        if let data = try? Data(contentsOf: profileURL), let p = try? JSONDecoder().decode(WritingProfile.self, from: data),
           (try? p.validate()) != nil { rules = p }
        if Handoff.read() == nil { clear() }
    }
    func load(_ result: Result<URL,Error>) {
        do {
            let url = try result.get()
            let access = url.startAccessingSecurityScopedResource()
            defer { if access { url.stopAccessingSecurityScopedResource() } }
            guard try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0 <= 8000000 else { throw CocoaError(.fileReadTooLarge) }
            let p = try JSONDecoder().decode(WritingProfile.self, from: Data(contentsOf: url))
            try p.validate()
            var copy = WritingProfile()
            copy.rules = p.rules.filter { ["replace", "snippet"].contains($0.kind) }
            try FileManager.default.createDirectory(at: profileURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONEncoder().encode(copy).write(to: profileURL, options: [.atomic, .completeFileProtection])
            rules = copy
            notice = "Imported · 已导入 \(copy.rules.count)"
        } catch { notice = "Import failed · 导入失败" }
    }
    func clear() {
        if let file = Handoff.file { try? FileManager.default.removeItem(at: file) }
    }
    func share() {
        guard var file = Handoff.file, !text.isEmpty, text.count <= 8000 else {
            notice = "Check App Group and text length · 检查共享权限和长度"
            return
        }
        let item = Handoff(version: 1, id: UUID(), expires: Date().addingTimeInterval(120), text: text)
        do {
            try JSONEncoder().encode(item).write(to: file, options: [.atomic,.completeFileProtection])
            var options = URLResourceValues()
            options.isExcludedFromBackup = true
            try file.setResourceValues(options)
            notice = "Keyboard preview ready for 2 minutes · 两分钟内可在键盘中预览"
            DispatchQueue.main.asyncAfter(deadline: .now()+121) { if Handoff.read() == nil { self.clear() } }
        } catch { clear(); notice = "Could not share · 无法共享" }
    }
    func start() {
        let id = UUID()
        token = id
        notice = "Checking permission · 检查权限"
        SFSpeechRecognizer.requestAuthorization { status in
            DispatchQueue.main.async {
                guard self.token == id else { return }
                guard status == .authorized else { self.notice = "Allow speech recognition · 请允许语音识别"; return }
                AVAudioSession.sharedInstance().requestRecordPermission { allowed in
                    DispatchQueue.main.async {
                        guard self.token == id else { return }
                        if allowed { self.record(id) } else { self.notice = "Allow microphone access · 请允许麦克风" }
                    }
                }
            }
        }
    }
    private func record(_ id: UUID) {
        guard UIApplication.shared.applicationState == .active,
              let recognizer = SFSpeechRecognizer(locale: Locale(identifier: language)),
              recognizer.supportsOnDeviceRecognition, recognizer.isAvailable else {
            notice = "Local speech unavailable · 当前语言的本地识别不可用"
            return
        }
        let input = SFSpeechAudioBufferRecognitionRequest()
        input.requiresOnDeviceRecognition = true
        input.shouldReportPartialResults = false
        request = input
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement)
            try session.setActive(true)
            let node = audio.inputNode
            let format = node.outputFormat(forBus: 0)
            guard format.sampleRate > 0, format.channelCount > 0 else { throw CocoaError(.fileReadUnknown) }
            node.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer,_ in input.append(buffer) }
            tap = true
            job = recognizer.recognitionTask(with: input) { [weak self] result, error in
                DispatchQueue.main.async {
                    guard let self, self.token == id else { return }
                    if let result, result.isFinal {
                        self.text = self.rules.expand(result.bestTranscription.formattedString)
                        self.cancel()
                        self.notice = "Review before sharing · 请核对文字"
                    } else if error != nil { self.cancel(); self.notice = "Try again · 请重试" }
                }
            }
            try audio.start()
            active = true
            notice = "Listening · 录音中"
            DispatchQueue.main.asyncAfter(deadline: .now()+55) { if self.token == id && self.tap { self.stop() } }
        } catch { cancel(); notice = "Microphone unavailable · 麦克风不可用" }
    }
    func stop() {
        guard tap else { return }
        audio.stop()
        audio.inputNode.removeTap(onBus: 0)
        tap = false
        request?.endAudio()
        try? AVAudioSession.sharedInstance().setActive(false)
        notice = "Transcribing · 识别中"
        let id = token
        DispatchQueue.main.asyncAfter(deadline: .now()+10) { if self.token == id { self.cancel() } }
    }
    func cancel() {
        stop()
        token = UUID()
        job?.cancel()
        job = nil
        request = nil
        active = false
        notice = ""
    }
}

@main struct FlowTypeMobile: App {
    @StateObject private var recorder = Recorder()
    @State private var importing = false
    @Environment(\.scenePhase) var phase
    var body: some Scene {
        WindowGroup {
            NavigationStack {
                Form {
                    Section("On-device · 本地听写") {
                        Picker("Language", selection: $recorder.language) {
                            Text("普通话").tag("zh-CN")
                            Text("English").tag("en-US")
                        }.pickerStyle(.segmented).disabled(recorder.active)
                        Button(recorder.active ? "Stop · 完成" : "Dictate · 开始听写") {
                            if recorder.active { recorder.stop() } else { recorder.start() }
                        }
                        if recorder.active { Button("Cancel · 取消") { recorder.cancel() } }
                        Text(recorder.notice).font(.footnote)
                    }
                    Section("Review · 核对文字") {
                        TextEditor(text: $recorder.text).frame(minHeight: 125)
                        Button("Copy · 复制") { UIPasteboard.general.string = recorder.text }
                        Button("Share with keyboard · 发送到键盘") { recorder.share() }
                        Button("Clear · 清除", role: .destructive) { recorder.clear(); recorder.text = ""; recorder.notice = "" }
                    }.disabled(recorder.active)
                    Button("Import trusted rules · 导入可信纠错和短语") { importing = true }.disabled(recorder.active)
                }.navigationTitle("FlowType")
            }
            .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { recorder.load($0) }
            .onChange(of: phase) { p in
                if p == .background { recorder.cancel() }
                if p == .active && Handoff.read() == nil { recorder.clear() }
            }
        }
    }
}
