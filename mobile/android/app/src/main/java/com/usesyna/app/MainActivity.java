package com.usesyna.app;

import android.content.Intent;
import android.os.Bundle;
import android.webkit.WebView;
import androidx.activity.EdgeToEdge;
import androidx.webkit.ProfileStore;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;
import com.getcapacitor.BridgeActivity;
import java.net.CookieHandler;
import java.util.Collections;
import org.json.JSONException;
import org.json.JSONObject;

/** The web side of one server, or of none: another server starts it again, with its storage. */
public class MainActivity extends BridgeActivity {

    /** The one this web view is for, whatever is chosen next: another gets another view. */
    Server server;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        Servers.start(getApplicationContext());
        registerPlugin(ServersPlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
    }

    @Override
    protected void load() {
        WebView view = findViewById(com.getcapacitor.android.R.id.webview);
        server = Servers.active();
        // The page would not know it is the app, and would stay blank.
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            setContentView(R.layout.old_webview);
            return;
        }
        // Before anything else: a web view that was used cannot change where it keeps its data.
        if (server != null && WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) {
            ProfileStore.getInstance().getOrCreateProfile(server.id);
            WebViewCompat.setProfile(view, server.id);
        }
        Servers.clearOldStorage(view);
        // What the page must know before it runs: that it is the app, and which server it is for.
        WebViewCompat.addDocumentStartJavaScript(
            view,
            "window.synaApp = " + describe(server),
            Collections.singleton("https://localhost")
        );
        super.load();
        // Capacitor would add the cookies of the web side to what the native one asks.
        CookieHandler.setDefault(null);
        ServerFiles files = new ServerFiles(getBridge(), server);
        getBridge().setWebViewClient(files);
        view.setDownloadListener((url, agent, disposition, type, length) -> files.open(url));
        ServerFiles.clean(this);
    }

    private static String describe(Server server) {
        try {
            return new JSONObject().put("server", server == null ? JSONObject.NULL : server.toJson()).toString();
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (intent.getData() != null && SignIn.SCHEME.equals(intent.getData().getScheme())) {
            SignIn.answer(this, intent.getData());
        }
    }
}
