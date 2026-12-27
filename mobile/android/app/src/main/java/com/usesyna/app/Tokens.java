package com.usesyna.app;

import org.json.JSONException;
import org.json.JSONObject;

final class Tokens {

    final String access;
    final String refresh;
    final long seconds;

    Tokens(JSONObject json) throws JSONException {
        access = json.getString("access_token");
        refresh = json.getString("refresh_token");
        seconds = json.getLong("expires_in");
    }
}
