package local.flowtype.mobile;

import org.json.*;
import java.util.*;
import java.util.regex.*;

final class Rules {
    static String imported(String source) throws JSONException {
        JSONObject data = new JSONObject(source);
        JSONArray rows = data.getJSONArray("rules"), valid = new JSONArray();
        if (data.getInt("version") != 1 || rows.length() > 1000) throw new IllegalArgumentException();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.getJSONObject(i);
            String kind = row.getString("kind"), key = row.getString("key"), value = row.getString("value");
            if (key.trim().isEmpty() || value.trim().isEmpty() || key.length() > 120 || value.length() > 4000)
                throw new IllegalArgumentException();
            if (kind.equals("replace") || kind.equals("snippet"))
                valid.put(new JSONObject().put("kind",kind).put("key",key).put("value",value));
        }
        return valid.toString();
    }

    static String expand(String text, String rules) throws JSONException {
        JSONArray rows = new JSONArray(rules);
        Map<String,String> words = new HashMap<>();
        String trigger = text.trim().replaceAll("[。.!！?？,，]+$", "").trim();
        for (int i=0; i<rows.length(); i++) {
            JSONObject row = rows.getJSONObject(i);
            String key = row.getString("key"), value = row.getString("value");
            if ("snippet".equals(row.getString("kind"))) {
                if (key.equalsIgnoreCase(trigger)) return value;
            } else words.put(key.toLowerCase(Locale.ROOT), value);
        }
        if (words.isEmpty()) return text;
        List<String> keys = new ArrayList<>(words.keySet());
        keys.sort((a,b) -> b.length()-a.length());
        List<String> parts = new ArrayList<>();
        for (String key : keys) {
            parts.add((key.matches("[a-z0-9_].*") ? "(?<![a-z0-9_])" : "") + Pattern.quote(key) +
                      (key.matches(".*[a-z0-9_]") ? "(?![a-z0-9_])" : ""));
        }
        Matcher m = Pattern.compile(String.join("|", parts), Pattern.CASE_INSENSITIVE).matcher(text);
        StringBuffer result = new StringBuffer();
        while (m.find()) {
            m.appendReplacement(result, Matcher.quoteReplacement(words.get(m.group().toLowerCase(Locale.ROOT))));
            if (result.length() > 16000) return text;
        }
        return m.appendTail(result).toString();
    }
}
