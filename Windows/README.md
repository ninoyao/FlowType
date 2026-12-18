# FlowType for Windows

**English** · [简体中文](README.zh-CN.md) · [FlowType 1.4 features](../README.md)

The x64 preview runs in the notification area on Windows 10 and 11. It uses the same local cleanup, rewrite validation, vocabulary, SQLite history and weekly learning code as the Mac app. Dictation runs locally. The installer automatically selects NVIDIA acceleration on compatible PCs and CPU recognition elsewhere. No API key or separate server is needed.

**New in 1.4** · Open Dictionary → Writing tools for replacements, snippets, app modes and voice edits with a preview. [Examples](../docs/WRITING.md) · [Release notes](../CHANGELOG.md) · [Mobile developer previews](../docs/MOBILE_PREVIEW.md)

## Install

1. Download the whole source tree or clone the branch, then extract it to a writable folder. Keep the Windows, Service and Scripts folders together.
2. Double-click **Windows\Install.cmd** as your regular user. The installer uses uv if available, otherwise downloads a pinned, SHA-256 checked copy. It creates a Python 3.12 environment, installs locked dependencies, verifies model files and creates a Start menu shortcut. The first install needs Internet access and several GB of disk space, including about 2.4 GB for the CPU speech model. [NVIDIA acceleration](#nvidia-acceleration) adds about 6.9 GB of downloads.
3. Wait for **Ready to dictate**. In Windows microphone privacy settings, allow desktop apps to access the microphone. Open a blank Notepad document and put the cursor in it. Tap **Right Ctrl**, wait for the waveform, say “明天下午和 Alex review 一下 API”, then tap **Right Ctrl** again. Check the actual insertion, lack of a Return and release of the microphone. Closing the window keeps the tray running.

For a Git checkout, the equivalent command from the repository root is

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Windows\install.ps1
~~~

This policy applies only to the installer process. If Windows blocks an unsigned Internet download, use a trusted Git checkout and follow your organization's PowerShell policy. Run the same command after quitting from the tray to update. Existing data and keys remain in place.

| Optional switch | Effect |
| --- | --- |
| -Login | Also create a Startup shortcut for background launch at sign-in |
| -Auto | Clear a saved CPU or CUDA preference and detect hardware again |
| -Cuda | Force CUDA installation with CPU fallback and remember this choice |
| -Cpu | Force CPU-only recognition and remember this choice. Keep downloaded GPU weights |
| -LocalText | Add the optional offline Qwen3 text worker and about 1.84 GB of weights |
| -NoStart | Install without launching |
| -NoShortcuts | Skip shortcut creation, including Startup |

### NVIDIA acceleration

By default, `Windows\Install.cmd` checks the default GPU visible to CUDA on every run, including updates. NVIDIA acceleration requires a supported GPU architecture, at least **4.5 GiB of total GPU memory** and a driver that supports CUDA 12.8 or later. If detection fails or no compatible GPU is available, including on PCs with only integrated or AMD graphics, setup installs CPU recognition only.

CUDA setup keeps the CPU model as a fallback and downloads the [Qwen3-ASR-1.7B weights](https://huggingface.co/Qwen/Qwen3-ASR-1.7B-hf) (4.1 GB) and PyTorch for CUDA 12.8 (2.8 GB). Allow extra space for unpacking. Setup leaves drivers unchanged. In automatic mode, if the GPU packages or model fail to install, setup continues with CPU recognition.

To override detection, run `.\Windows\Install.cmd -Cpu` or `.\Windows\Install.cmd -Cuda` from the repository root. Setup remembers your choice for updates. Run `.\Windows\Install.cmd -Auto` to restore automatic detection. If an older installation has only a `cuda.enabled` marker, the next update checks the hardware again.

At startup, FlowType checks for at least **4.5 GiB of free GPU memory** before loading the model and keeps it resident by default. Check the tray menu for **NVIDIA CUDA**. If loading or inference fails, the process restarts on CPU and retries the affected segment. Restart FlowType to try the GPU again. The optional local text model still runs on CPU.

Under **Settings → Speech & polish → Dictation → GPU sleep**, choose **Never** (default), **5 minutes**, **10 minutes**, **20 minutes**, **30 minutes** or **1 hour**, then save. This setting applies only to NVIDIA GPU recognition. After the selected idle period, FlowType moves the speech model to system memory, freeing most of the GPU memory it used. The model stays awake during recording and recognition.

The next recording starts immediately while the model wakes in the background. Switching back to **Never** and saving wakes the model immediately, even before you record.

With at least 1 GiB of GPU memory still free after warmup, FlowType tries to capture a second CUDA graph with a smaller decoder cache for short phrases. Both graphs share weights. Longer segments use the original path whenever the audio prompt, hotwords and full output budget do not fit the smaller cache.

## Use

**Double-click the waveform icon in the notification area** to open or restore FlowType directly. If the icon is hidden, click the arrow by the clock first. A single click shows the menu after the system double-click interval. Right-click for the same menu immediately. Launching FlowType again from Start also brings the window forward. Closing it leaves dictation running.

| Action | Shortcut |
| --- | --- |
| Start or finish | Tap Right Ctrl, or choose F8 under Settings → General |
| Translate into English | Left Shift + trigger, then tap the trigger again |
| Push to talk | Choose Tap or hold, hold for 320 ms and release to finish |
| Cancel or finish | Esc or × to cancel, ✓ to finish |
| Paste last result | Ctrl + Alt + V using left Alt |
| Home, History, Dictionary | Ctrl + 1, 2, 3 |
| Settings, search, add terms | Ctrl + comma, Ctrl + F, Ctrl + N |

In tap mode a press longer than 600 ms is ignored when starting. Key combinations, clicks and scrolling cancel a pending tap. Sleep and session lock cancel recording. Pick F8 if a keyboard layout intercepts Ctrl + Shift. The tray menu also starts and stops dictation, copies recent results, retries saved recordings and switches UI language. The waveform stays above the editor without taking focus.

- **Audio** selects the input, cue volume and optional speaker muting. A missing input falls back to the default. Restart the app if a newly connected device is missing. The first and last audio frames control the start and stop cues. Cancel skips the stop cue.
- **Recording** shows a timer, waveform, cancel and finish controls. Translation adds an EN indicator. As on macOS, the recorder can send a segment for background recognition once it reaches 5.5 seconds and includes 350 ms of continuous silence. No partial transcript is displayed or inserted. On stop, FlowType combines the segments in order and processes the complete text once.
- **Speech & polish** offers Verbatim, Natural and Concise, app style, fast short phrases, stop timing, provider and optional chat OCR. Natural is the default. Without a configured text model, local rules handle clear repetitions, hesitations and explicit corrections. More complex rewrites depend on the selected provider. The default stop tail is up to 300 ms with 50 ms of silence.
- **History** searches original, inserted and observed text. **Home** shows 25 weeks of activity and median latency for the last 100 confirmed insertions. **Dictionary** supports quoted UTF-8 CSV and pinning recent terms. The **Personalization** report runs locally at 03:15 while the tray is running and catches up on the next launch. You can run it on demand. It reviews the last seven days without deleting older history.
- **Translation** requires a configured text model. For local use, install with -LocalText, choose Local Qwen3 and save. Allow warm-up time and a longer CPU timeout. Local inference can be slow or produce awkward translations. Alternatively, configure DeepSeek, Gemini or an OpenAI-compatible provider. Unavailable or rejected rewrites fall back to local cleanup. Failed translations keep the original text.

## Delivery and privacy

FlowType rechecks the foreground window, executable, focused control, password metadata and available selection before delivery. Native edit controls support direct, undoable replacement. Other eligible targets receive Ctrl + V with clipboard restoration after about 180 ms unless you copied something else. FlowType never presses Return. Focus changes, protected fields and missing metadata normally leave the result on the clipboard. If the clipboard is busy or contains unsupported formats, copy the result from History.

Some chat apps hide fields. **Paste targets** can allow an unverified paste to a chosen executable in a matching window. Line breaks can execute commands in terminals. Unconfirmed actions never count as measured insertions. Only the latest verified field can supply corrections, sampled at 6 and 18 seconds and on Return for up to 120 seconds. Fast sends, slow UI Automation providers and inaccessible editors can prevent observation.

The CPU backend uses a resident [Qwen3-ASR-1.7B INT8 model](https://huggingface.co/thieunv-asilla/sherpa-onnx-qwen3-asr-1.7B-int8) and sherpa-onnx. Hints prioritize recent entries within 128 UTF-8 bytes. For uninterrupted speech, CUDA uses the shared service’s 60-second window. The smaller CPU model processes up to 12 seconds at a time. The optional [Qwen3-1.7B GGUF](https://huggingface.co/Qwen/Qwen3-1.7B-GGUF) runs via llama.cpp over a private pipe. Neither worker opens a listening port. Recognition, latency and punctuation may differ between backends.

Audio stays local. Enabling cloud processing may send transcripts, app and window names, nearby text, recent results, terms and learned preferences to the chosen provider. Charges may apply. Opt-in chat recognition uses local RapidOCR for WeChat, WeCom, Lark, Feishu and Slack with cloud polishing. Only matching terms can reach the provider. Images stay in memory. Zero OCR lines disables it.

Keep **%LOCALAPPDATA%\FlowType** private. It contains config.json, plaintext provider keys in keys.json protected by Windows account permissions, memory.json, history.sqlite3, status.json and model files. If recognition repeatedly fails, pending\ can contain WAVs and translation flags. A successful retry copies text and removes the saved recording. Cloud failures alone never save audio. Quit from the tray and remove the FlowType shortcuts in shell:startup and the Start menu to disable launch while retaining data.

## Verify from the repository root

~~~powershell
.\Windows\doctor.ps1
.\Windows\test.ps1
.\Windows\check-asr.ps1
~~~

For a direct GPU speech check, quit FlowType to release its GPU memory and run `.\Windows\check-asr.ps1 -Cuda`. This check fails if CUDA is unavailable. It reports transcription time after warm-up, excluding recording and insertion.

Doctor checks dependencies, model digests and running state. Exit 2 means the files passed but the app, model or shortcut is not ready. Tests use synthetic data, an offscreen UI and a private hidden edit control. The speech check generates temporary WAVs with installed US English and Mandarin SAPI voices. It prints transcripts for comparison and skips missing voices. Neither test opens the microphone. For a development environment, pass -Python with the Python 3.12 executable to either test script. Install dependencies with uv pip sync Windows/requirements.lock. Run Windows/main.py to launch from source. FLOWTYPE_HOME overrides the data root for isolated development.
