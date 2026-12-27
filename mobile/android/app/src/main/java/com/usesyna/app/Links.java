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

    private Links() {}

    static synchronized boolean receive(Uri link) {
        Uri url = address(link);
        if (url == null) return false;
        waiting = url;
        return true;
    }

    static synchronized void forget() {
        waiting = null;
    }

    /**
     * The server of the link, when it is another one than the page on screen is of. None while the
     * app is locked: nothing of what is inside moves until it is opened.
     */
    static synchronized Server another(Server current) {
        if (waiting == null || Lock.locked()) return null;
        if (current != null && current.url.equals(origin(waiting))) return null;
        return known();
    }

    private static Server known() {
        for (Server server : Servers.all()) if (server.url.equals(origin(waiting))) return server;
        return null;
    }

    /** The path for the page of its server, which takes it: null when it is not for this one. */
    static synchronized String take(Server server) {
        if (waiting == null || Lock.locked() || server == null || !server.url.equals(origin(waiting))) return null;
        String path = "/" + (waiting.getEncodedPath() == null ? "" : waiting.getEncodedPath().replaceFirst("^/+", ""));
        if (waiting.getEncodedQuery() != null) path += "?" + waiting.getEncodedQuery();
        if (waiting.getEncodedFragment() != null) path += "#" + waiting.getEncodedFragment();
        waiting = null;
        return path;
    }

    /** The address of the server of the link, when the app does not have it. */
    static synchronized String unknown() {
        return waiting == null || Lock.locked() || known() != null ? null : origin(waiting);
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
