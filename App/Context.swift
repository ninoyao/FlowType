import AppKit
import ApplicationServices
import Carbon.HIToolbox
import ScreenCaptureKit
import Vision

// AX indexes are UTF-16 offsets. Keep only the text bordering the selection.
struct InputAnchor: Equatable {
    let before: String
    let after: String
    let leftOffset: Int
    let rightOffset: Int
    let selectionLength: Int
    let selectionHash: Int

    init?(_ value: String, selection: NSRange, reportedCount: Int?, rich: Bool,
          skippedLeft: Int = 0, skippedRight: Int = 0) {
        let s = value as NSString
        var cursor = selection.location
        guard cursor >= 0, cursor <= s.length + 3, selection.length >= 0,
              selection.length <= s.length - min(cursor, s.length) else { return nil }
        // Some rich editors omit invisible markers or the last 1–3 units from
        // their AX character count. Never round a known middle selection up.
        if rich, cursor > 0, selection.length == 0, skippedRight == 0, abs(cursor - s.length) <= 3,
           reportedCount == nil || reportedCount == cursor + skippedLeft {
            cursor = s.length
        }
        cursor = min(cursor, s.length)
        let prefix = s.substring(to: cursor)
        let suffix = s.substring(from: cursor + selection.length)
        before = String(prefix.suffix(400))
        after = String(suffix.prefix(96))
        leftOffset = skippedLeft + cursor - before.utf16.count
        rightOffset = skippedRight + suffix.utf16.count - after.utf16.count
        selectionLength = selection.length
        selectionHash = s.substring(with: NSRange(location: cursor, length: selection.length)).hashValue
    }

    // Only the inserted span may change. Don't learn the existing field, a
    // newly opened conversation, or a full document as a dictation correction.
    func inserted(in value: String, isSlice: Bool = false) -> String? {
        let s = value as NSString
        let start = isSlice ? 0 : leftOffset
        let end = s.length - (isSlice ? 0 : rightOffset)
        guard start >= 0, end - start >= before.utf16.count + after.utf16.count,
              s.substring(with: NSRange(location: start, length: before.utf16.count)) == before,
              s.substring(with: NSRange(location: end - after.utf16.count, length: after.utf16.count)) == after
        else { return nil }
        return s.substring(with: NSRange(location: start + before.utf16.count,
                                          length: end - start - before.utf16.count - after.utf16.count))
    }
}

private enum FieldAX {
    static func attr(_ e: AXUIElement, _ key: String) -> CFTypeRef? {
        var result: CFTypeRef?
        guard AXUIElementCopyAttributeValue(e, key as CFString, &result) == .success else { return nil }
        return result
    }

    static func element(_ e: AXUIElement, _ key: String) -> AXUIElement? {
        guard let raw = attr(e, key), CFGetTypeID(raw) == AXUIElementGetTypeID() else { return nil }
        let result = raw as! AXUIElement
        AXUIElementSetMessagingTimeout(result, 0.035)
        return result
    }

    static func read<T>(_ e: AXUIElement, _ key: String, _ type: AXValueType, _ result: inout T) -> Bool {
        guard let a = attr(e, key), CFGetTypeID(a) == AXValueGetTypeID() else { return false }
        let value = a as! AXValue
        return AXValueGetType(value) == type && withUnsafeMutablePointer(to: &result) {
            AXValueGetValue(value, type, $0)
        }
    }

    static func rect(_ e: AXUIElement?) -> CGRect? {
        var p = CGPoint.zero
        var size = CGSize.zero
        guard let e, read(e, kAXPositionAttribute, .cgPoint, &p),
              read(e, kAXSizeAttribute, .cgSize, &size), size.width > 0, size.height > 0 else { return nil }
        return CGRect(origin: p, size: size)
    }

    static func settable(_ e: AXUIElement, _ key: String) -> Bool {
        var enabled = DarwinBoolean(false)
        return AXUIElementIsAttributeSettable(e, key as CFString, &enabled) == .success && enabled.boolValue
    }

