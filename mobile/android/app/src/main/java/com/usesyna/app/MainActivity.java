package com.usesyna.app;

import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.webkit.WebView;
import android.widget.TextView;
import androidx.activity.EdgeToEdge;
import androidx.activity.OnBackPressedCallback;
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
        Lock.start(getApplicationContext());
        if (savedInstanceState == null) Push.open(getIntent());
        registerPlugin(ServersPlugin.class);
        registerPlugin(PhonePlugin.class);
        registerPlugin(OfflinePlugin.class);
        registerPlugin(PushPlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        hideFromList();
        getOnBackPressedDispatcher().addCallback(this, back);
        cover();
    }

    @Override
    protected void load() {
        // Behind the lock no page starts, and nothing is read. Unlocked, the activity starts again.
        if (Lock.locked()) {
            takeLink(getIntent());
            return;
        }
        WebView view = findViewById(com.getcapacitor.android.R.id.webview);
        Server asked = Links.another(Servers.active());
        if (asked != null) Servers.activate(asked.id);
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
        if (intent == null || takeLink(intent)) return;
        if (intent.getData() != null && SignIn.SCHEME.equals(intent.getData().getScheme())) {
            SignIn.answer(this, intent.getData());
        } else if (Push.open(intent)) {
            recreate();
        } else if (getBridge() != null) {
            ((PushPlugin) getBridge().getPlugin("Push").getInstance()).tell();
        }
    }

    // --- Links

    /** Whether it is a link to a page. Taken once: the activity may start again with it. */
    private boolean takeLink(Intent intent) {
        Uri link = intent.getData();
        if (link == null || !Links.HOST.equals(link.getHost())) return false;
        intent.setData(null);
        boolean old = (intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0;
        if (!old && Links.receive(link)) follow();
        return true;
    }

    /** Leads to the link that waits: another server takes the place of this one. */
    private void follow() {
        Server another = Links.another(server);
        if (another != null) {
            Servers.activate(another.id);
            recreate();
        } else if (getBridge() != null) {
            ((PhonePlugin) getBridge().getPlugin("Phone").getInstance()).linkArrived();
        }
    }

    // --- The lock

    private View cover;
    /** Locked, going back leaves the app: there is nothing to go back to. */
    private final OnBackPressedCallback back = new OnBackPressedCallback(false) {
        @Override
        public void handleOnBackPressed() {
            moveTaskToBack(true);
        }
    };

    /** With the lock on, the list of the apps does not show what is inside. */
    void hideFromList() {
        boolean hidden = Lock.after() != Lock.NEVER;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) setRecentsScreenshotEnabled(!hidden);
        else if (hidden) getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_SECURE);
    }

    @Override
    public void onStart() {
        Lock.enter();
        cover();
        super.onStart();
        Push.renew(getApplicationContext(), false);
        // Behind the lock nothing is read.
        if (!Lock.locked()) Widgets.refresh(Widgets.PAUSE);
    }

    @Override
    public void onResume() {
        super.onResume();
        if (Lock.offer()) unlock();
    }

    @Override
    public void onStop() {
        super.onStop();
        // Turning the phone, or starting the page after the unlock, is not leaving.
        if (isChangingConfigurations()) return;
        Lock.leave();
        Widgets.refresh();
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (!Lock.answered(request, result)) super.onActivityResult(request, result, data);
    }

    private void unlock() {
        Lock.unlock(this, () -> {
            // Nothing was started behind the lock.
            if (getBridge() == null) {
                recreate();
                return;
            }
            cover();
            follow();
            Widgets.refresh(Widgets.PAUSE);
        });
    }

    /** Over everything while the app is locked. What is under it takes no touch, key or reader. */
    void cover() {
        boolean locked = Lock.locked();
        back.setEnabled(locked);
        View page = findViewById(com.getcapacitor.android.R.id.webview);
        if (page != null) page.setVisibility(locked ? View.INVISIBLE : View.VISIBLE);
        if (!locked) {
            if (cover != null) ((ViewGroup) cover.getParent()).removeView(cover);
            cover = null;
            return;
        }
        if (page != null) {
            page.clearFocus();
            getSystemService(InputMethodManager.class).hideSoftInputFromWindow(page.getWindowToken(), 0);
        }
        if (cover == null) {
            cover = getLayoutInflater().inflate(R.layout.lock, null);
            addContentView(cover, new ViewGroup.LayoutParams(-1, -1));
            cover.findViewById(R.id.unlock).setOnClickListener((view) -> unlock());
        }
        String kind = Lock.kind(this);
        cover.findViewById(R.id.no_code).setVisibility(kind.equals("none") ? View.VISIBLE : View.GONE);
        TextView button = cover.findViewById(R.id.unlock);
        button.setVisibility(kind.equals("none") ? View.GONE : View.VISIBLE);
        button.setText(kind.equals("code") ? R.string.lock_open_code : R.string.lock_open);
    }
}
