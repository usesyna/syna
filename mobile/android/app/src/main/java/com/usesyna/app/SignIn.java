package com.usesyna.app;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.util.Base64;
import com.getcapacitor.PluginCall;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import org.json.JSONObject;

/** Lets the app in from the browser of the system, where the person signs in as always. */
final class SignIn {

    static final String SCHEME = "syna";
    /** The question under way: only its answer is taken. */
    private static SignIn asked;

    private final String server;
    private final String verifier = random();
    private final String state = random();
    private PluginCall call;

    private SignIn(String server, PluginCall call) {
        this.server = server;
        this.call = call;
    }

    static synchronized void start(Activity activity, String server, PluginCall call) throws Exception {
        asked = new SignIn(server, call);
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(asked.verifier.getBytes(StandardCharsets.UTF_8));
        String name = Settings.Global.getString(activity.getContentResolver(), Settings.Global.DEVICE_NAME);
        Uri ask = Uri.parse(server + "/app/authorize")
            .buildUpon()
            .appendQueryParameter("challenge", text(hash))
            .appendQueryParameter("state", asked.state)
            .appendQueryParameter("platform", "android")
            .appendQueryParameter("name", name == null || name.isEmpty() ? Build.MODEL : name)
            .build();
        // The mark of a custom tab: the browser of the person, over the app and gone after it.
        Bundle tab = new Bundle();
        tab.putBinder("android.support.customtabs.extra.SESSION", null);
        Intent browser = new Intent(Intent.ACTION_VIEW, ask).addCategory(Intent.CATEGORY_BROWSABLE);
        activity.startActivity(browser.putExtras(tab));
    }

    /** Back in the app without an answer: the page may ask again, and an answer still counts. */
    static synchronized void returned() {
        if (asked == null || asked.call == null) return;
        asked.call.reject("Cancelled", "cancelled");
        asked.call = null;
    }

    static void answer(Activity activity, Uri answer) {
        SignIn question;
        synchronized (SignIn.class) {
            question = asked;
            // Not the answer to this question: somebody else opened the address of the app.
            if (question == null || !question.state.equals(answer.getQueryParameter("state"))) return;
            asked = null;
        }
        String code = answer.getQueryParameter("code");
        if (code == null) {
            if (question.call != null) question.call.reject("Cancelled", "cancelled");
            return;
        }
        ServersPlugin.WORK.execute(() -> {
            try {
                String api = question.server + "/api/v1/auth";
                JSONObject body = new JSONObject().put("code", code).put("verifier", question.verifier);
                Tokens tokens = new Tokens(Http.call(api + "/app/token", body, null));
                JSONObject user = Http.call(api + "/me", null, tokens.access).getJSONObject("user");
                Servers.add(question.server, tokens, user.getString("id"), user.getString("email"));
                activity.runOnUiThread(activity::recreate);
            } catch (Exception failed) {
                if (question.call != null) ServersPlugin.refuse(question.call, failed);
            }
        });
    }

    private static String random() {
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        return text(bytes);
    }

    private static String text(byte[] bytes) {
        return Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }
}