    // Batch the privacy checks, fail closed on IPC errors. Password contents
    // must not be fetched in the same request as the protection attributes.
    static func safeRole(_ e: AXUIElement) -> String? {
        var raw: CFArray?
        let keys = [kAXRoleAttribute, kAXSubroleAttribute, "AXProtectedContent", "AXSecure", "AXDOMInputType"]
        guard AXUIElementCopyMultipleAttributeValues(e, keys as CFArray, [], &raw) == .success,
              let values = raw as? [Any], values.count == keys.count,
              let role = values[0] as? String, role != kAXSecureTextFieldSubrole,
              values[1] as? String != kAXSecureTextFieldSubrole, values[2] as? Bool != true,
              values[3] as? Bool != true, (values[4] as? String)?.lowercased() != "password"
        else { return nil }
        return role
    }

    static func editable(_ e: AXUIElement, role: String) -> Bool {
        guard attr(e, kAXEnabledAttribute) as? Bool != false else { return false }
        if let explicit = attr(e, "AXEditable") as? Bool { return explicit }
        if let explicit = attr(e, kAXIsEditableAttribute) as? Bool { return explicit }
        if settable(e, kAXSelectedTextAttribute) { return true }
        return [kAXTextAreaRole, kAXTextFieldRole, kAXComboBoxRole, "AXSearchField"].contains(role)
            && settable(e, kAXValueAttribute)
    }

    static func slice(_ e: AXUIElement, from: Int, to: Int) -> String? {
        guard from >= 0, to >= from, to - from <= 32_768 else { return nil }
        var range = CFRange(location: from, length: to - from)
        var raw: CFTypeRef?
        guard let param = AXValueCreate(.cfRange, &range),
              AXUIElementCopyParameterizedAttributeValue(e, kAXStringForRangeParameterizedAttribute as CFString,
                                                         param, &raw) == .success else { return nil }
        return raw as? String
    }

    static func anchor(_ e: AXUIElement, role: String) -> InputAnchor? {
        var range = CFRange()
        let count = attr(e, kAXNumberOfCharactersAttribute) as? Int
        guard read(e, kAXSelectedTextRangeAttribute, .cfRange, &range), range.location >= 0,
              range.length >= 0, range.location < Int32.max, range.length < Int32.max else { return nil }
        var start = 0
        var omitted = 0
        let value: String
        if let count, count > 32_768 {
            start = max(0, range.location - 800)
            let end = min(count, range.location + range.length + 220)
            guard let partial = slice(e, from: start, to: end) else { return nil }
            value = partial
            omitted = count - end
        } else if let all = attr(e, kAXValueAttribute) as? String {
            value = all
        } else if let count, let partial = slice(e, from: 0, to: count) {
            value = partial
        } else { return nil }
        return InputAnchor(value, selection: NSRange(location: range.location - start, length: range.length),
                           reportedCount: count, rich: role == kAXTextAreaRole, skippedLeft: start, skippedRight: omitted)
    }

    static func inserted(_ e: AXUIElement, anchor: InputAnchor) -> String? {
        guard safeRole(e) != nil else { return nil }
        if anchor.leftOffset > 0 || anchor.rightOffset > 0,
           let count = attr(e, kAXNumberOfCharactersAttribute) as? Int {
            let end = count - anchor.rightOffset
            if count > 32_768 {
                guard let text = slice(e, from: anchor.leftOffset, to: end) else { return nil }
                return anchor.inserted(in: text, isSlice: true)
            }
        }
        guard let text = attr(e, kAXValueAttribute) as? String else { return nil }
        return anchor.inserted(in: text)
    }
}

// Some chat renderers have a native window and keyboard responder, but no
// AXFocusedUIElement. Restrict this fallback to known hosts and the exact window.
// Never manufacture a click, focus a different control, or send a Return key.
enum ChatPaste {
    static let builtIn = ["com.openai.codex", "com.openai.chat", "com.tencent.xinwechat",
                          "com.tencent.weworkmac", "com.bytedance.feishu", "com.bytedance.lark",
                          "com.larksuite.lark", "com.tinyspeck.slackmacgap"]

