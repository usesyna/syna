package com.usesyna.app;

import org.json.JSONException;
import org.json.JSONObject;

/** A server the person signed in to. Each has a storage of its own for the web side. */
final class Server {

    final String id;
    final String url;
    /** Who is signed in there: the same person coming back finds their storage again. */
    final String personId;
    final String person;

    Server(String id, String url, String personId, String person) {
        this.id = id;
        this.url = url;
        this.personId = personId;
        this.person = person;
    }

    static Server from(JSONObject json) throws JSONException {
        return new Server(
            json.getString("id"),
            json.getString("url"),
            json.getString("personId"),
            json.getString("person")
        );
    }

    JSONObject toJson() throws JSONException {
        return new JSONObject().put("id", id).put("url", url).put("personId", personId).put("person", person);
    }
}
