import AppKit

// Device-specific bits from IOKit/hidsystem/IOLLEvent.h. The generic .maskShift
// and .maskAlternate alone cannot distinguish the two sides of the keyboard.
struct TriggerGesture {
    var useFn = true
    enum Intent { case start, stop, ignore }
    enum Action: Equatable { case preRecord, discard, toggle(Bool), hold(Bool), finish }
    private var active: Intent = .ignore
    private var pressed = false
    private var leftShift = false
    private var translate = false
    private var holding = false
    private var dual = false
    private var start: UInt64 = 0

    mutating func interrupt() -> Action? {
        // After a hold is confirmed, a HUD click or scroll is no longer
        // evidence of an unconfirmed Fn chord. Keep listening for key-up.
        if holding { return nil }
        let discard = active == .start
        active = .ignore
        holding = false
        return discard ? .discard : nil
    }
    mutating func reset() -> Action? {
        holding = false
        pressed = false
        leftShift = false
        return interrupt()
    }
    mutating func expireTap(_ stamp: UInt64) -> Action? {
        guard active == .start, !dual, stamp == start else { return nil }
        return reset()
    }
    mutating func holdIfDue(_ stamp: UInt64) -> Action? {
        guard active == .start, dual, !holding, stamp == start else { return nil }
        holding = true
        return .hold(translate)
    }
    mutating func flags(_ code: Int, _ flags: CGEventFlags, _ time: UInt64, dual: Bool, intent: Intent) -> Action? {
        if code == 56 {
            leftShift = flags.rawValue & 0x02 != 0 || (flags.contains(.maskShift) && flags.rawValue & 0x04 == 0)
            if pressed && leftShift && !holding { translate = true }
            return nil
        }
        // Fn is kVK_Function (63). Arrows and F-keys can also carry the Fn
        // mask but never trigger dictation merely by carrying that mask.
        guard code == (useFn ? 63 : 58) else { return interrupt() }
        let down = useFn ? flags.contains(.maskSecondaryFn) :
            (flags.rawValue & 0x20 != 0 || (flags.contains(.maskAlternate) && flags.rawValue & 0x40 == 0))
        guard pressed != down else { return nil }
        pressed = down
        if down {
            let excluded: CGEventFlags = useFn ? [.maskCommand, .maskControl, .maskAlternate] :
                                                [.maskCommand, .maskControl, .maskSecondaryFn]
            guard flags.intersection(excluded).isEmpty,
                  flags.rawValue & (0x04 | 0x40) == 0 else { return nil }
            self.dual = dual
            translate = flags.contains(.maskShift) && (leftShift || flags.rawValue & 0x02 != 0)
            active = intent
            start = time
            return active == .start ? .preRecord : nil
        }
        defer { active = .ignore; holding = false }
        if active == .ignore { return nil }
        if holding || active == .stop { return .finish }
        // In toggle-only mode a sustained modifier is not a tap.
        if !self.dual && time > start && time - start > 600_000_000 { return .discard }
        return .toggle(translate)
    }
}

final class Hotkeys {
    var dual = false
    var intent: () -> TriggerGesture.Intent = { .ignore }
    var onAction: (TriggerGesture.Action) -> Void = { _ in }
    var onEscape: () -> Bool = { false }
    var onReturn: () -> Void = {}
    var onEditCommand: (Int) -> Bool = { _ in false }
    var onRepaste: () -> Void = {}
    private var gesture = TriggerGesture()
    var useFn: Bool {
        get { gesture.useFn }
        set {
            guard newValue != gesture.useFn else { return }
            if let action = gesture.reset() { onAction(action) }
            gesture.useFn = newValue
        }
    }
    private(set) var fnPresses = 0
    private var tap: CFMachPort?
    private var source: CFRunLoopSource?
    private var swallowed = Set<Int>()
    var enabled: Bool { tap.map { CGEvent.tapIsEnabled(tap: $0) } ?? false }

    func install() {
        guard !enabled else { return }
        if let tap, CFMachPortIsValid(tap) {
            CGEvent.tapEnable(tap: tap, enable: true)
            return
        }
        let types: [CGEventType] = [.flagsChanged, .keyDown, .keyUp, .leftMouseDown, .rightMouseDown, .otherMouseDown, .scrollWheel]
        let mask: CGEventMask = types.reduce(0) { $0 | (1 << $1.rawValue) }
        let callback: CGEventTapCallBack = { _, type, event, context in
            if let context {
                let owner = Unmanaged<Hotkeys>.fromOpaque(context).takeUnretainedValue()
                if owner.consume(type, event) { return nil }
            }
            return Unmanaged.passUnretained(event)
        }
        guard let port = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .defaultTap,
                                           eventsOfInterest: mask, callback: callback,
                                           userInfo: Unmanaged.passUnretained(self).toOpaque()) else { return }
        tap = port
        source = CFMachPortCreateRunLoopSource(nil, port, 0)
        CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
        CGEvent.tapEnable(tap: port, enable: true)
    }
    func uninstall() {
        if let action = gesture.reset() { onAction(action) }
        if let source { CFRunLoopRemoveSource(CFRunLoopGetMain(), source, .commonModes) }
        if let tap { CFMachPortInvalidate(tap) }
        tap = nil
        source = nil
        swallowed.removeAll()
    }
    func consume(_ type: CGEventType, _ event: CGEvent) -> Bool {
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
            if let action = gesture.reset() { onAction(action) }
            swallowed.removeAll()
            if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
            return false
        }
        let code = Int(event.getIntegerValueField(.keyboardEventKeycode))
        // Some keyboards include extra key events as well as the actual Fn
        // flagsChanged pair. Never let those cancel or double-toggle the take.
        // Globe's system input-source shortcut is handled separately by macOS.
        if useFn && code == 63 && (type == .keyDown || type == .keyUp) { return true }
        if type == .keyUp { return swallowed.remove(code) != nil }
        if type == .flagsChanged {
            if code == 63 && event.flags.contains(.maskSecondaryFn) { fnPresses += 1 }
            let time = event.timestamp
            if let action = gesture.flags(code, event.flags, time, dual: dual, intent: intent()) {
                onAction(action)
                if action == .preRecord {
                    let isDual = dual
                    DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(isDual ? 320 : 601)) { [weak self] in
                        guard let self else { return }
                        let due = isDual ? self.gesture.holdIfDue(time) : self.gesture.expireTap(time)
                        if let due { self.onAction(due) }
                    }
                }
            }
            // Consume only the dedicated modifier transitions. Fn+Delete,
            // arrows, media keys etc. retain their native flags and pass through.
            return useFn && code == 63
        }
        if let action = gesture.interrupt() { onAction(action) }
        guard type == .keyDown else { return false }
        if swallowed.contains(code) { return true }
        if code == 36 || code == 76 { onReturn() }
        if code == 53 && onEscape() { swallowed.insert(code); return true }
        let flags = event.flags.intersection([.maskControl,.maskCommand,.maskAlternate,.maskShift])
        if flags == [.maskControl, .maskCommand], [14,38,40].contains(Int(code)), onEditCommand(Int(code)) {
            swallowed.insert(code)
            return true
        }
        if code == 9 && flags == [.maskControl, .maskCommand] {
            onRepaste()
            swallowed.insert(code)
            return true
        }
        return false
    }
}
