# FlowType · Agent installation and maintenance

For Windows x64, see [Windows/README.md](Windows/README.md) or [Windows/README.zh-CN.md](Windows/README.zh-CN.md).
Use the per-user Windows installer and diagnostics there. Run the synthetic tests without touching the
microphone or user documents. Keep real microphone testing opt-in. The installation instructions below cover macOS.

这是可安装的完整项目。收到安装请求时，先检查已有安装，复用下方脚本，无需重新开发。普通听写无需密钥。不要把个人数据带到另一台电脑。用用户的语言报告结果。

FlowType is an existing bilingual menu bar app. For installation requests, use the shipped installer. No scaffolding, source edits, GitHub credentials, separate API server, manual model conversion or Apple developer account are needed. A ZIP extraction works. Run from the directory containing this file. Keep changes inside the requested scope. See [README.md](README.md) for user-facing behavior and data handling.

## Install on the recipient's Mac

1. Work locally in the signed-in user's graphical session, without sudo. Require native Apple Silicon (uname -m returns arm64) and macOS 15+. On Intel, another OS or a remote Linux workspace, explain the host requirement. A remote checkout alone cannot install on the user's Mac.
2. If ~/Applications/FlowType.app exists, run `bash Scripts/doctor.sh verify` first. A healthy install needs no reinstall. Resolve missing permissions separately. For a requested update see below. Never overwrite an unrelated app or terminate an unknown port owner.
3. For a fresh install run `bash Scripts/doctor.sh preflight`. Resolve missing tools and rerun. Use `xcode-select --install` for [Apple command line tools](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools/). Wait for the system installer. Use `brew install uv` with existing Homebrew or follow [uv installation](https://docs.astral.sh/uv/getting-started/installation/). Reopen the shell if needed. If ZIP extraction lost permissions, restore the tracked modes with `chmod +x Scripts/*.sh`. Check free space for the model (~2.3 GB here), Python environment (~0.5 GB here), downloads, caches and tools. Network access to Python distributions, package indexes and Hugging Face is needed.
4. Explain that installation creates a local signing identity, installs login tasks for this account and keeps a local model resident. Run `bash Scripts/install.sh` once. Wait for it to finish. It creates a Python 3.12 environment, syncs Service/requirements.lock, downloads the pinned Qwen3-ASR-1.7B-8bit model, checks the weight digest, builds and signs Swift, installs the app, service and daily review. The signing key belongs to this user. Keep it across upgrades. No manual launchctl setup or duplicate server process.
5. Run `bash Scripts/doctor.sh verify`. It waits up to 90 seconds for the registered app and authenticated local model. Exit 0 means basic checks passed. Exit 2 after PASS means permissions or shortcut activation still need attention. Other failures require diagnosis. The script does not use the microphone or print secrets. A loaded review job can be idle. If an install failed, check the error before retrying.

## User actions and acceptance

- Guide the user through macOS Privacy & Security. Grant Accessibility to ~/Applications/FlowType.app. Request Microphone from the waveform menu. Only enable Input Monitoring if prompted by FlowType. Reopen if macOS requires it. Screen Recording is optional for chat OCR. Never reset system privacy settings, bypass security checks or automate consent.
- Run verify again. Expect accessibility, microphone and hotkey true. At idle audioActive should be false. screenCapture false is fine. Check actual insertion separately. For a silent synthetic ASR test run `bash Scripts/check.sh` after verification. It needs the Tingting and Samantha voices. Inspect the returned sentences. A missing voice can prevent this test independently of model health. Its median measures local ASR requests only.
- Have the user test in a blank local TextEdit document. Tap Fn, wait for the sound or waveform, say “明天下午跟 Alex review API”, tap Fn again. Expect insertion at the cursor with no Return. Verify the mic releases. Esc cancels. Avoid live chats. Use `bash Scripts/check-mic.sh` only when a real microphone test is requested. If Fn conflicts with another dictation tool, offer Left Option in settings. Changing the system Globe key action affects the entire account and is optional.
- Report what was checked, pending user actions and untested behavior. Distinguish model readiness from real dictation and paste. Never claim a successful end-to-end test from a health response.

## Privacy and troubleshooting

- Start with local transcription. Fresh installs have no cloud key. Natural is the default. Basic cleanup and short-phrase routing work offline. Verbatim skips rewriting. If a translation request fails, return the original transcript. When upgrading to 1.3, use the full installer so the service, policy and optional worker entry point update together. For cloud use let the user enter their own key in Settings. Explain costs and disclosure of text, app/window, preceding text, recent history, vocabulary, preferences and matching OCR terms. Audio and screenshot pixels stay local. Keep existing preferences on updates.
- Never paste credentials, history, clipboard content, signing material or raw logs into chat, issues, commits or archives. ~/.config/flowtype/ contains plaintext keys.json, .token, config.json, memory.json, history.sqlite3 and possibly pending/ audio after failures. Preserve these files. Read only necessary diagnostics locally. Report redacted errors.
- Check ~/Library/Logs/FlowType/{input,service,review}.log and the corresponding gui/UID/local.flowtype.{input,service,review} jobs. The service binds 127.0.0.1 port 49361. On a conflict use `lsof -nP -iTCP:49361 -sTCP:LISTEN` and identify the owner. Never send a token to a foreign listener. Do not expose this port.
- Interrupted download with existing weights can skip missing files on rerun. With the installed environment, resume the exact hf download command from Scripts/install.sh using the support variable below, then rerun the full installer. For corrupt weights use the same pinned download with --force-download. Keep checksum verification. For signing errors preserve signing/ and diagnose Scripts/sign.sh before changing any identity.
- If the service works but text only copies, check Accessibility, active editable focus, secure input and window changes. Custom chat UIs may allow a paste request without readable confirmation. See README for lastDelivery meanings.

## Version 1.3 development

- Keep Shared/Sources/FlowTypeCore in the build. Run `swift run --package-path Shared CoreChecks` to validate the shared finish contract without Xcode. See [architecture](docs/MOBILE.md). Keep keyboard-extension code independent of AppKit and the Python runtime.
- For synthetic cleanup comparisons use the installed Python and [Scripts/evaluate.py](Scripts/evaluate.py). The [history replay](docs/EVALUATION.md) requires an explicit request to evaluate local data. Never share private data or reports in a PR.
- [Local Qwen3](docs/LOCAL_MODEL.md) is optional. Only run `bash Scripts/local-model.sh setup` when requested. Select the preset and save. The service manages a private worker. Do not start the developer HTTP server for normal use.
- Run a full install after changing Service, Scripts/local_model.py or the finish protocol. Regular updates preserve model data and the local identity.

## Updates, tests and stopping

From the checkout, set the shell variable for commands that use it.

```bash
support="$HOME/Library/Application Support/FlowType"
```

- Full update from trusted new sources, including Python or model changes, uses `bash Scripts/install.sh`. For an existing working backend and Swift-only update use `bash Scripts/install.sh --app-only`. Finish dictation first. These actions restart jobs. Verify afterwards.
- Stop and unregister all three jobs with `"$support/venv/bin/python" Scripts/agents.py --unload`. This retains app, data, model and signing identity. Full install registers jobs again. Deleting the source directory alone does not stop jobs.
- For requested development, reuse the components below. Run `bash Scripts/test.sh` with the installed Python environment. It checks Swift and isolated Python behavior. Run `bash -n Scripts/doctor.sh` for diagnostic changes. Never install a benchmark build for normal use.

| Area | Existing implementation |
| --- | --- |
| App lifecycle, Fn, on-demand audio, HUD and sounds | App/main.swift, Hotkeys.swift, Audio.swift, HUD.swift, Sounds.swift |
| Accessibility, OCR, insertion and edit tracking | App/Context.swift and App/main.swift |
| Local API client and failed-audio recovery | App/Service.swift |
| UI, preferences, bilingual strings | App/Hub.swift, Options.swift, Settings.swift, Localization.swift and both .lproj directories |
| Local ASR, polish, deduplication, SQLite and daily learning | Service/server.py, language.py, policy.py, storage.py and local_worker.py |
| Build, per-user signing and LaunchAgents | Scripts/build.sh, sign.sh and agents.py |
