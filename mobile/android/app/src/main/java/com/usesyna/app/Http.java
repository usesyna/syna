package com.usesyna.app;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.json.JSONException;
import org.json.JSONObject;

/** Calls to the API made by the native side. No cookies and nothing kept on disk. */
final class Http {

    /** An answer of the server that is not the one asked for, with the code of the API. */
    static final class Refused extends Exception {

        final int status;
        final String code;

        Refused(int status, String code) {
            super("Refused with " + status);
            this.status = status;
            this.code = code;
        }
    }

    private static final int REDIRECTS = 3;

    private Http() {}

    static JSONObject call(String url, JSONObject body, String token) throws IOException, JSONException, Refused {
        return call(url, body, token, 30_000);
    }

    static JSONObject call(String url, JSONObject body, String token, int millis)
        throws IOException, JSONException, Refused {
        HttpURLConnection connection = open(url, token);
        connection.setConnectTimeout(Math.min(millis, 15_000));
        connection.setReadTimeout(millis);
        try {
            connection.setRequestProperty("Accept", "application/json");
            if (body != null) {
                connection.setRequestMethod("POST");
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json");
                connection.getOutputStream().write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            int status = connection.getResponseCode();
            String text = read(status < 400 ? connection.getInputStream() : connection.getErrorStream());
            if (status / 100 == 2) return text.isEmpty() ? new JSONObject() : new JSONObject(text);
            String code = null;
            try {
                code = new JSONObject(text).optString("code", null);
            } catch (JSONException notOfTheApi) {
                // A proxy answered.
            }
            throw new Refused(status, code);
        } finally {
            connection.disconnect();
        }
    }

    /** A file. The token goes to the server it belongs to and nowhere else. */
    static HttpURLConnection get(String url, String token, String method, Map<String, String> headers)
        throws IOException {
        URL first = new URL(url);
        URL next = first;
        for (int i = 0; ; i++) {
            boolean own = next.getAuthority().equals(first.getAuthority()) && next.getProtocol().equals(first.getProtocol());
            HttpURLConnection connection = open(next.toString(), own ? token : null);
            connection.setRequestMethod(method);
            for (Map.Entry<String, String> header : headers.entrySet()) {
                connection.setRequestProperty(header.getKey(), header.getValue());
            }
            int status = connection.getResponseCode();
            String location = connection.getHeaderField("Location");
            if (status / 100 != 3 || status == 304 || location == null) return connection;
            connection.disconnect();
            if (i == REDIRECTS) throw new IOException("Too many redirects");
            next = new URL(next, location);
        }
    }

    private static HttpURLConnection open(String url, String token) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setUseCaches(false);
        connection.setConnectTimeout(15_000);
        connection.setReadTimeout(30_000);
        if (token != null) connection.setRequestProperty("Authorization", "Bearer " + token);
        return connection;
    }

    private static String read(InputStream stream) throws IOException {
        if (stream == null) return "";
        ByteArrayOutputStream all = new ByteArrayOutputStream();
        byte[] block = new byte[8192];
        for (int n; (n = stream.read(block)) > 0; ) all.write(block, 0, n);
        return all.toString("UTF-8");
    }
}
