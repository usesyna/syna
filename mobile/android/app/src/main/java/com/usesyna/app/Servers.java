package com.usesyna.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.webkit.CookieManager;
import android.webkit.WebStorage;
import android.webkit.WebView;
import androidx.webkit.Profile;
import androidx.webkit.ProfileStore;
import androidx.webkit.WebViewFeature;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONException;

/** The servers of this device and the one in use. What signs in to them is in {@link Vault}. */
final class Servers {

    private static SharedPreferences saved;
    private static Context context;
    private static final List<Server> all = new ArrayList<>();
    private static final Map<String, DeviceSession> sessions = new HashMap<>();
    /** None: the web side shows the list, where a server is chosen or added. */
    private static Server active;
    /** An older WebView has one storage for all: no server may find what another left. */
    static boolean oneStorage;

    private Servers() {}

    static synchronized void start(Context context) {
        if (saved != null) return;
        Servers.context = context;
        saved = context.getSharedPreferences("servers", Context.MODE_PRIVATE);
        oneStorage = !WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE);
        Vault.start(context);
        Waiting.start(context);
        Offline.start(context);
        try {
            JSONArray list = new JSONArray(saved.getString("all", "[]"));
            for (int i = 0; i < list.length(); i++) all.add(Server.from(list.getJSONObject(i)));
        } catch (JSONException unreadable) {
            all.clear();
        }
        active = find(saved.getString("active", null));
        // What a removal that was stopped left behind.
        Waiting.keepOnly(all);
        for (Server server : all) if (DeviceSession.isShut(server.id)) Waiting.dropOld(server.id);
        Offline.clean(all);
        Widgets.start(context);
    }

    static synchronized List<Server> all() {
        return new ArrayList<>(all);
    }

    static synchronized Server active() {
        return active;
    }

    static synchronized Server find(String id) {
        for (Server server : all) if (server.id.equals(id)) return server;
        return null;
    }

    static synchronized DeviceSession session(Server server) {
        return sessions.computeIfAbsent(server.id, (id) -> new DeviceSession(server.url, id));
    }

    static void activate(String id) {
        synchronized (Servers.class) {
            active = find(id);
            save();
        }
        Widgets.show();
        // A widget may be of the one in use.
        Widgets.refresh();
    }

    /** The server just signed in to, in the place it had if the person was already there. */
    static void add(String url, Tokens tokens, String personId, String person) throws Exception {
        Server known = null;
        for (Server server : all()) {
            if (server.url.equals(url) && server.personId.equals(personId)) known = server;
        }
        // The device is there once: what it had before ends.
        if (known != null) session(known).signOut();
        // The server has to be told of it again for its notifications.
        if (known != null) Push.signedInAgain(known.id);
        Server server = new Server(known == null ? UUID.randomUUID().toString() : known.id, url, personId, person);
        session(server).replace(tokens);
        synchronized (Servers.class) {
            if (known == null) all.add(server);
            else all.set(all.indexOf(known), server);
        }
        activate(server.id);
        if (known != null) Push.renew(context, true);
    }

    /** Signs out and forgets everything this device kept of the server. */
    static void remove(String id) {
        Server server = find(id);
        if (server == null) return;
        session(server).signOut();
        Push.forget(context, id);
        synchronized (Servers.class) {
            sessions.remove(id);
            Waiting.removeServer(id);
            all.remove(server);
            if (server == active) active = null;
            save();
        }
        // Again, now that nothing can be kept for it any more.
        Offline.erase(id);
        Vault.delete(DeviceSession.shut(id));
        Widgets.clear(id);
    }

    /**
     * The storage of servers that were removed, before a view opens and after one is removed. One
     * still in memory goes the next time.
     */
    static synchronized void clearOldStorage(WebView view) {
        if (oneStorage) {
            String owner = saved.getString("owner", null);
            boolean another = active != null && !active.id.equals(owner);
            if (another || (owner != null && find(owner) == null)) {
                WebStorage.getInstance().deleteAllData();
                CookieManager.getInstance().removeAllCookies(null);
                view.clearCache(true);
                owner = active == null ? null : active.id;
                saved.edit().putString("owner", owner).commit();
            }
            return;
        }
        ProfileStore store = ProfileStore.getInstance();
        for (String name : store.getAllProfileNames()) {
            if (name.equals(Profile.DEFAULT_PROFILE_NAME) || find(name) != null) continue;
            try {
                store.deleteProfile(name);
            } catch (IllegalStateException inUse) {
                // Tried again when the app starts.
            }
        }
    }

    private static void save() {
        JSONArray list = new JSONArray();
        try {
            for (Server server : all) list.put(server.toJson());
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
        SharedPreferences.Editor edit = saved.edit().putString("all", list.toString());
        edit.putString("active", active == null ? null : active.id);
        edit.commit();
    }
}
