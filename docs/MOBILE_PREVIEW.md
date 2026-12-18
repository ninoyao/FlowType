# Mobile developer previews · 移动端开发预览

These are source builds. Both use the system on-device recognizer with one language per recording. Availability depends on device and installed language models. Desktop Qwen, model editing, account sync and history are absent. Import a trusted desktop export to replace local replacements and snippets. Other rules are ignored.

两个预览版使用系统本地语音识别，每次选择一种语言，需要设备和语音包支持。可从可信的桌面导出文件导入指定纠错和快捷短语，覆盖原有规则。暂不包含桌面 Qwen、模型编辑、账号同步和历史记录。

## iPhone and iPad

Open [FlowType.xcodeproj](../iOS/FlowType.xcodeproj) in Xcode. For a device, select a signing team, assign unique bundle IDs to both targets and configure the same registered App Group in Shared.entitlements and Handoff.swift. For a simulator build run this from the repository root.

~~~bash
xcodebuild -project iOS/FlowType.xcodeproj -scheme FlowType -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
~~~

Record in the foreground app, review the transcript, then copy or tap **Share with keyboard**. Install the keyboard in Settings → General → Keyboard → Keyboards. In an editable field, switch to FlowType and tap Preview, then Insert. App Group access is required for handoff. The extension requests no network access. Copy remains available if the keyboard cannot read the shared container. A single shared result expires after two minutes. Expired data can remain until the app resumes. Clear revokes it.

在主应用选择语言并录音，核对结果后复制，或点击「发送到键盘」。在系统「设置 → 通用 → 键盘」中添加 FlowType。在输入框切换键盘，点击预览后再插入。共享结果两分钟内有效。若设备无法访问共享容器，请使用复制。清除可撤回共享。

## Android

Android 12 or later. Set ANDROID_HOME to an SDK with platform 36 and build tools 36.0.0. With a JDK on PATH, run **bash Android/build.sh**. The output is Android/.build/FlowType-unsigned.apk. Sign a local test copy with your Android debug key before installing. Do not distribute debug keys or publish debug builds.

Open FlowType Preview. Grant microphone permission only if you intend to dictate. Enable the keyboard through system settings. In an editable text field, choose FlowType and tap 中文 or EN. Tap Stop, review the result and tap Insert. The globe opens the keyboard picker. The keyboard refuses passwords and clears its draft when the input ends.

Android 12 以上打开 FlowType Preview，按需授权麦克风，在系统设置中启用键盘。切换到 FlowType，选择中文或 EN，点 Stop 停止，核对结果后点「插入」。需要系统提供本机语音识别服务。

## Device acceptance

Use synthetic content in an empty note. Verify denied permissions, missing language models, microphone release, cancellation, app changes, password fields, expired handoffs, repeated taps and offline operation. Simulator launch alone does not establish recognition quality or real keyboard delivery.
