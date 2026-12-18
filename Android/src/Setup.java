package local.flowtype.mobile;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.*;
import java.io.InputStream;

public class Setup extends Activity {
    private void add(LinearLayout view, String title, Runnable action) {
        Button b = new Button(this);
        b.setText(title);
        b.setOnClickListener(v -> action.run());
        view.addView(b);
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.VERTICAL);
        view.setPadding(45, 170, 45, 65);
        TextView heading = new TextView(this);
        heading.setTextSize(20);
        heading.setText("FlowType · Preview\n\nRequires on-device speech recognition and an installed language. Switch keyboards in a text field. Review before inserting.\n\n需要设备支持本地识别并安装语音包。在输入框切换到 FlowType，预览后插入。\n");
        view.addView(heading);
        add(view, "1 · Microphone / 麦克风", () -> requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, 1));
        add(view, "2 · Enable keyboard / 启用键盘", () -> startActivity(new Intent(android.provider.Settings.ACTION_INPUT_METHOD_SETTINGS)));
        add(view, "Import trusted rules / 导入可信规则", () ->
            startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("application/json").addCategory(Intent.CATEGORY_OPENABLE), 2));
        add(view, "Clear rules / 清除规则", () -> getSharedPreferences("local", 0).edit().clear().apply());
        ScrollView scroll = new ScrollView(this);
        scroll.addView(view);
        setContentView(scroll);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != 2 || result != RESULT_OK || data == null || data.getData() == null) return;
        try (InputStream input = getContentResolver().openInputStream(data.getData())) {
            java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = input.read(buf)) != -1) {
                if (out.size() + n > 8000000) throw new IllegalArgumentException();
                out.write(buf, 0, n);
            }
            String rules = Rules.imported(out.toString("UTF-8"));
            getSharedPreferences("local", 0).edit().putString("rules", rules).apply();
            Toast.makeText(this, "Replacements and snippets imported · 已导入纠错和短语", Toast.LENGTH_LONG).show();
        } catch (Exception e) {
            Toast.makeText(this, "Import failed · 导入失败", Toast.LENGTH_LONG).show();
        }
    }
}
