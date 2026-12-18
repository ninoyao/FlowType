package local.flowtype.mobile;

import android.inputmethodservice.InputMethodService;
import android.content.Intent;
import android.os.Bundle;
import android.speech.*;
import android.text.InputType;
import android.view.View;
import android.view.inputmethod.*;
import android.widget.*;
import java.util.ArrayList;

public class Keyboard extends InputMethodService {
    private SpeechRecognizer recognizer;
    private TextView preview;
    private String pending;
    private int generation;
    private boolean secure() {
        EditorInfo info = getCurrentInputEditorInfo();
        if (info == null) return true;
        int kind = info.inputType & InputType.TYPE_MASK_CLASS;
        int sub = info.inputType & InputType.TYPE_MASK_VARIATION;
        return kind != InputType.TYPE_CLASS_TEXT || sub == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
            sub == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD || sub == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD;
    }
    private void add(LinearLayout view, String name, Runnable fn) {
        Button b = new Button(this);
        b.setText(name);
        b.setOnClickListener(v -> fn.run());
        view.addView(b, new LinearLayout.LayoutParams(0,-2,1));
    }
    @Override public View onCreateInputView() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        preview = new TextView(this);
        preview.setTextSize(17);
        preview.setPadding(30,18,30,18);
        preview.setMinLines(2);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(preview);
        root.addView(scroll, -1, (int)(125 * getResources().getDisplayMetrics().density));
        LinearLayout row = new LinearLayout(this);
        add(row, "中文", () -> begin("zh-CN"));
        add(row, "EN", () -> begin("en-US"));
        add(row, "Stop", () -> { if (recognizer != null) recognizer.stopListening(); });
        add(row, "×", this::reset);
        root.addView(row);
        LinearLayout bar = new LinearLayout(this);
        add(bar, "🌐", () -> { reset(); ((InputMethodManager)getSystemService(INPUT_METHOD_SERVICE)).showInputMethodPicker(); });
        add(bar, "Insert / 插入", () -> {
            InputConnection input = getCurrentInputConnection();
            if (!secure() && pending != null && input != null && input.commitText(pending,1)) reset();
        });
        root.addView(bar);
        return root;
    }

    private void reset() {
        generation++;
        pending = null;
        if (recognizer != null) { recognizer.cancel(); recognizer.destroy(); recognizer = null; }
        if (preview != null) preview.setText("");
    }
    @Override public void onFinishInputView(boolean finishing) { reset(); super.onFinishInputView(finishing); }
    @Override public void onStartInput(EditorInfo info, boolean restarting) { reset(); super.onStartInput(info,restarting); }
    @Override public void onFinishInput() { reset(); super.onFinishInput(); }
    @Override public void onDestroy() { reset(); super.onDestroy(); }

    private void begin(String language) {
        reset();
        if (secure()) return;
        if (!SpeechRecognizer.isOnDeviceRecognitionAvailable(this) ||
                checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != 0) {
            preview.setText("Check local speech support and microphone permission / 请检查本地识别和麦克风权限");
            return;
        }
        final int token = generation;
        try {
            recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(this);
            recognizer.setRecognitionListener(new RecognitionListener() {
                public void onResults(Bundle bundle) {
                    if (generation != token || secure()) return;
                    ArrayList<String> values = bundle.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    reset();
                    if (values == null || values.isEmpty()) return;
                    pending = values.get(0);
                    try {
                        pending = Rules.expand(pending, getSharedPreferences("local",0).getString("rules","[]"));
                    } catch (Exception ignored) { /* Keep original for review. */ }
                    preview.setText(pending);
                }
                public void onError(int code) {
                    if (generation != token) return;
                    reset();
                    preview.setText("Local recognition unavailable / 本地识别失败 · " + code);
                }
                public void onReadyForSpeech(Bundle b) { if (generation == token) preview.setText("Listening / 录音中…"); }
                public void onBeginningOfSpeech() {}
                public void onRmsChanged(float v) {}
                public void onBufferReceived(byte[] b) {}
                public void onEndOfSpeech() {}
                public void onPartialResults(Bundle b) {}
                public void onEvent(int e, Bundle b) {}
            });
            recognizer.startListening(new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE,true));
        } catch (RuntimeException error) { reset(); preview.setText("Recognition unavailable / 无法识别"); }
    }
}
