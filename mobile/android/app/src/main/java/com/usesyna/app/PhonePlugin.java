package com.usesyna.app;

import android.util.Base64;
import android.view.KeyEvent;
import android.webkit.WebView;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * What a page may ask of the phone: what was shared to its server, the lock of the app and the
 * link that opened it. Nothing of the other servers.
 */
@CapacitorPlugin(name = "Phone")
public class PhonePlugin extends Plugin {

    Server server;
    /** The person asked for the camera from a widget, and the page has not opened it yet. */
    private volatile boolean mayPress;

    @Override
    public void load() {
        server = ((MainActivity) getActivity()).server;
    }

    private interface Work {
        JSObject run() throws Exception;
    }

    private static void answer(PluginCall call, Work work) {
        ServersPlugin.WORK.execute(() -> {
            try {
                call.resolve(work.run());
            } catch (Exception failed) {
                call.reject(failed.getMessage(), "failed");
            }
        });
    }

    // --- Shared to Syna

    /** {@code maxBytes}: the largest file the server takes, for the next things shared to it. */
    @PluginMethod
    public void waiting(PluginCall call) {
        answer(call, () -> {
            JSArray items = new JSArray();
            if (server != null) {
                Integer max = call.getInt("maxBytes");
                if (max != null) Waiting.setMaxBytes(server.id, max);
                for (JSONObject item : Waiting.items(server.id)) items.put(item);
            }
            return new JSObject().put("items", items);
        });
    }

    /** A file crosses in pieces: one large message could end the process of the page. */
    @PluginMethod
    public void read(PluginCall call) {
        answer(call, () -> {
            byte[] data = Waiting.read(server.id, call.getString("id"), call.getInt("file", 0), call.getInt("piece", 0));
            return new JSObject().put("data", Base64.encodeToString(data, Base64.NO_WRAP));
        });
    }

    @PluginMethod
    public void forget(PluginCall call) {
        answer(call, () -> {
            Waiting.forget(server.id, call.getString("id"));
            return new JSObject();
        });
    }

    // --- The lock

    @PluginMethod
    public void lock(PluginCall call) {
        answer(call, this::lockNow);
    }

    private JSObject lockNow() throws JSONException {
        int after = Lock.after();
        return new JSObject()
            .put("after", after == Lock.NEVER ? JSObject.NULL : after)
            .put("kind", Lock.kind(getContext()))
            .put("choices", new JSONArray(Lock.CHOICES));
    }

    /** {@code after}: seconds, or nothing to turn it off. */
    @PluginMethod
    public void setLock(PluginCall call) {
        int after = call.getInt("after", Lock.NEVER);
        boolean known = after == Lock.NEVER;
        for (int choice : Lock.CHOICES) known |= choice == after;
        if (!known) {
            call.reject("Not a choice", "failed");
        } else if (after != Lock.NEVER && Lock.kind(getContext()).equals("none")) {
            call.reject("No code on this phone", "no_code");
        } else {
            MainActivity activity = (MainActivity) getActivity();
            activity.runOnUiThread(() ->
                Lock.set(activity, after, (own) -> {
                    activity.hideFromList();
                    activity.cover();
                    if (own) answer(call, this::lockNow);
                    else call.reject("Cancelled", "cancelled");
                })
            );
        }
    }

    // --- Links

    @PluginMethod
    public void link(PluginCall call) {
        answer(call, () -> {
            Links.Taken taken = Links.take(server);
            if (taken != null) {
                mayPress = "photo".equals(taken.start);
                // With no start, it is left out.
                return new JSObject().put("path", taken.path).put("start", taken.start);
            }
            String unknown = Links.unknown();
            return unknown == null ? new JSObject() : new JSObject().put("unknown", unknown);
        });
    }

    @PluginMethod
    public void forgetLink(PluginCall call) {
        Links.forget();
        call.resolve();
    }

    /**
     * Opens the camera of the capture on the page, whose input is {@code id}: a page may only for a
     * finger, and here the finger was on the widget. Once for each time, and nothing else.
     */
    @PluginMethod
    public void press(PluginCall call) {
        String id = call.getString("id");
        boolean may = mayPress && id != null;
        mayPress = false;
        getActivity().runOnUiThread(() -> {
            if (may && !Lock.locked()) press(getBridge().getWebView(), id);
            call.resolve();
        });
    }

    /** A key counts as a finger. The input takes it before whatever has the focus, or nobody does. */
    static void press(WebView page, String id) {
        String take =
            "(() => { const input = document.getElementById(" + JSONObject.quote(id) + ");" +
            "if (!input?.matches('input[type=file][capture]:enabled')) return false;" +
            "const take = (event) => { stop(); event.preventDefault(); event.stopImmediatePropagation();" +
            "if (input.isConnected && !input.disabled) input.click() };" +
            "const stop = () => removeEventListener('keydown', take, true);" +
            "addEventListener('keydown', take, true); setTimeout(stop, 1000); return true })()";
        page.evaluateJavascript(take, (ready) -> {
            if (!"true".equals(ready) || Lock.locked()) return;
            page.requestFocus();
            page.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ENTER));
            page.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ENTER));
        });
    }

    void linkArrived() {
        notifyListeners("link", new JSObject());
    }
}
