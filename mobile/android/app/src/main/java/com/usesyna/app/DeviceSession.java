package com.usesyna.app;

import android.os.SystemClock;
import org.json.JSONObject;

/**
 * The tokens of this device on one server: the short one in memory, the long one in
 * {@link Vault}. One refresh at a time: a token used twice would sign the device out.
 */
final class DeviceSession {

    /** The device is signed out there: the person must let the app in again. */
    static final class SignedOut extends Exception {}

    private final String server;
    private final String account;
    private String access;
    private long until;

    DeviceSession(String server, String account) {
        this.server = server;
        this.account = account;
    }

    /** A token that is good for a while. {@code refused}: one the server did not accept any more. */
    synchronized String token(String refused) throws Exception {
        if (access != null && !access.equals(refused) && SystemClock.elapsedRealtime() < until) return access;
        String old = Vault.read(account);
        if (old == null) throw new SignedOut();
        try {
            JSONObject body = new JSONObject().put("refresh_token", old);
            replace(new Tokens(Http.call(server + "/api/v1/auth/app/refresh", body, null)));
            return access;
        } catch (Http.Refused answer) {
            if (answer.status != 401) throw answer;
            Vault.delete(account);
            access = null;
            throw new SignedOut();
        }
    }

    synchronized void replace(Tokens tokens) throws Exception {
        // Saved first: once used, the one before is no longer good.
        Vault.write(tokens.refresh, account);
        access = tokens.access;
        until = SystemClock.elapsedRealtime() + (tokens.seconds - 30) * 1000;
    }

    synchronized void signOut() {
        String refresh = Vault.read(account);
        Vault.delete(account);
        access = null;
        if (refresh == null) return;
        try {
            Http.call(server + "/api/v1/auth/app/sign-out", new JSONObject().put("refresh_token", refresh), null);
        } catch (Exception unreachable) {
            // The device is out either way: on the server the session ends by itself.
        }
    }
}
