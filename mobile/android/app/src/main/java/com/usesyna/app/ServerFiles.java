package com.usesyna.app;

import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.webkit.MimeTypeMap;
import android.webkit.URLUtil;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import androidx.core.content.FileProvider;
import com.getcapacitor.Bridge;
import com.getcapacitor.BridgeWebViewClient;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * Answers the web side when it asks its own address for something of the server: images,
 * videos and files, whose tags cannot carry a token. The rest comes from the app itself.
 */
final class ServerFiles extends BridgeWebViewClient {

    private static final String[] PASSED_ON = { "Accept", "Range" };
    private static final Pattern IMAGES = Pattern.compile(
        "/api/v1/((conversations/[^/]+/)?attachments/[^/]+/content|users/[^/]+/avatar|workspaces/[^/]+/emoji/[^/]+/image)");
    private static final String FOLDER = "opened";
    private static final String ENCODED_NAME = "filename*=UTF-8''";
    private final Bridge bridge;
    private final Server server;

    ServerFiles(Bridge bridge, Server server) {
        super(bridge);
        this.bridge = bridge;
        this.server = server;
    }

    private boolean ofServer(Uri url) {
        return ofApp(url) && url.getPath() != null && url.getPath().startsWith("/api/");
    }

    private boolean ofApp(Uri url) {
        return bridge.getLocalUrl().equals(url.getScheme() + "://" + url.getAuthority());
    }

