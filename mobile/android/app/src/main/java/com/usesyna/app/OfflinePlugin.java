package com.usesyna.app;

import android.net.ConnectivityManager;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.nio.charset.StandardCharsets;

/** What a page may ask of what is kept to be read without a network, for its server alone. */
@CapacitorPlugin(name = "Offline")
public class OfflinePlugin extends Plugin {

    Server server;

    @Override
    public void load() {
        server = ((MainActivity) getActivity()).server;
    }

    private interface Work {
        JSObject run() throws Exception;
    }

    private void answer(PluginCall call, Work work) {
        if (server == null) {
            call.reject("No server", "nothing");
            return;
        }
        ServersPlugin.WORK.execute(() -> {
            try {
                call.resolve(work.run());
            } catch (Offline.Missing missing) {
                call.reject("Not kept", missing.getMessage());
            } catch (Exception failed) {
                call.reject(failed.getMessage(), "failed");
            }
        });
    }

    /** Off, everything that was kept is erased. */
    @PluginMethod
    public void allow(PluginCall call) {
        answer(call, () -> {
            Offline.allow(call.getBoolean("on", false), server.id);
            return new JSObject();
        });
    }

    @PluginMethod
    public void save(PluginCall call) {
        answer(call, () -> {
            byte[] body = call.getString("body", "").getBytes(StandardCharsets.UTF_8);
            Offline.save(body, "application/json", call.getString("address", ""), server.id);
            return new JSObject();
        });
    }

    @PluginMethod
    public void read(PluginCall call) {
        answer(call, () -> {
            Offline.Entry entry = Offline.read(call.getString("address", ""), server.id);
            return new JSObject().put("body", new String(entry.body, StandardCharsets.UTF_8)).put("at", entry.at);
        });
    }

    @PluginMethod
    public void forget(PluginCall call) {
        answer(call, () -> {
            Offline.forget(call.getString("address", ""), server.id);
            return new JSObject();
        });
    }

    @PluginMethod
    public void challenge(PluginCall call) {
        answer(call, () -> {
            Offline.challenge(server.id);
            return new JSObject();
        });
    }

    @PluginMethod
    public void left(PluginCall call) {
        answer(call, () -> {
            Offline.left(server.id);
            return new JSObject();
        });
    }

    /** Nothing on a connection that is paid for by what goes through it. */
    @PluginMethod
    public void unconfirmed(PluginCall call) {
        answer(call, () -> {
            if (getContext().getSystemService(ConnectivityManager.class).isActiveNetworkMetered()) return new JSObject();
            return new JSObject().put("address", Offline.unconfirmed(server.id));
        });
    }
}