    static func canUseResponder(bundle: String, role: String?, secure: Bool, hasWindow: Bool,
                                chosen: [String] = []) -> Bool {
        guard !secure, hasWindow else { return false }
        // A host the user added by hand is consent for any role, including the read-only
        // AXTextArea a terminal reports. Curated hosts keep the narrower role check.
        if chosen.contains(bundle) { return true }
        guard builtIn.contains(bundle) else { return false }
        guard let role else { return true }
        return ["AXWindow", "AXWebArea", "AXGroup", "AXUnknown", "AXScrollArea"].contains(role)
    }
}

private struct FocusedInput {
    let pid: pid_t
    let app: String
    let bundle: String
    let title: String
    let window: AXUIElement?
    let field: AXUIElement?
    let anchor: InputAnchor?
    let useResponder: Bool
    var canPaste: Bool { field != nil || useResponder }

    static func current(_ client: NSRunningApplication, chosen: [String] = []) -> Self? {
        guard client.isActive, AXIsProcessTrusted(), !IsSecureEventInputEnabled() else { return nil }
        let pid = client.processIdentifier
        let ax = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(ax, 0.06)
        let bundle = client.bundleIdentifier?.lowercased() ?? ""
        #if FLOWTYPE_BENCHMARK
        // Model the missing field with our own isolated recipient. The PID,
        // window and eventual paste always belong to PasteTarget.
        let opaqueTest = bundle == "local.flowtype.pastetarget" &&
            FileManager.default.fileExists(atPath: Files.url("latency-test/opaque").path)
        let element = opaqueTest ? nil : FieldAX.element(ax, kAXFocusedUIElementAttribute)
        let policyHost = opaqueTest ? "com.openai.codex" : bundle
        #else
        let element = FieldAX.element(ax, kAXFocusedUIElementAttribute)
        let policyHost = bundle
        #endif
        var field: AXUIElement?
        var anchor: InputAnchor?
        var focusedRole: String?
        if let element {
            guard let role = FieldAX.safeRole(element) else { return nil }
            focusedRole = role
            if FieldAX.editable(element, role: role) {
                field = element
                anchor = FieldAX.anchor(element, role: role)
            }
        }
        let window = FieldAX.element(ax, kAXFocusedWindowAttribute)
        let title = window.flatMap { FieldAX.attr($0, kAXTitleAttribute) as? String } ?? ""
        let responder = field == nil && ChatPaste.canUseResponder(bundle: policyHost, role: focusedRole,
                            secure: IsSecureEventInputEnabled(), hasWindow: window != nil, chosen: chosen)
        return Self(pid: pid, app: client.localizedName ?? "", bundle: bundle,
                    title: String(title.prefix(140)), window: window, field: field, anchor: anchor, useResponder: responder)
    }

    func sameTarget(_ other: Self) -> Bool {
        guard pid == other.pid, bundle == other.bundle, title == other.title else { return false }
        if useResponder && other.useResponder {
            guard let window, let newWindow = other.window else { return false }
            return CFEqual(window, newWindow)
        }
        guard let field, let newField = other.field, CFEqual(field, newField),
              anchor == other.anchor else { return false }
        if let window, let newWindow = other.window { return CFEqual(window, newWindow) }
        return window == nil && other.window == nil
    }
}

// Use stable bundle IDs locally. Only the coarse style travels to the service.
enum AppSurface {
    static func classify(_ bundle: String) -> WritingSurface {
        switch bundle.lowercased() {
        case "com.tencent.xinwechat", "com.tencent.weworkmac", "com.bytedance.feishu",
             "com.bytedance.lark", "com.larksuite.lark", "com.tinyspeck.slackmacgap",
             "com.apple.ichat", "com.hnc.discord", "com.microsoft.teams2", "net.whatsapp.whatsapp",
             "ru.keepcoder.telegram": return .chat
        case "com.apple.mail", "com.microsoft.outlook", "org.mozilla.thunderbird",
             "com.readdle.smartemail-macos", "com.superhuman.mail": return .email
        case "com.openai.codex", "com.microsoft.vscode", "com.apple.dt.xcode", "com.todesktop.230313mzl4w4u92",
             "com.apple.terminal", "com.googlecode.iterm2", "dev.warp.warp-stable",
             "com.mitchellh.ghostty", "com.github.atom", "com.jetbrains.intellij": return .developer
        default: return .general
        }
    }
}