    @Override
    public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
        if (!ofServer(request.getUrl())) return super.shouldInterceptRequest(view, request);
        String method = request.getMethod();
        if (!method.equals("GET") && !method.equals("HEAD")) return failed(405, "Method Not Allowed");
        if (!fromApp(request.getRequestHeaders())) return failed(403, "Forbidden");
        Map<String, String> headers = new HashMap<>();
        for (Map.Entry<String, String> header : request.getRequestHeaders().entrySet()) {
            for (String name : PASSED_ON) {
                if (name.equalsIgnoreCase(header.getKey())) headers.put(name, header.getValue());
            }
        }
        String kept = keepable(request.getUrl(), method, headers);
        try {
            HttpURLConnection connection = ask(request.getUrl(), method, headers);
            int status = connection.getResponseCode();
            if (kept == null) return answer(connection);
            if (isAway(status)) return kept(kept);
            if (status == 403 || status == 404 || status == 410) Offline.forget(kept, server.id);
            String type = connection.getContentType();
            WebResourceResponse answer = answer(connection);
            if (status == 200 && type != null && type.startsWith("image/")) {
                answer.setData(new Kept(answer.getData(), type, kept, server.id));
            }
            return answer;
        } catch (DeviceSession.SignedOut | Http.Refused refused) {
            boolean away = refused instanceof Http.Refused && isAway(((Http.Refused) refused).status);
            return away && kept != null ? kept(kept) : failed(502, "Bad Gateway");
        } catch (Exception unreachable) {
            return kept == null ? failed(502, "Bad Gateway") : kept(kept);
        }
    }

    /** Whether the server says it is starting, or a proxy that it is not there. */
    static boolean isAway(int status) {
        return status >= 502 && status <= 504;
    }

    /**
     * The images of pages, messages and people, whole: what is kept to be seen without a network.
     * Of the other files nothing stays on the device.
     */
    static String keepable(Uri url, String method, Map<String, String> headers) {
        String path = url.getEncodedPath();
        if (!method.equals("GET") || header(headers, "Range") != null || !IMAGES.matcher(path).matches()) return null;
        String query = url.getEncodedQuery();
        return "IMAGE " + path + (query == null ? "" : "?" + query);
    }

    private WebResourceResponse kept(String address) {
        try {
            Offline.Entry entry = Offline.read(address, server.id);
            Map<String, String> headers = new HashMap<>();
            guard(headers);
            return new WebResourceResponse(
                entry.type.split(";")[0].trim(), null, 200, "OK", headers, new ByteArrayInputStream(entry.body));
        } catch (Exception nothing) {
            return failed(502, "Bad Gateway");
        }
    }

    /** An image on its way to the page, kept once all of it went by. */
    private static final class Kept extends FilterInputStream {

        private final ByteArrayOutputStream whole = new ByteArrayOutputStream();
        private final String type;
        private final String address;
        private final String server;
        private boolean done;

        Kept(InputStream in, String type, String address, String server) {
            super(in);
            this.type = type;
            this.address = address;
            this.server = server;
        }

        @Override
        public int read() throws IOException {
            byte[] one = new byte[1];
            return read(one, 0, 1) < 0 ? -1 : one[0] & 0xff;
        }

        @Override
        public int read(byte[] block, int start, int length) throws IOException {
            int n = super.read(block, start, length);
            if (n > 0 && whole.size() <= Offline.LARGEST) whole.write(block, start, n);
            if (n < 0 && !done) {
                done = true;
                try {
                    Offline.save(whole.toByteArray(), type, address, server);
                } catch (Exception notKept) {
                    // It is shown all the same.
                }
            }
            return n;
        }
    }

    /**
     * Whether the page of the app asks, or a page somebody wrote. That one runs in a frame of its
     * own, whose origin is {@code null}, but an image it asks for carries no origin: what tells it
     * apart is that it comes from an address of the server, or says nothing of where from. The
     * frame itself is opened without saying it, and only a document asks this way.
     */
    private boolean fromApp(Map<String, String> headers) {
        String origin = header(headers, "Origin");
        if (origin != null) return origin.equals(bridge.getLocalUrl());
        String from = header(headers, "Referer");
        if (from == null) return header(headers, "Upgrade-Insecure-Requests") != null;
        Uri page = Uri.parse(from);
        return ofApp(page) && !ofServer(page) && !"/".equals(page.getPath());
    }

    private static String header(Map<String, String> headers, String name) {
        for (Map.Entry<String, String> header : headers.entrySet()) {
            if (header.getKey().equalsIgnoreCase(name)) return header.getValue();
        }
        return null;
    }

    private static WebResourceResponse failed(int status, String reason) {
        return new WebResourceResponse(
            "text/plain", "utf-8", status, reason, Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }

    private HttpURLConnection ask(Uri url, String method, Map<String, String> headers) throws Exception {
        if (server == null) throw new IOException("No server");
        DeviceSession session = Servers.session(server);
        String query = url.getEncodedQuery();
        String address = server.url + url.getEncodedPath() + (query == null ? "" : "?" + query);
        String token = session.token(null);
        HttpURLConnection connection = Http.get(address, token, method, headers);
        if (connection.getResponseCode() != 401) return connection;
        connection.disconnect();
        return Http.get(address, session.token(token), method, headers);
    }

    /** A file somebody uploaded never runs with the rights of the app, whatever shows it. */
    private static void guard(Map<String, String> headers) {
        headers.putIfAbsent("content-security-policy", "sandbox");
        headers.put("x-content-type-options", "nosniff");
    }

    private static WebResourceResponse answer(HttpURLConnection connection) throws IOException {
        int status = connection.getResponseCode();
        Map<String, String> headers = new HashMap<>();
        for (Map.Entry<String, List<String>> header : connection.getHeaderFields().entrySet()) {
            if (header.getKey() == null) continue;
            headers.put(header.getKey().toLowerCase(Locale.ROOT), header.getValue().get(0));
        }
        headers.remove("set-cookie");
        headers.remove("transfer-encoding");
        guard(headers);
        String type = headers.getOrDefault("content-type", "application/octet-stream");
        String reason = connection.getResponseMessage();
        InputStream body = status < 400 ? connection.getInputStream() : connection.getErrorStream();
        // A redirect is never handed on, and the web view takes none: 304 has no body of its own.
        if (status / 100 == 3) return failed(502, "Bad Gateway");
        return new WebResourceResponse(
            type.split(";")[0].trim(),
            type.startsWith("text/") ? "utf-8" : null,
            status,
            reason == null || reason.isEmpty() ? "OK" : reason,
            headers,
            body == null ? new ByteArrayInputStream(new byte[0]) : body
        );
    }

    /**
     * A link to a file of the server opens in the app made for it: going there would leave Syna,
     * and show what somebody uploaded in its place. A link with the whole address of the server
     * stays in the app.
     */
    @Override
    public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        Uri url = request.getUrl();
        if (!request.isForMainFrame()) return super.shouldOverrideUrlLoading(view, request);
        boolean whole = server != null && server.url.equals(url.getScheme() + "://" + url.getAuthority());
        if (whole) url = url.buildUpon().scheme("https").encodedAuthority("localhost").build();
        if (ofServer(url)) {
            open(url.toString());
            return true;
        }
        if (!whole) return super.shouldOverrideUrlLoading(view, request);
        view.loadUrl(url.toString());
        return true;
    }

    void open(String address) {
        Uri url = Uri.parse(address);
        if (!ofServer(url)) return;
        ServersPlugin.WORK.execute(() -> {
            try {
                HttpURLConnection connection = ask(url, "GET", Collections.emptyMap());
                if (connection.getResponseCode() != 200) throw new IOException("No file");
                File file = place(bridge.getContext(), server, name(address, connection));
                try (InputStream in = connection.getInputStream(); OutputStream out = new FileOutputStream(file)) {
                    byte[] block = new byte[1 << 16];
                    for (int n; (n = in.read(block)) > 0; ) out.write(block, 0, n);
                }
                show(bridge.getContext(), file);
            } catch (Exception failed) {
                ((ServersPlugin) bridge.getPlugin("Servers").getInstance()).fileFailed();
            }
        });
    }

    /** The name the server gives, which may hold accents: Android reads only the plain form. */
    private static String name(String address, HttpURLConnection connection) {
        String given = connection.getHeaderField("Content-Disposition");
        int start = given == null ? -1 : given.indexOf(ENCODED_NAME);
        if (start < 0) return URLUtil.guessFileName(address, given, connection.getContentType());
        return Uri.decode(given.substring(start + ENCODED_NAME.length()).split(";")[0].trim());
    }

    /** In a folder of its own, so that it keeps its name. */
    static File place(Context context, Server server, String name) throws IOException {
        File folder = new File(folder(context, server), UUID.randomUUID().toString());
        if (!folder.mkdirs()) throw new IOException("No room");
        return new File(folder, name.replace('/', '-'));
    }

    static File folder(Context context, Server server) {
        return new File(new File(context.getCacheDir(), FOLDER), server == null ? "none" : server.id);
    }

    static void show(Context context, File file) {
        String name = file.getName();
        String ending = name.substring(name.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT);
        String type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ending);
        Uri shared = FileProvider.getUriForFile(context, context.getPackageName() + ".fileprovider", file);
        int flags = Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK;
        try {
            context.startActivity(new Intent(Intent.ACTION_VIEW).setDataAndType(shared, type).setFlags(flags));
        } catch (ActivityNotFoundException nothingOpensIt) {
            Intent send = new Intent(Intent.ACTION_SEND).setType(type == null ? "*/*" : type);
            send.putExtra(Intent.EXTRA_STREAM, shared).setFlags(flags);
            context.startActivity(Intent.createChooser(send, name).setFlags(flags));
        }
    }

    /** What was opened before does not stay on the device. */
    static void clean(Context context) {
        File[] servers = new File(context.getCacheDir(), FOLDER).listFiles();
        long yesterday = System.currentTimeMillis() - 24 * 60 * 60 * 1000;
        if (servers != null) for (File server : servers) clean(server, yesterday);
    }

    /** What was opened of a server until then. */
    static void clean(File server, long until) {
        File[] folders = server.listFiles();
        if (folders == null) return;
        for (File folder : folders) {
            File[] files = folder.listFiles();
            if (folder.lastModified() > until || files == null) continue;
            for (File file : files) file.delete();
            folder.delete();
        }
        server.delete();
    }
}
