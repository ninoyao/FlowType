# Sharing dictation across Mac, iPhone and a keyboard extension

**1.4 source preview** · [Build and test iOS and Android](MOBILE_PREVIEW.md). The design below describes the 1.3 baseline. The iOS app now uses the shared writing rules, system speech recognition and an explicit, time-limited keyboard handoff. No paired network service is required.

**1.4 开发预览** · [移动端构建和测试](MOBILE_PREVIEW.md)。下方保留 1.3 架构设计作为参考。

## Boundaries

| Component | Available now | Next iOS implementation |
| --- | --- | --- |
| Capture and trigger | Fn, AVAudioEngine, trailing silence and segmentation in the Mac app | A foreground recording control with explicit microphone permission in the containing app |
| Recognition | Local MLX service receives 16 kHz mono PCM WAV and returns ordered text segments | Benchmark an on-device recognizer on the phone. Keep its vendor types behind a segment-producing adapter |
| Portable core | Foundation-only [Dictation.swift](../Shared/Sources/FlowTypeCore/Dictation.swift) | Link the same FlowTypeCore product into both targets. No Python or AppKit dependency |
| Cleanup | [Pure policy](../Service/policy.py), provider adapter, optional isolated local model | Run the same [fixtures](../Tests/fixtures/polish.json) against a native policy port or a separately authorized service implementing the same contract |
| Delivery | Accessibility checks and a clipboard transaction on macOS | Keyboard preview, explicit insert through textDocumentProxy, or user-initiated copy in the app |
| Learning | Private SQLite history and bounded local review | Keep learning in the containing app. Start with explicit corrections only |

The Mac build passes the package source to swiftc so it still works with just Command Line Tools. Add `Shared/` as a local Swift package in Xcode and import `FlowTypeCore` in the future targets. Run `swift run --package-path Shared CoreChecks` to validate the wire format and fallback behavior. Keep the package free of networking, keys, app identity lookup, microphone access and disk I/O.

## Finish contract v1

The containing app owns an utterance UUID from confirmation through retries. Join recognized segments in capture order with `TranscriptSegments.join`. Drop late responses for canceled IDs. An adapter may implement the contract in process. On the Mac, LocalService encodes FinishRequest to an authenticated POST /finish at loopback only.

```json
{
  "schema": 1,
  "id": "032de33b-5024-4d38-acdd-8ec2d35286f8",
  "mode": "dictate",
  "raw": "嗯，好的。",
  "context": {"style": "chat"},
  "asr_ms": 240,
  "elapsed_ms": 270,
  "audio_ms": 1350,
  "benchmark": false
}
```

```json
{"output": "好的。", "status": "fast", "polish_ms": 1}
```

- The server accepts clients omitting schema as version 1 for compatibility and rejects unknown versions. Times are nonnegative milliseconds. The illustration uses synthetic values.
- Mode is dictate or translate. Polishing level and provider are separate device preferences. Context is optional. Only the small set of approved fields crosses the Swift boundary. Style is general, chat, email or developer. Use general when uncertain. Never infer the host app using private APIs. Supply no history, trailing text, title or screenshots from a keyboard by default.
- Raw, fast and offline return usable local text. Ok means model output passed validation. Guarded, timeout and error preserve a fallback. Only duplicate suppresses insertion. Keep status identifiers lowercase in JSON. Benchmark is reserved for synthetic tests. The Mac service skips provider calls and history writes in this mode.
- Keep provider authorization in the containing app, scoped to the endpoint and stored in Keychain on mobile. Do not copy the Mac token or plaintext preferences to a phone. An iPhone's loopback address belongs to the phone. Never expose the Mac service on the LAN to make this work.

## Keyboard handoff to prototype

Apple documents that [keyboard extensions lack microphone access and secure fields use the system keyboard](https://developer.apple.com/library/archive/documentation/General/Conceptual/ExtensibilityPG/CustomKeyboard.html). Check the [current open access rules](https://developer.apple.com/documentation/uikit/configuring-open-access-for-a-custom-keyboard) on the target OS before choosing any shared storage. Full Access does not provide a microphone recording interface to the keyboard.

1. Begin with recording and reviewing in the foreground app. The user can explicitly copy a result. The basic workflow needs no keyboard extension.
2. Offer a separate action to share a single finished result with the keyboard. In a shared App Group, keep only a version, opaque ID, short expiry and final plain text. Protect files, exclude them from backups and expire them on cancel, replacement or timeout. Never share audio, credentials, AX data, raw history or the learning database. Treat the handoff as optional.
3. In the keyboard, show a preview only after an explicit request. Recheck expiry and identity on tap. Insert with `textDocumentProxy.insertText` into the field the user selected. Do not switch apps, automatically insert on focus or simulate Return. In read-only shared-container mode, store the consumed ID inside the extension's own sandbox to avoid duplicate inserts. Let the containing app clean up the expired item.
4. If the host excludes third-party keyboards, storage is unavailable or the system replaces the keyboard, leave the result available in the containing app. Never retry into another field automatically. No continuous background recording or cross-app keystroke monitoring.

## Milestones and acceptance

First build the phone recorder and a fake recognizer against the shared package. Then compare real on-device models on physical devices for cold start, time to usable text, battery, memory pressure and bilingual fidelity. Test cleanup with the same fixture set plus unseen inputs. Finally exercise the keyboard on secure fields, denied permissions, offline mode, application switches, expired items, repeated taps and process termination. Measure stop-to-preview and tap-to-insert separately. Proxy insertion is a request and cannot be counted as verified Mac AX delivery.
