# Writing tools · 写作工具

Open **Dictionary → Writing tools** or use the waveform menu. In Natural or Concise, changes apply to the next dictation. Verbatim skips rules during normal dictation. Use **Add or update** to save a rule, then **Save options** for switches and shortcuts. To rename a trigger, add the new one and remove the old one.

打开 **词典 → 写作工具**，也可从波形菜单直达。「自然」和「精简」下次听写就能使用新规则。「原样」普通听写跳过规则。用「添加或更新」保存规则，开关和快捷键用「保存选项」。修改触发词时先添加新词，再移除旧词。

| Tool · 工具 | First field · 第一栏 | Second field · 第二栏 |
| --- | --- | --- |
| Replacement · 指定纠错 | Data Bricks | Databricks |
| Snippet · 快捷短语 | 实验模板 | Hypothesis, Results and Next steps on separate lines · 可以多行 |
| Translation · 翻译术语 | 皇室战争 | Clash Royale |
| Mode · 写作模式 | Brief | Keep the message conversational and concise. Preserve all names and numbers. |
| App · 应用规则 | Slack | Brief |
| Project · 项目词汇 | player ID | player_id |

## Dictation

- Speak a snippet trigger **by itself**. Ending punctuation is ignored. The template skips model processing and is saved in local history. Avoid secrets. Multiline text can execute commands in terminals.
- Replacements run once before cleanup. Longer matches win. English identifiers have word boundaries. Chinese phrases can match within sentences. After a verified insertion, a single eligible spelling change can appear under **Remember** in the waveform menu. Click to save it. For other cases, expand History → Add correction and trim both fields to the words you want to change.
- Lists recognize sequences such as “First, review the data. Second, run the test.” Paragraphs split on explicit transitions such as “Meanwhile” after sentence punctuation. Both are optional. Check the result before sending.
- With coding enabled and app matching on, recognized developer apps support “snake case player ID”, “camel case player ID”, “select star from”, “group by” and “index dot ts”. Separate names from surrounding English with punctuation. Add filenames reads names only. Project rules are available in all recognized developer apps. No workspace or IDE indexing occurs.
- Use the exact macOS application name or Windows executable name without .exe. App mappings override the default mode. Style prompts require a text model and remain subject to meaning and safety checks. Translation terms replace source phrases before translation. Check the model output. Failed translation returns the original transcript.

## Voice edit

Enable **Voice edit** and choose E, J or K. Hold Control + Command on Mac or Left Ctrl + Left Alt on Windows with the chosen key. Release the chord, speak and press again. Use an editable field with a readable selection of up to 4,000 characters. Review the preview before choosing Replace. Use the editor’s Undo to revert. Unreadable selections and failed edits leave the field alone.

“Uppercase”, “lowercase” and “bullet points” work offline. Free-form requests like “Shorten this paragraph” use the configured text model. A cloud provider receives the selection and spoken instruction before preview and may charge for the request. The command route omits history, window context and OCR. Voice edit is off by default.

## Moving rules

Export creates a plain JSON file with dictionary terms, rules, templates, prompts and writing options. Keep it private. Import merges terms and rules. **Sync file** merges with an existing export and writes the combined data back. The file wins conflicts and sets writing options. Choose a trusted shared folder, finish syncing on one device, then open the file on the other. Deletions do not propagate. Export a fresh copy from the authoritative device to replace stale shared settings. Device shortcuts, provider keys, recordings, history and learned memory are excluded. There is no automatic upload. The local rules file is writing.json in the existing settings directory.

## 中文使用说明

- **快捷短语**单独说出才展开，忽略句末标点。展开内容不经模型，保存在本机历史中。不要保存密钥，避免在终端插入多行模板。
- **指定纠错**在清理之前执行一次，长词优先，英文按单词边界匹配，中文可在句内匹配。确认插入后若捕捉到一处符合条件的拼写修改，可在波形菜单点击「记住纠错」。也可从「历史记录 → 展开 → 添加纠错」进入，删掉前后无关文字再保存。
- **编号列表**可识别「首先看数据，然后跑测试，最后发布」等明确列举。**分段**会在句号后的「另外」「接下来」等转折处换段。
- 同时开启应用风格和**编程规则**后，在支持的开发工具中说「snake case player ID」「camel case player ID」「select star from」「index dot ts」。用标点隔开变量名和后面的英文。导入项目文件时仅读取文件名，规则适用于所有已识别的开发工具。
- 应用名填 Mac 应用名称或 Windows 可执行文件名（去掉 .exe）。应用指定模式优先于默认模式。风格提示词需要文字模型，仍有原意校验。翻译术语会在翻译前替换，译文仍需核对。翻译失败返回原稿。
- **语音编辑**默认关闭，可选 E、J、K。选中可编辑文本（最多 4,000 字符），Mac 按 Control + Command + 所选键，Windows 按左 Ctrl + 左 Alt + 所选键。松开后说出指令，再按一次。预览后点击「替换」，可用编辑器的撤销功能恢复。无法读取选区时不会执行。
- 「大写」「小写」「转成列表」可离线执行。自由指令需要文字模型。云端编辑在预览前就会把选中文字和指令发送给服务商，可能产生费用。编辑请求不携带历史、窗口信息和 OCR 内容。
- **导出**包含词典、规则、模板、提示词和写作选项，文件为明文。「导入」合并词条和规则。「同步文件」读取已有导出文件，采用文件内的选项和同名规则，再将合并结果写回。仅选择受信任的文件。两台电脑可通过自选同步目录依次操作。删除不会跨设备传播，不会后台上传。快捷键、密钥、录音、历史和学习记录不会导出。
