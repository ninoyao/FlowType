# FlowType

**English** · [简体中文](README.zh-CN.md)

**FlowType is a voice typing app for macOS and Windows.** Speak in English, Mandarin, or both in the same sentence. Tap your shortcut to start, then tap again to insert the text at your cursor.

Speech recognition runs on your computer. Offline dictation needs no API key. Both versions support a personal dictionary, searchable history and optional rewriting and translation.

| | macOS | Windows |
| --- | --- | --- |
| Availability | Stable · menu bar | Preview · system tray |
| Requirements | Apple Silicon · macOS 15 or later | Windows 10 or 11 · x64 |
| Default shortcut | **Fn** | **Right Ctrl** (switch to F8 in Settings → General) |
| Speech recognition | Apple Silicon via MLX | CPU or compatible NVIDIA GPU via CUDA |
| Get started | [Install on macOS](#install) | [Install on Windows](Windows/README.md) |

[Download source ZIP for both platforms](https://github.com/ninoyao/FlowType/archive/refs/heads/main.zip) · [What’s new in 1.4](CHANGELOG.md) · [MIT license](LICENSE)

**New in 1.4** · Open Dictionary → Writing tools for replacements, snippets, app modes and voice edits with a preview. [Examples](docs/WRITING.md) · [Release notes](CHANGELOG.md) · [Mobile developer previews](docs/MOBILE_PREVIEW.md)

## macOS guide

The rest of this page covers the Mac app. The [Windows guide](Windows/README.md) covers setup, shortcuts, privacy and troubleshooting on Windows.

[Install](#install) · [First dictation](#first-dictation) · [Shortcuts](#shortcuts) · [Privacy](#privacy) · [Maintenance](#maintenance)

On macOS, the speech model stays loaded between sessions and the microphone turns off after each recording.

## Install

FlowType builds from source on your Mac. The first install needs internet access for Python dependencies and the [Qwen3-ASR-1.7B-8bit model](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-8bit). Allow about 2.3 GB for the model plus space for build tools, Python and caches.

### With a coding agent

[Download the source ZIP](https://github.com/ninoyao/FlowType/archive/refs/heads/main.zip), extract it, and open the folder in an agent that can run commands on the target Mac. Give it this prompt.

> Read [AGENTS.md](AGENTS.md) first. Install and verify FlowType on this Mac using the existing scripts. Check for an existing installation, preserve my settings and start with local dictation. Tell me which permissions I need to grant and which tests still need me.

### From Terminal

Install the [Xcode Command Line Tools](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools/) and [uv](https://docs.astral.sh/uv/getting-started/installation/). Run the following as your signed-in desktop user, without sudo. If you already extracted the ZIP, open Terminal in its root folder and skip the first two commands.

```bash
git clone https://github.com/ninoyao/FlowType.git
cd FlowType
bash Scripts/doctor.sh preflight
bash Scripts/install.sh
bash Scripts/doctor.sh verify
```

Wait for each step to succeed before continuing. The installer creates a Python 3.12 environment, checks the model weights, builds the Swift app and signs it with a local identity. It installs `~/Applications/FlowType.app` and registers three per-user tasks for the menu bar app, the local service and a daily review.

**Already installed?** Start with `bash Scripts/doctor.sh verify`. A running service occupies the port that preflight checks. If verification reports PASS but exits with code 2, grant the permissions below and run verification again.

## First dictation

1. Open the waveform menu and grant **Accessibility** and **Microphone** in System Settings → Privacy & Security. Enable **Input Monitoring** only if FlowType asks. Reopen the app if macOS prompts you. Screen Recording is optional.
2. Open a blank TextEdit document and click where you want the text. Tap **Fn** or the Globe key. Wait for the waveform or start tone.
3. Say “明天下午跟 Alex review 一下 API” and tap **Fn** again. The text should appear at the cursor. FlowType sends a paste shortcut without pressing Return.
4. To change the interface, choose **Language / 语言** in the waveform menu or **Settings → General → App language**. Choose the system default, English or Simplified Chinese. Speech recognition works across both languages regardless of the interface setting.

If Fn switches input sources, set the Globe key action to **Do Nothing** in System Settings → Keyboard. This affects the whole account, even after you quit FlowType. You can also choose Left Option in FlowType or reassign another dictation tool using the same shortcut.

## Shortcuts

| Action | Result |
| --- | --- |
| Tap Fn | Start or finish dictation |
| Fn + Left Shift | Start Chinese-to-English translation. Tap Fn to finish |
| Hold Fn in **Tap or hold** mode | After 320 ms, recording continues until you release the key |
| Esc or × | Cancel recording or discard a result before insertion |
| ✓ | Finish recording and insert the result |
| Control + Command + V | Paste the most recent result again |
| Click a recent transcript in the menu | Copy the full text. The menu shows up to 18 characters per entry |

In **Tap to toggle** mode, holding the key longer than 600 ms cancels the trigger. Key combinations, clicks and scrolling cancel a pending trigger before the microphone opens. Sleep cancels an active recording.

### Where your text goes

FlowType checks the original field and window before pasting. It restores the clipboard after about 180 ms unless you copied something else. If focus changes, secure input is active or no eligible target is available, the result stays on the clipboard.

Some chat apps hide their text fields from macOS Accessibility. FlowType can send a paste request to a supported app when its foreground window and title still match. **Settings → Paste targets → Add App…** extends this behavior to apps you choose. Save the list to apply it. FlowType cannot verify insertion or learn edits through this fallback.

**Take care with terminals.** A terminal may interpret line breaks in pasted text as commands to submit. Leave terminals off the list if you want to review the clipboard first.

### Sound and timing

In **Audio**, select a microphone, adjust the start and stop tones or mute supported output devices during recording. The start tone follows the first audio frame. The stop tone plays after the final audio is captured. Canceling skips the stop tone. If the selected microphone disconnects, FlowType temporarily uses the system default.

Under **Speech & polish**, the default stop behavior waits for 50 ms of silence, up to 0.30 seconds. Set the silence threshold to zero to disable early stopping, or the maximum tail to zero to stop immediately. After 5.5 seconds of speech, a pause of at least 350 ms lets FlowType transcribe the preceding segment in the background. It combines segments in order before requesting a single rewrite.

## History and personalization

Choose **Open FlowType** from the waveform menu. Closing the window keeps dictation available. Use Command + 1, 2 or 3 to switch pages and Command + comma to open settings.

- **Home** shows 25 weeks of activity, speaking rate and median time from stop to verified insertion across the latest 100 confirmed samples.
- **History** groups entries by date. Use Command + F to search transcripts, results and observed edits. Expand an entry to compare versions and timings.
- **Dictionary** accepts individual terms, batches or UTF-8 CSV files. Quote phrases containing commas. Saved terms apply to the next dictation. You can pin recent terms to keep them.
- **Personalization** shows recurring corrections, style preferences and timing suggestions. A local review at 03:15 uses the last seven days to update up to 24 corrections, 32 recent terms and a limited set of preferences. Suggestions never change settings automatically.

## How much should FlowType edit?

Choose a level in **Speech & polish**. Your existing provider and dictionary carry over on upgrade.

| Level | What happens |
| --- | --- |
| Verbatim | Insert the original ASR text. Dictation skips the polishing model. Fn + Left Shift still requests translation. |
| Natural (default) | Remove clear hesitations and stutters, keep the speaker's tone and handle explicit corrections. Common replies like “Sounds good” can skip model inference. |
| Concise | Tighten wording and remove redundant phrasing. Local rules make a few conservative edits. A capable model can restructure longer sentences. |

For example, “嗯，明天下午三点，不对，四点见。” becomes “明天下午四点见。” The word 那个 stays in “那个蓝色的按钮在哪儿？” because it identifies a particular button.

- **Faster short phrases** applies to Natural. Ambiguous phrases and translation still take the model path if configured.
- **Match the app** recognizes selected native chat, development and mail apps by bundle ID. Unknown apps use general style. This never translates automatically. Local rules handle narrow formatting cases such as dictionary capitalization in developer tools. Cloud prompts can also adapt phrasing.
- **Personalization → Learn filler words** looks for a small set of recurring phrases deleted at pauses in at least three edits, with at least 75% agreement among applicable edits. The daily review keeps up to eight markers. Disable it to stop applying suggestions immediately. The next review clears the list.
- **History** marks fast, verbatim and fallback results. Check the original transcript if a result looks wrong. The validator checks numbers, negations, certain names, technical identifiers and question marks. It can miss changes or reject valid edits.

## Optional rewriting and translation

For an offline text model, follow the [local Qwen3 setup and benchmarks](docs/LOCAL_MODEL.md). This optional worker has a stricter edit limit than a cloud model and may leave complex phrasing alone.

For cloud processing, open **Speech & polish → Polishing & translation**, choose a provider, enter your own API key and save. DeepSeek Flash is the default preset. FlowType also supports Gemini Flash Lite and OpenAI-compatible endpoints. Provider charges may apply.

For a custom provider, enter the API root, such as `https://api.openai.com/v1`. A local OpenAI-compatible server can use `http://127.0.0.1:8000/v1` with a blank key. Requests use direct IPv4 connections without environment proxies or redirects. The default timeout is 1,800 ms, configurable through `timeout_ms` in `config.json`.

If the model is unavailable, times out or fails validation, dictation uses the local cleanup result. Failed translations keep the original transcript. Choose **Local transcription only** to keep dictation offline.

## Privacy

- **Speech** runs in a local MLX service bound to `127.0.0.1:49361`. It requires a random local token and rejects requests carrying an Origin header. The service warms the model at startup.
- **Cloud requests** can include the transcript, app name, window title, text before the cursor, up to three recent dictations from the past ten minutes, dictionary entries, learned preferences and matching terms. Audio and screenshot pixels stay on your Mac.
- **Chat recognition** uses Apple Vision locally in WeChat, WeCom, Feishu, Lark and Slack. With polishing enabled, choose **Allow Chat Recognition…** and grant Screen Recording if you want this feature. Only matching terms from OCR can reach the provider. Screenshots stay in memory. Set OCR lines to zero to disable it.
- **Recording recovery** is the exception to in-memory audio processing. If local transcription still fails after reconnecting, FlowType may save a WAV and translation flag under `~/.config/flowtype/pending/`. Choose **Retry Saved Recording** to copy the recovered result and remove the saved recording. Cloud failures alone do not save audio.
- **Local files** live in `~/.config/flowtype/`. Preferences and vocabulary are in `config.json`, learned data in `memory.json`, and provider keys in `keys.json` as plaintext with owner-only permissions (0600). Remove keys in settings. Keep this directory private.
- **History** stays in `history.sqlite3`. The seven-day review window does not delete older entries. For the most recent observable insertion, FlowType checks for edits after 6 and 18 seconds and before Return. Tracking ends on send, clearing the field or after 120 seconds.

## Maintenance

Run these commands from the source directory as needed. Finish recording before updating.

| Task | Command |
| --- | --- |
| Verify the app, permissions, model and login tasks | `bash Scripts/doctor.sh verify` |
| Test local ASR with synthetic speech using the Tingting and Samantha voices | `bash Scripts/check.sh` |
| Briefly open the microphone for a device test | `bash Scripts/check-mic.sh` |
| Run Swift and Python tests with the installed environment | `bash Scripts/test.sh` |
| Update a Git checkout | `git pull --ff-only` |
| Install the updated sources, keeping settings and history | `bash Scripts/install.sh` |
| Rebuild only the app with an existing compatible service | `bash Scripts/install.sh --app-only` |
| Run the local review now | `launchctl kickstart "gui/$(id -u)/local.flowtype.review"` |

To stop and unregister all three tasks while keeping the app, model, signing identity and data, run this from the source directory.

```bash
"$HOME/Library/Application Support/FlowType/venv/bin/python" Scripts/agents.py --unload
```

The LaunchAgents are in `~/Library/LaunchAgents/local.flowtype.{input,service,review}.plist`. Logs are in `~/Library/Logs/FlowType/`. Preserve `~/Library/Application Support/FlowType/signing/` across updates so the app retains its signing identity. macOS decides whether to request permission again.

### Reading diagnostics

In `~/.config/flowtype/status.json`, `microphone` means access is granted. At idle, `audioActive` should be false. The `hotkey` flag shows whether the keyboard listener is active.

Check `lastDelivery` if text is missing. The value `inserted` means FlowType verified the text in the field. The value `windowPasteRequested` means FlowType sent a paste request without confirmation. The value `clipboard` means the result was copied for manual use.

Only confirmed insertions count toward end-to-end latency (`total_ms`). Timing starts when you trigger stop and excludes clipboard restoration. Unconfirmed results contribute only backend timing (`backend_ms`). The synthetic ASR test measures local requests. To check actual insertion, repeat the TextEdit test above.

See [AGENTS.md](AGENTS.md) for installation and troubleshooting, [offline evaluation](docs/EVALUATION.md) for reproducible comparisons, and [the shared Swift core and mobile plan](docs/MOBILE.md) for the iOS architecture. There is no mobile app in this release.
