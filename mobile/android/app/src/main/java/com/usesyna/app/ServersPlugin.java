package com.usesyna.app;

import android.content.Context;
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
import java.io.IOException;
import java.io.OutputStream;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * What the web side of one server, or of none, may ask of the native one. The refresh token is not
 * among it, nor anything of the other servers: only the list, which is of none, sees them.
 */
@CapacitorPlugin(name = "Servers")
public class ServersPlugin extends Plugin {

    static final ExecutorService WORK = Executors.newCachedThreadPool();

    private static final class NotSyna extends Exception {}

    /** What a page asks while its view is going away, or of a server that is not its own. */
    private static final class NotItsOwn extends Exception {}

    /** A file the page is handing over, until it has its name. */
    private static final String PART = "part";

    Server server;

    @Override
    public void load() {
        server = ((MainActivity) getActivity()).server;
    }

    private void own(boolean allowed) throws NotItsOwn {
        if (server != null && !allowed) throw new NotItsOwn();
    }

    /** Whether this page may choose what is on screen: only the one that is there. */
    private void inUse() throws NotItsOwn {
        Server active = Servers.active();
        if (!Objects.equals(active == null ? null : active.id, server == null ? null : server.id)) {
            throw new NotItsOwn();
        }
    }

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
        else if (failed instanceof NotItsOwn) call.reject("Not of this page", "not_its_own");
        else if (failed instanceof NotSyna || failed instanceof JSONException) call.reject("Not a Syna server", "not_syna");
        else if (failed instanceof Http.Refused) {
            String code = ((Http.Refused) failed).code;
            String other = ServerFiles.isAway(((Http.Refused) failed).status) ? "restarting" : "refused";
            call.reject(failed.getMessage(), code == null ? other : code);
        } else call.reject(failed.getMessage(), "unreachable");
    }

    @PluginMethod
    public void list(PluginCall call) {
        answer(call, () -> {
            JSArray list = new JSArray();
            for (Server one : Servers.all()) {
                if (server == null || server.id.equals(one.id)) list.put(one.toJson());
            }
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
            String address = server(call);
            inUse();
            own(server != null && server.url.equals(address));
            SignIn.start(getActivity(), address, call);
        } catch (Exception failed) {
            refuse(call, failed);
        }
    }

    @Override
    protected void handleOnResume() {
        super.handleOnResume();
        SignIn.returned();
    }

    /** Without an id, back to the list of servers: another one is chosen there. */
    @PluginMethod
    public void activate(PluginCall call) {
        try {
            inUse();
            own(call.getString("id") == null);
        } catch (NotItsOwn refused) {
            refuse(call, refused);
            return;
        }
        Servers.activate(call.getString("id"));
        call.resolve();
        getActivity().runOnUiThread(getActivity()::recreate);
    }

    @PluginMethod
    public void remove(PluginCall call) {
        answer(call, () -> {
            Server gone = Servers.find(call.getString("id"));
            own(server != null && gone != null && gone.id.equals(server.id));
            if (gone == null) return new JSObject();
            Server active = Servers.active();
            Servers.remove(gone.id);
            ServerFiles.clean(ServerFiles.folder(getContext(), gone), Long.MAX_VALUE);
            boolean here = active != null && Servers.active() == null;
            getActivity().runOnUiThread(() -> {
                if (here) getActivity().recreate();
                else Servers.clearOldStorage(getBridge().getWebView());
            });
            return new JSObject();
        });
    }

    /** The short token of its server, for the requests of the web side. */
    @PluginMethod
    public void token(PluginCall call) {
        answer(call, () -> {
            if (server == null) throw new DeviceSession.SignedOut();
            return new JSObject().put("token", Servers.session(server).token(call.getString("refused")));
        });
    }

    /** A file the page made arrives in pieces: one large message could end its process. */
    @PluginMethod
    public void write(PluginCall call) {
        answer(call, () -> {
            String id = call.getString("file");
            File file = id == null ? ServerFiles.place(getContext(), server, PART) : written(id);
            append(call.getString("data", ""), file);
            return new JSObject().put("file", file.getParentFile().getName());
        });
    }

    /** Half a file is of no use: it does not stay when the rest cannot be written. */
    static void append(String data, File file) throws IOException {
        try (OutputStream out = new FileOutputStream(file, true)) {
            out.write(Base64.decode(data, Base64.DEFAULT));
        } catch (IOException | IllegalArgumentException failed) {
            discard(file);
            throw failed;
        }
    }

    /** Deletes a file the page wrote that nobody took: it is not encrypted. */
    @PluginMethod
    public void discard(PluginCall call) {
        answer(call, () -> {
            try {
                discard(written(call.getString("file", "")));
            } catch (IOException gone) {
                // Whoever took it moved it.
            }
            return new JSObject();
        });
    }

    static void discard(File file) {
        file.delete();
        file.getParentFile().delete();
    }

    /** Shows a file the page wrote, from where the person can save it or send it on. */
    @PluginMethod
    public void open(PluginCall call) {
        answer(call, () -> {
            File part = written(call.getString("file", ""));
            File file = new File(part.getParentFile(), call.getString("name", "file").replace('/', '-'));
            if (!part.renameTo(file)) throw new IOException("Not renamed");
            ServerFiles.show(getContext(), file);
            return new JSObject();
        });
    }

    private File written(String id) throws IOException {
        return written(getContext(), server, id);
    }

    static File written(Context context, Server server, String id) throws IOException {
        // Only the name of a folder made here, never a way out of it.
        String folder = UUID.fromString(id).toString();
        File file = new File(new File(ServerFiles.folder(context, server), folder), PART);
        if (!file.exists()) throw new IOException("No file");
        return file;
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
