package com.usesyna.app;

import android.os.SystemClock;
import java.security.GeneralSecurityException;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import org.json.JSONObject;

/**
 * The tokens of this device on one server: the short one in memory, the long one in
 * {@link Vault}. One refresh at a time: a token used twice would sign the device out.
 */
final class DeviceSession {

    /** The device is signed out there: the person must let the app in again. */
    static final class SignedOut extends Exception {}

    /** The person signed in too long ago. Kept to be said again, until they do. */
    private static final String EXPIRED = "app.sign_in_expired";
    private static final String DISABLED = "app.disabled";

    private final String server;
    private final String account;
    private String access;
    private long until;
    /** The refresh under way: whoever asks meanwhile gets its answer, also when it fails. */
    private FutureTask<String> refreshing;

    DeviceSession(String server, String account) {
        this.server = server;
        this.account = account;
    }

    /** A token that is good for a while. {@code refused}: one the server did not accept any more. */
    String token(String refused) throws Exception {
        FutureTask<String> refresh;
        boolean mine = false;
        synchronized (this) {
            if (access != null && !access.equals(refused) && SystemClock.elapsedRealtime() < until) return access;
            if (refreshing == null) {
                refreshing = new FutureTask<>(this::refresh);
                mine = true;
            }
            refresh = refreshing;
        }
        if (mine) refresh.run();
        try {
            return refresh.get();
        } catch (ExecutionException failed) {
            throw (Exception) failed.getCause();
        }
    }

    private String refresh() throws Exception {
        try {
            String old = Vault.read(account);
            if (old == null) throw new SignedOut();
            JSONObject body = new JSONObject().put("refresh_token", old);
            Tokens tokens = new Tokens(Http.call(server + "/api/v1/auth/app/refresh", body, null));
            replace(tokens);
            Offline.reached(account);
            return tokens.access;
        } catch (Http.Refused answer) {
            if (answer.status == 401 || DISABLED.equals(answer.code)) ended();
            if (answer.status != 401 || EXPIRED.equals(answer.code)) throw answer;
            Vault.delete(account);
            synchronized (this) {
                access = null;
            }
            throw new SignedOut();
        } finally {
            synchronized (this) {
                refreshing = null;
            }
        }
    }

    synchronized void replace(Tokens tokens) throws Exception {
        // Saved first: once used, the one before is no longer good.
        Vault.write(tokens.refresh, account);
        Vault.delete(shut(account));
        access = tokens.access;
        until = SystemClock.elapsedRealtime() + (tokens.seconds - 30) * 1000;
    }

    void signOut() {
        String refresh;
        while (true) {
            FutureTask<String> pending;
            synchronized (this) {
                pending = refreshing;
                if (pending == null) {
                    refresh = Vault.read(account);
                    Vault.delete(account);
                    access = null;
                    break;
                }
            }
            // It would save a new token after this.
            try {
                pending.get();
            } catch (ExecutionException | InterruptedException over) {
                // Whatever it said, it is no longer under way.
            }
        }
        ended();
        if (refresh == null) return;
        try {
            Http.call(server + "/api/v1/auth/app/sign-out", new JSONObject().put("refresh_token", refresh), null);
        } catch (Exception unreachable) {
            // The device is out either way: on the server the session ends by itself.
        }
    }

    /**
     * The widgets no longer show what was read with it, and nothing of it is left to read. What was
     * not sent stays, and opens again when the same person is let in.
     */
    private void ended() {
        try {
            Vault.write("yes", shut(account));
        } catch (GeneralSecurityException noRoom) {
            // What follows matters more.
        }
        Offline.erase(account);
        Widgets.clear(account);
    }

    /** Whether the server closed this device out: signed out, too long ago, or no app allowed. */
    static boolean isShut(String server) {
        return Vault.read(shut(server)) != null;
    }

    static String shut(String server) {
        return "shut." + server;
    }
}