enum ChatExcerpt {
    private static let clients: Set<String> = [
        "com.tencent.xinwechat", "com.tencent.weworkmac", "com.bytedance.feishu",
        "com.bytedance.lark", "com.larksuite.lark", "com.tinyspeck.slackmacgap"
    ]

    // Global AX coordinates -> window-local coordinates. If a custom chat UI
    // exposes no composer, exclude its toolbar, bottom composer and sidebar.
    static func crop(window w: CGRect, field: CGRect?, lines: Int) -> CGRect? {
        guard lines > 0, w.width > 400, w.height > 300 else { return nil }
        let composer = field?.intersection(w)
        let box = composer.flatMap { $0.width >= 120 && $0.minY > w.midY ? $0 : nil }
        let bottom = (box?.minY ?? w.maxY - min(170, w.height * 0.23)) - 8
        let top = max(w.minY + 60, bottom - CGFloat(80 + min(32, lines) * 46))
        let left = box?.minX ?? w.minX + min(w.width * 0.34, 340)
        let right = box?.maxX ?? w.maxX - 10
        guard bottom - top >= 28, right - left >= 120 else { return nil }
        return CGRect(x: left - w.minX, y: top - w.minY, width: right - left, height: bottom - top).integral
    }

    static func bottom(_ items: [(CGRect, String)], count: Int) -> String {
        guard count > 0 else { return "" }
        // Vision uses a bottom-left origin. Group fragments on one baseline.
        var rows: [[(CGRect, String)]] = []
        for item in items.sorted(by: { $0.0.midY > $1.0.midY }) {
            if let row = rows.last?.first,
               abs(item.0.midY - row.0.midY) < min(item.0.height, row.0.height) * 0.5 {
                rows[rows.count - 1].append(item)
            } else {
                rows.append([item])
            }
        }
        return rows.suffix(min(count, 32)).map {
            $0.sorted { $0.0.minX < $1.0.minX }.map { $0.1 }.joined(separator: " ")
        }.joined(separator: "\n")
    }

    fileprivate static func recognize(_ input: FocusedInput, lines: Int) async -> String {
        guard lines > 0, clients.contains(input.bundle),
              !["登录", "密码", "login", "sign in", "password"].contains(where: { input.title.localizedCaseInsensitiveContains($0) }),
              !Task.isCancelled, CGPreflightScreenCaptureAccess(),
              let content = try? await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        else { return "" }
        let frame = FieldAX.rect(input.window)
        let windows = content.windows.filter { w in
            guard w.owningApplication?.processID == input.pid, w.windowLayer == 0,
                  w.frame.width > 400, w.frame.height > 300 else { return false }
            guard let frame else { return true }
            return abs(w.frame.minX - frame.minX) < 4 && abs(w.frame.minY - frame.minY) < 4 &&
                abs(w.frame.width - frame.width) < 4 && abs(w.frame.height - frame.height) < 4
        }
        guard !Task.isCancelled, windows.count == 1, let w = windows.first,
              NSRunningApplication(processIdentifier: input.pid)?.isActive == true,
              let rect = crop(window: w.frame, field: FieldAX.rect(input.field), lines: lines) else { return "" }
        let filter = SCContentFilter(desktopIndependentWindow: w)
        let config = SCStreamConfiguration()
        let scale = min(2, CGFloat(filter.pointPixelScale), 2400 / rect.width)
        config.showsCursor = false
        config.ignoreShadowsSingleWindow = true
        config.includeChildWindows = false
        config.sourceRect = rect
        config.width = Int(rect.width * scale)
        config.height = Int(rect.height * scale)
        guard let image = try? await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config),
              !Task.isCancelled else { return "" }
        return autoreleasepool {
            let request = VNRecognizeTextRequest()
            request.recognitionLevel = .accurate
            request.recognitionLanguages = ["zh-Hans", "en-US", "zh-Hant"]
            request.usesLanguageCorrection = true
            guard (try? VNImageRequestHandler(cgImage: image, options: [:]).perform([request])) != nil,
                  !Task.isCancelled else { return "" }
            let items: [(CGRect, String)] = (request.results ?? []).compactMap { observation in
                guard let match = observation.topCandidates(1).first, match.confidence > 0.25 else { return nil }
                return (observation.boundingBox, match.string)
            }
            return bottom(items, count: lines)
        }
    }
}

