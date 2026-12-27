package com.usesyna.app;

import android.net.Uri;
import java.util.Locale;

/**
 * The links that open the app: {@code syna://open?url=} and the address of a page of a server. One
 * waits here until the page of its server takes it. A server that is not in the app is only named:
 * the person decides whether to add it.
 */
final class Links {

    static final String HOST = "open";
    private static Uri waiting;
    /** What only a link of a widget may say: which of two accounts on a server, and what to begin. */
    private static String of;
    private static String start;

    static final class Taken {

        final String path;
        /** One of {@link Glance#STARTS}, or none. */
        final String start;

        Taken(String path, String start) {
            this.path = path;
            this.start = start;
        }
    }

    private Links() {}

    static synchronized boolean receive(Uri link) {
        Uri url = address(link);
        if (url == null) return false;
        // Without the key of the widgets it is a link like any other.
        boolean widget = Glance.key().equals(link.getQueryParameter("key"));
        Server server = widget ? Servers.find(link.getQueryParameter("server")) : null;
        // The account of a widget, or nothing: another one is not what was touched.
        if (widget && (server == null || !server.url.equals(origin(url)))) return false;
        forget();
        waiting = url;
        if (server == null) return true;
        of = server.id;
        // Only what the widget has is begun, and only there.
        String begin = link.getQueryParameter("start");
        if (begin != null && Glance.STARTS.contains(begin) && "/capture".equals(url.getPath())) start = begin;
        return true;
    }

    static synchronized void forget() {
        waiting = null;
        of = start = null;
    }

    /**
     * The server of the link, when it is another one than the page on screen is of. None while the
     * app is locked: nothing of what is inside moves until it is opened.
     */
    static synchronized Server another(Server current) {
        if (waiting == null || Lock.locked()) return null;
        if (current != null && leads(current)) return null;
        return known();
    }

    private static Server known() {
        for (Server server : Servers.all()) if (leads(server)) return server;
        return null;
    }

    private static boolean leads(Server server) {
        return server.url.equals(origin(waiting)) && (of == null || of.equals(server.id));
    }

    /** The path for the page of its server, which takes it: null when it is not for this one. */
    static synchronized Taken take(Server server) {
        if (waiting == null || Lock.locked() || server == null || !leads(server)) return null;
        String path = "/" + (waiting.getEncodedPath() == null ? "" : waiting.getEncodedPath().replaceFirst("^/+", ""));
        if (waiting.getEncodedQuery() != null) path += "?" + waiting.getEncodedQuery();
        if (waiting.getEncodedFragment() != null) path += "#" + waiting.getEncodedFragment();
        Taken taken = new Taken(path, start);
        forget();
        return taken;
    }

    /** The address of the server of the link, when the app does not have it. */
    static synchronized String unknown() {
        if (waiting == null || Lock.locked() || known() != null) return null;
        if (of == null) return origin(waiting);
        // Its account went away in the meantime.
        forget();
        return null;
    }

    /** The address of a page inside a link, or null when it is not one the app opens. */
    static Uri address(Uri link) {
        if (!SignIn.SCHEME.equals(link.getScheme()) || !HOST.equals(link.getHost())) return null;
        String text = link.getQueryParameter("url");
        if (text == null) return null;
        Uri url = Uri.parse(text);
        String host = url.getHost();
        if (host == null || host.isEmpty() || url.getUserInfo() != null) return null;
        boolean local = BuildConfig.DEBUG && "http".equals(url.getScheme()) && host.equals("localhost");
        if (!"https".equals(url.getScheme()) && !local) return null;
        // The answers of the server are not pages, and a device is let in by the browser only.
        String first = url.getPathSegments().isEmpty() ? "" : url.getPathSegments().get(0).toLowerCase(Locale.ROOT);
        return first.equals("api") || first.equals("app") ? null : url;
    }

    private static String origin(Uri url) {
        return url.getScheme() + "://" + url.getEncodedAuthority().toLowerCase(Locale.ROOT);
    }
}
