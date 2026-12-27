package com.usesyna.app;

import android.Manifest;
import android.content.Intent;
import android.os.Build;
import android.provider.Settings;
import androidx.core.app.NotificationManagerCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import org.json.JSONObject;

/** The notifications of this device, for the page of one server: on, off, and what it left unread. */
@CapacitorPlugin(
    name = "Push",
    permissions = @Permission(alias = PushPlugin.NOTIFICATIONS, strings = { Manifest.permission.POST_NOTIFICATIONS })
)
public class PushPlugin extends Plugin {

    static final String NOTIFICATIONS = "notifications";

    private Server server;

    @Override
    public void load() {
        server = ((MainActivity) getActivity()).server;
        tell();
    }

    /** Kept by the page until it is ready to go there. */
    void tell() {
        String path = Push.take(server);
        if (path != null) notifyListeners("open", new JSObject().put("path", path), true);
    }

    private interface Work {
        JSObject run(Server server) throws Exception;
    }

    private void answer(PluginCall call, Work work) {
        ServersPlugin.WORK.execute(() -> {
            try {
                if (server == null) throw new IllegalStateException("No server");
                call.resolve(work.run(server));
            } catch (Push.Unsupported other) {
                call.reject("Not a relay of this app", "unsupported");
            } catch (Exception failed) {
                call.reject(failed.getMessage(), "failed");
            }
        });
    }

    private boolean allowed() {
        return NotificationManagerCompat.from(getContext()).areNotificationsEnabled();
    }

    private String permission() {
        if (allowed()) return "granted";
        // Before Android 13 they are on until the person turns them off.
        boolean asks = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU;
        PermissionState state = getPermissionState(NOTIFICATIONS);
        return asks && state != PermissionState.DENIED && state != PermissionState.GRANTED ? "prompt" : "denied";
    }

    /**
     * {@code on}: this device has an address for the server. {@code id}: what the server calls
     * it, if it has it already. {@code relay}: the only one it can use.
     */
    @PluginMethod
    public void state(PluginCall call) {
        answer(call, (server) -> {
            PushDevice device = PushDevice.of(server.id);
            String id = device == null ? null : device.id();
            return new JSObject()
                .put("supported", Push.supported(getContext()))
                .put("permission", permission())
                .put("on", device != null)
                .put("id", id == null ? JSONObject.NULL : id)
                .put("relay", Push.relay);
        });
    }

    /** Asks the person, the first time, and registers this device with the server. */
    @PluginMethod
    public void turnOn(PluginCall call) {
        if ("prompt".equals(permission())) requestPermissionForAlias(NOTIFICATIONS, call, "asked");
        else asked(call);
    }

    @PermissionCallback
    private void asked(PluginCall call) {
        if (!allowed()) {
            call.reject("Not allowed", "blocked");
            return;
        }
        answer(call, (server) -> {
            Push.turnOn(getContext(), server, call.getString("relay", ""), call.getString("key", ""));
            return new JSObject();
        });
    }

    @PluginMethod
    public void turnOff(PluginCall call) {
        answer(call, (server) -> {
            Push.forget(getContext(), server.id);
            return new JSObject();
        });
    }

    /** What the person has not read. The icon counts what is shown: here old ones go. */
    @PluginMethod
    public void unread(PluginCall call) {
        answer(call, (server) -> {
            if (call.getInt("count", 0) == 0) Push.clear(getContext(), server.id);
            return new JSObject();
        });
    }

    @PluginMethod
    public void openSettings(PluginCall call) {
        Intent settings = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
        getActivity().startActivity(settings.putExtra(Settings.EXTRA_APP_PACKAGE, getContext().getPackageName()));
        call.resolve();
    }
}