private final class PendingInput {
    let target: Task<FocusedInput?, Never>
    let chosen: [String]
    var vision: Task<Void, Never>?
    var snippet = ""

    init(_ client: NSRunningApplication?, lines: Int, chosen: [String]) {
        self.chosen = chosen
        target = Task.detached(priority: .userInitiated) {
            guard !Task.isCancelled, let client else { return nil }
            return FocusedInput.current(client, chosen: chosen)
        }
        guard lines > 0 else { return }
        vision = Task { @MainActor [weak self, target] in
            guard let focus = await target.value, !Task.isCancelled else { return }
            let text = await ChatExcerpt.recognize(focus, lines: lines)
            if !Task.isCancelled { self?.snippet = text }
        }
    }

    func cancel() {
        target.cancel()
        vision?.cancel()
        snippet = ""
    }
}

private struct PasteBackup {
    let change: Int
    let items: [NSPasteboardItem]

    static func stage(_ text: String) -> Self? {
        let board = NSPasteboard.general
        let previous = board.changeCount
        let items: [NSPasteboardItem] = (board.pasteboardItems ?? []).compactMap { item in
            let copy = NSPasteboardItem()
            for type in item.types {
                if let data = item.data(forType: type) { copy.setData(data, forType: type) }
            }
            return copy.types.isEmpty ? nil : copy
        }
        guard board.changeCount == previous else { return nil }
        board.clearContents()
        guard board.setString(text, forType: .string) else {
            if !items.isEmpty { board.writeObjects(items) }
            return nil
        }
        return Self(change: board.changeCount, items: items)
    }

    func restore() {
        let board = NSPasteboard.general
        guard board.changeCount == change else { return } // user's newer copy wins
        board.clearContents()
        if !items.isEmpty { board.writeObjects(items) }
    }
}

// A correction belongs to this dictation only after we have observed its
// original paste. Clearing a composer ends the association immediately.
struct Amendment {
    let original: String
    private(set) var inserted = false
    private(set) var candidate: String?
    private var lastSaved: String

    init(_ text: String) {
        original = text
        lastSaved = text
    }

    mutating func observe(_ text: String) -> Bool {
        guard !inserted || (!text.isEmpty && text.count <= original.count * 2 + 64) else {
            candidate = nil
            return false
        }
        if text == original { inserted = true }
        candidate = text
        return true
    }

    mutating func change() -> String? {
        guard inserted, let text = candidate, text != lastSaved,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        lastSaved = text
        return text
    }
}

private final class TrackedEdit {
    let id: UUID
    let pid: pid_t
    let field: AXUIElement
    let anchor: InputAnchor
    var amendment: Amendment
    var firstNotification: UInt64?
    var observer: AXObserver?
    var refresh: Task<Void, Never>?

    init(id: UUID, pid: pid_t, field: AXUIElement, anchor: InputAnchor, original: String) {
        self.id = id
        self.pid = pid
        self.field = field
        self.anchor = anchor
        self.amendment = Amendment(original)
    }

    func stop() {
        refresh?.cancel()
        if let observer {
            CFRunLoopRemoveSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(observer), .commonModes)
            AXObserverRemoveNotification(observer, field, kAXValueChangedNotification as CFString)
            self.observer = nil
        }
    }
}

// Owned by the main run loop. All AX discovery, routine sampling and Vision
// work run off it. Return is the only synchronous sample before key delivery.
final class ContextBridge {
    var onEdit: ((UUID, String) -> Void)?
    var onInserted: ((UUID, UInt64) -> Void)?
    private(set) var lastDelivery = "idle"
    private var sessions: [UUID: PendingInput] = [:]
    private var tracking: TrackedEdit?
    private var staged: (id: UUID, backup: PasteBackup, completion: (Bool) -> Void)?

