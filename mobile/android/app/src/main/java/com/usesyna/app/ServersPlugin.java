package com.usesyna.app;

import android.net.Uri;
import android.util.Base64;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONException;
import org.json.JSONObject;

/** What the web side may ask of the native one. The refresh token is not among it. */
@CapacitorPlugin(name = "Servers")
public class ServersPlugin extends Plugin {

    static final ExecutorService WORK = Executors.newCachedThreadPool();

    private static final class NotSyna extends Exception {}

    private interface Work {
        JSObject run() throws Exception;
    }

    private static void answer(PluginCall call, Work work) {
        WORK.execute(() -> {
            try {
                call.resolve(work.run());
            } catch (Exception failed) {
                refuse(call, failed);
            }
        });
    }

    static void refuse(PluginCall call, Exception failed) {
        if (failed instanceof DeviceSession.SignedOut) call.reject("Signed out", "signed_out");
        else if (failed instanceof NotSyna || failed instanceof JSONException) call.reject("Not a Syna server", "not_syna");
        else if (failed instanceof Http.Refused) {
            String code = ((Http.Refused) failed).code;
            call.reject(failed.getMessage(), code == null ? "refused" : code);
        } else call.reject(failed.getMessage(), "unreachable");
    }

    @PluginMethod
    public void list(PluginCall call) {
        answer(call, () -> {
            JSArray list = new JSArray();
            for (Server server : Servers.all()) list.put(server.toJson());
            Server active = Servers.active();
            return new JSObject().put("servers", list).put("active", active == null ? JSObject.NULL : active.id);
        });
    }

    /**
     * What {@code /instance} of an address says. Asked from here: a server older than the app
     * does not answer its pages, which could not tell it from one that is not there.
     */
    @PluginMethod
    public void look(PluginCall call) {
        answer(call, () -> {
            String server = server(call);
            JSONObject instance = Http.call(server + "/api/v1/instance", null, null);
            if (!instance.has("edition")) throw new NotSyna();
            Object contract = instance.has("app_contract") ? instance.get("app_contract") : "missing";
            return new JSObject().put("url", server).put("contract", contract);
        });
    }

    @PluginMethod
    public void signIn(PluginCall call) {
        try {
            SignIn.start(getActivity(), server(call), call);
        } catch (Exception failed) {
            refuse(call, failed);
        }
    }

    @Override
    protected void handleOnResume() {
        super.handleOnResume();
        SignIn.returned();
    }

    /** Without an id, back to the list of servers. */
    @PluginMethod
    public void activate(PluginCall call) {
        Servers.activate(call.getString("id"));
        call.resolve();
        getActivity().runOnUiThread(getActivity()::recreate);
    }

    @PluginMethod
    public void remove(PluginCall call) {
        answer(call, () -> {
            Server active = Servers.active();
            Servers.remove(call.getString("id"));
            if (active != null && Servers.active() == null) getActivity().runOnUiThread(getActivity()::recreate);
            return new JSObject();
        });
    }

    /** The short token of the server in use, for the requests of the web side. */
    @PluginMethod
    public void token(PluginCall call) {
        answer(call, () -> {
            Server server = Servers.active();
            if (server == null) throw new DeviceSession.SignedOut();
            return new JSObject().put("token", Servers.session(server).token(call.getString("refused")));
        });
    }

    /** Shows a file the page made, from where the person can save it or send it on. */
    @PluginMethod
    public void open(PluginCall call) {
        answer(call, () -> {
            File file = ServerFiles.place(getContext(), call.getString("name", "file"));
            try (OutputStream out = new FileOutputStream(file)) {
                out.write(Base64.decode(call.getString("data", ""), Base64.DEFAULT));
            }
            ServerFiles.show(getContext(), file);
            return new JSObject();
        });
    }

    void fileFailed() {
        notifyListeners("fileFailed", new JSObject());
    }

    /** https only, but for a server on the computer where the app is being written. */
    private static String server(PluginCall call) throws NotSyna {
        Uri url = Uri.parse(call.getString("url", ""));
        String host = url.getHost();
        if (host == null || host.isEmpty() || url.getUserInfo() != null) throw new NotSyna();
        boolean local = BuildConfig.DEBUG && "http".equals(url.getScheme()) && host.equals("localhost");
        if (!"https".equals(url.getScheme()) && !local) throw new NotSyna();
        return url.getScheme() + "://" + url.getEncodedAuthority();
    }
}