    func begin(_ id: UUID, ocrLines: Int, pasteApps: [String] = []) {
        cancel(id)
        sessions[id] = PendingInput(NSWorkspace.shared.frontmostApplication, lines: ocrLines, chosen: pasteApps)
    }

    func cancel(_ id: UUID) {
        sessions.removeValue(forKey: id)?.cancel()
    }

    func selected(_ id: UUID, completion: @escaping (String?) -> Void) {
        guard let session = sessions[id] else { completion(nil); return }
        Task { @MainActor in
            let original = await session.target.value
            let selected = await Task.detached {
                guard let original, let anchor = original.anchor, (1...4000).contains(anchor.selectionLength),
                      let client = NSRunningApplication(processIdentifier: original.pid),
                      let now = FocusedInput.current(client), now.sameTarget(original), let field = now.field,
                      let text = FieldAX.attr(field, kAXSelectedTextAttribute) as? String,
                      text.hashValue == anchor.selectionHash else { return nil as String? }
                return text
            }.value
            if sessions[id] === session { completion(selected) }
        }
    }

    func collect(_ id: UUID, completion: @escaping ([String: String]) -> Void) {
        guard let session = sessions[id] else { completion([:]); return }
        Task { @MainActor in
            let input = await session.target.value
            guard sessions[id] === session, let input else { completion([:]); return }
            // Never block a short dictation waiting for OCR.
            let context = ["style": AppSurface.classify(input.bundle).rawValue, "app": input.app, "title": input.title,
                           "before": input.anchor?.before ?? "", "ocr": session.snippet]
            session.vision?.cancel()
            session.snippet = ""
            completion(context)
        }
    }

    func paste(_ text: String, id: UUID, completion: @escaping (Bool) -> Void) {
        lastDelivery = "pending"
        guard let session = sessions[id], !text.isEmpty else { completion(false); return }
        let chosen = session.chosen
        Task { @MainActor in
            let original = await session.target.value
            let current = await Task.detached(priority: .userInitiated) {
                guard let original, original.canPaste,
                      let client = NSRunningApplication(processIdentifier: original.pid),
                      let input = FocusedInput.current(client, chosen: chosen),
                      input.sameTarget(original) else { return nil as FocusedInput? }
                return input
            }.value
            guard sessions[id] === session else { return }
            cancel(id)
            if let pending = staged { settle(pending.id) }
            guard let current, current.canPaste, !IsSecureEventInputEnabled(),
                  NSWorkspace.shared.frontmostApplication?.processIdentifier == current.pid,
                  CGPreflightPostEventAccess(),
                  let down = CGEvent(keyboardEventSource: nil, virtualKey: 9, keyDown: true),
                  let up = CGEvent(keyboardEventSource: nil, virtualKey: 9, keyDown: false),
                  let backup = PasteBackup.stage(text) else {
                #if FLOWTYPE_BENCHMARK
                if LatencyRun.testing { completion(false); return }
                #endif
                lastDelivery = "clipboard"
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(text, forType: .string)
                completion(false)
                return
            }
            if let previous = tracking { publish(previous); end(previous) }
            let edit: TrackedEdit?
            if let anchor = current.anchor, let field = current.field {
                edit = TrackedEdit(id: id, pid: current.pid, field: field, anchor: anchor, original: text)
            } else {
                edit = nil
            }
            tracking = edit
            staged = (id, backup, completion)
            down.flags = .maskCommand
            up.flags = .maskCommand
            if let edit { watch(edit) }
            guard NSWorkspace.shared.frontmostApplication?.processIdentifier == current.pid,
                  !IsSecureEventInputEnabled() else {
                if let edit { end(edit) }
                staged = nil
                lastDelivery = "clipboard"
                completion(false)
                return
            }
            lastDelivery = current.useResponder ? "windowPasteRequested" : "fieldPasteRequested"
            down.postToPid(current.pid)
            up.postToPid(current.pid)
            DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(180)) { [weak self] in
                self?.settle(id)
            }
        }
    }

    private func settle(_ id: UUID) {
        guard let pending = staged, pending.id == id else { return }
        staged = nil
        // If a readable field stayed empty, leave the result available for manual paste.
        if let edit = tracking, edit.id == id, !edit.amendment.inserted, edit.amendment.candidate == "" {
            #if FLOWTYPE_BENCHMARK
            if LatencyRun.testing { pending.backup.restore() }
            #endif
            end(edit)
            lastDelivery = "clipboard"
            pending.completion(false)
        } else {
            pending.backup.restore()
            pending.completion(true)
        }
    }

    private func watch(_ edit: TrackedEdit) {
        var observer: AXObserver?
        let callback: AXObserverCallback = { _, element, _, refcon in
            guard let refcon else { return }
            let owner = Unmanaged<ContextBridge>.fromOpaque(refcon).takeUnretainedValue()
            guard let current = owner.tracking, CFEqual(current.field, element) else { return }
            if !current.amendment.inserted && current.firstNotification == nil {
                current.firstNotification = DispatchTime.now().uptimeNanoseconds
            }
            owner.sample(current, save: false, debounce: current.amendment.inserted)
        }
        if AXObserverCreate(edit.pid, callback, &observer) == .success, let observer,
           AXObserverAddNotification(observer, edit.field, kAXValueChangedNotification as CFString,
                                     Unmanaged.passUnretained(self).toOpaque()) == .success {
            edit.observer = observer
            CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(observer), .commonModes)
        }
        for delay in [0.115, 6, 18, 120] {
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self, weak edit] in
                guard let self, let edit, self.tracking === edit else { return }
                if delay == 120 { self.end(edit) }
                else { self.sample(edit, save: delay >= 6) }
            }
        }
    }

    private func sample(_ edit: TrackedEdit, save: Bool, debounce: Bool = false) {
        edit.refresh?.cancel()
        edit.refresh = Task { @MainActor [weak self, weak edit] in
            if debounce { try? await Task.sleep(nanoseconds: 25_000_000) }
            guard let edit, !Task.isCancelled else { return }
            let text = await Task.detached(priority: .utility) {
                FieldAX.inserted(edit.field, anchor: edit.anchor)
            }.value
            guard let self, self.tracking === edit, !Task.isCancelled else { return }
            self.note(text, for: edit)
            if save { self.publish(edit) }
        }
    }

    private func note(_ text: String?, for edit: TrackedEdit) {
        guard let text else { return }
        let wasInserted = edit.amendment.inserted
        if !edit.amendment.observe(text) { end(edit); return }
        if !wasInserted, edit.amendment.inserted, let ns = edit.firstNotification {
            // Validate the actual inserted span. A timer or clipboard restore is not a paste event.
            lastDelivery = "inserted"
            onInserted?(edit.id, ns)
        }
    }

    private func publish(_ edit: TrackedEdit) {
        guard tracking === edit, let text = edit.amendment.change() else { return }
        onEdit?(edit.id, text)
    }

    func beforeReturn() {
        guard let edit = tracking, NSWorkspace.shared.frontmostApplication?.processIdentifier == edit.pid else { return }
        let app = AXUIElementCreateApplication(edit.pid)
        AXUIElementSetMessagingTimeout(app, 0.018)
        guard let focused = FieldAX.element(app, kAXFocusedUIElementAttribute),
              CFEqual(focused, edit.field) else { return }
        AXUIElementSetMessagingTimeout(focused, 0.018)
        note(FieldAX.inserted(focused, anchor: edit.anchor), for: edit)
        publish(edit)
        end(edit)
    }

    private func end(_ edit: TrackedEdit) {
        edit.stop()
        if tracking === edit { tracking = nil }
    }

    func shutdown() {
        sessions.values.forEach { $0.cancel() }
        sessions.removeAll()
        if let edit = tracking { end(edit) }
        staged?.backup.restore()
        staged = nil
    }

    deinit { tracking?.stop() }
}
