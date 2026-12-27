package com.usesyna.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.net.Uri;
import android.util.Base64;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import androidx.lifecycle.Lifecycle;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.getcapacitor.JSObject;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginResult;
import java.io.File;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

@RunWith(AndroidJUnit4.class)
public class AppTest {

    private static final Map<String, String> FROM_APP = Map.of("Referer", "https://localhost/w/acme");
    private final Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
    private ActivityScenario<MainActivity> scenario;

    @Before
    public void start() {
        Servers.start(context);
    }

    @After
    public void forget() {
        for (Server server : Servers.all()) Servers.remove(server.id);
        Servers.oneStorage = false;
        if (scenario != null) scenario.close();
    }

    private static Server signIn(Stub stub, String person, String tokens) throws Exception {
        Servers.add(stub.url(), new Tokens(Stub.json(tokens)), person, person + "@example.com");
        return Servers.active();
    }

    private static Stub.Answer nothing(Stub.Request request) {
        return new Stub.Answer(200, "{}");
    }

    /** The app as it opens with the server in use. */
    private MainActivity open() {
        AtomicReference<MainActivity> activity = new AtomicReference<>();
        scenario = ActivityScenario.launch(MainActivity.class);
        scenario.moveToState(Lifecycle.State.RESUMED);
        scenario.onActivity(activity::set);
        return activity.get();
    }

    private static ServersPlugin plugin(MainActivity activity) {
        return (ServersPlugin) activity.getBridge().getPlugin("Servers").getInstance();
    }

    private interface Method {
        void run(PluginCall call);
    }

    /** What a page gets when it calls a method of the plugin of its view: a value or a code. */
    private static Object ask(Method method, JSONObject options) throws Exception {
        CompletableFuture<Object> answer = new CompletableFuture<>();
        JSObject given = JSObject.fromJSONObject(options);
        method.run(new PluginCall(null, "Servers", "1", "", given) {
            @Override
            public void resolve() {
                answer.complete(new JSObject());
            }

            @Override
            public void resolve(JSObject data) {
                answer.complete(data);
            }

            @Override
            public void reject(String message, String code) {
                answer.complete(code);
            }

            @Override
            public void successCallback(PluginResult result) {}
        });
        return answer.get(20, TimeUnit.SECONDS);
    }

    private static JSONObject none() {
        return new JSONObject();
    }

    @Test
    public void aCallFollowsNoRedirect() throws Exception {
        try (Stub elsewhere = new Stub(AppTest::nothing)) {
            Stub.Answers away = (request) -> new Stub.Answer(307, "").header("Location", elsewhere.url());
            try (Stub stub = new Stub(away)) {
                Http.call(stub.url(), new JSONObject().put("refresh_token", "secret"), null);
            } catch (Http.Refused refused) {
                assertEquals(307, refused.status);
            }
            assertEquals(0, elsewhere.requests.size());
        }
    }

    @Test
    public void oneRefreshForAllWhoAskAlsoWhenItFails() throws Exception {
        for (int status : new int[] { 200, 503 }) {
            Stub.Answers slow = (request) ->
                (status == 200 ? Stub.tokens("two") : new Stub.Answer(status, "{}")).after(700);
            try (Stub stub = new Stub(slow)) {
                DeviceSession session = Servers.session(signIn(stub, "anna" + status, "one"));
                List<CompletableFuture<String>> all = new ArrayList<>();
                for (int i = 0; i < 6; i++) {
                    CompletableFuture<String> one = new CompletableFuture<>();
                    all.add(one);
                    new Thread(() -> {
                        try {
                            one.complete(session.token("access-one"));
                        } catch (Exception failed) {
                            one.complete(failed.getMessage());
                        }
                    }).start();
                }
                for (CompletableFuture<String> one : all) {
                    String expected = status == 200 ? "access-two" : "Refused with 503";
                    assertEquals(expected, one.get(10, TimeUnit.SECONDS));
                }
                assertEquals(1, stub.requests.size());
            }
        }
    }

    @Test
    public void signingOutDuringARefreshEndsWhatItBrought() throws Exception {
        Stub.Answers answers = (request) ->
            request.path.endsWith("/refresh") ? Stub.tokens("two").after(700) : nothing(request);
        try (Stub stub = new Stub(answers)) {
            Server server = signIn(stub, "anna", "one");
            DeviceSession session = Servers.session(server);
            Thread refresh = new Thread(() -> {
                try {
                    session.token("access-one");
                } catch (Exception ignored) {
                    // What it says does not matter here.
                }
            });
            refresh.start();
            Thread.sleep(300);
            session.signOut();
            refresh.join();
            assertEquals("{\"refresh_token\":\"refresh-two\"}", stub.requests.get(1).body);
            assertNull(Vault.read(server.id));
        }
    }

    @Test
    public void aSignInTooOldIsSaidEveryTime() throws Exception {
        try (Stub stub = new Stub((request) -> new Stub.Answer(401, "{\"code\":\"app.sign_in_expired\"}"))) {
            DeviceSession session = Servers.session(signIn(stub, "anna", "one"));
            for (int i = 0; i < 2; i++) {
                try {
                    session.token("access-one");
                    throw new AssertionError("Not refused");
                } catch (Http.Refused refused) {
                    assertEquals("app.sign_in_expired", refused.code);
                }
            }
        }
    }

    @Test
    public void theSamePersonOnTheSameServerIsThereOnce() throws Exception {
        try (Stub stub = new Stub(AppTest::nothing)) {
            Server first = signIn(stub, "anna", "one");
            signIn(stub, "bruno", "b");
            Server again = signIn(stub, "anna", "two");
            assertEquals(first.id, again.id);
            assertEquals(2, Servers.all().size());
            assertEquals("refresh-two", Vault.read(first.id));
        }
    }

    @Test
    public void aPageReachesOnlyItsServer() throws Exception {
        try (Stub stub = new Stub(AppTest::nothing)) {
            Server b = signIn(stub, "bruno", "b");
            Server a = signIn(stub, "anna", "a");
            MainActivity activity = open();
            ServersPlugin page = plugin(activity);
            JSONObject other = new JSONObject().put("id", b.id);
            assertEquals("not_its_own", ask(page::activate, other));
            assertEquals("not_its_own", ask(page::remove, other));
            assertEquals("not_its_own", ask(page::signIn, new JSONObject().put("url", "https://elsewhere.example.com")));
            assertEquals(a.id, Servers.active().id);
            assertEquals(1, ((JSObject) ask(page::list, none())).getJSONArray("servers").length());

            // Still open while another one is chosen: it has its own token, and no say.
            Servers.activate(b.id);
            assertEquals("access-a", ((JSObject) ask(page::token, none())).getString("token"));
            assertEquals("not_its_own", ask(page::activate, none()));
            WebResourceResponse file = file(activity, a, FROM_APP);
            assertEquals(200, file.getStatusCode());
            Stub.Request asked = null;
            for (Stub.Request one : stub.requests) if (one.path.equals("/api/v1/files/1")) asked = one;
            assertEquals("Bearer access-a", asked.headers.get("authorization"));
        }
    }

    private static WebResourceResponse file(MainActivity activity, Server server, Map<String, String> headers) {
        ServerFiles files = new ServerFiles(activity.getBridge(), server);
        return files.shouldInterceptRequest(null, new WebResourceRequest() {
            @Override
            public Uri getUrl() {
                return Uri.parse("https://localhost/api/v1/files/1");
            }

            @Override
            public boolean isForMainFrame() {
                return false;
            }

            @Override
            public boolean isRedirect() {
                return false;
            }

            @Override
            public boolean hasGesture() {
                return false;
            }

            @Override
            public String getMethod() {
                return "GET";
            }

            @Override
            public Map<String, String> getRequestHeaders() {
                return headers;
            }
        });
    }

    @Test
    public void onlyTheAppGetsFiles() throws Exception {
        try (Stub stub = new Stub((request) -> new Stub.Answer(request.headers.containsKey("if-none-match") ? 304 : 200, ""))) {
            Server server = signIn(stub, "anna", "one");
            MainActivity activity = open();
            assertEquals(403, file(activity, server, Collections.singletonMap("Origin", "null")).getStatusCode());
            assertEquals(403, file(activity, server, Collections.singletonMap("origin", "https://x.example.com")).getStatusCode());
            assertEquals(200, file(activity, server, Collections.singletonMap("Origin", "https://localhost")).getStatusCode());
            // The web view takes no answer without a body: the question is not passed on.
            assertEquals(200, file(activity, server, Map.of("Referer", "https://localhost/w/acme", "If-None-Match", "\"1\"")).getStatusCode());
        }
    }

    @Test
    public void aRemovedServerLeavesNoFile() throws Exception {
        try (Stub stub = new Stub(AppTest::nothing)) {
            Server kept = signIn(stub, "bruno", "b");
            Server gone = signIn(stub, "anna", "a");
            File stays = ServerFiles.place(context, kept, "b.pdf");
            File goes = ServerFiles.place(context, gone, "a.pdf");
            assertTrue(stays.createNewFile() && goes.createNewFile());
            Servers.activate(null);
            ask(plugin(open())::remove, new JSONObject().put("id", gone.id));
            assertFalse(goes.exists());
            assertTrue(stays.exists());
        }
    }

    @Test
    public void aFileArrivesInPieces() throws Exception {
        ServersPlugin page = plugin(open());
        String file = null;
        for (String piece : new String[] { "one ", "two" }) {
            String data = Base64.encodeToString(piece.getBytes(), Base64.NO_WRAP);
            JSObject answer = (JSObject) ask(page::write, new JSONObject().put("file", file).put("data", data));
            if (file != null) assertEquals(file, answer.getString("file"));
            file = answer.getString("file");
        }
        File written = new File(new File(ServerFiles.folder(context, null), file), "part");
        assertEquals("one two", new String(Files.readAllBytes(written.toPath())));
        assertEquals("unreachable", ask(page::write, new JSONObject().put("file", "../x").put("data", "")));
        assertEquals("unreachable", ask(page::open, new JSONObject().put("file", "../x").put("name", "x")));
    }

    /** What the web view of the page keeps under a name. */
    private String stored(MainActivity activity, String script) throws Exception {
        CompletableFuture<String> answer = new CompletableFuture<>();
        activity.runOnUiThread(() -> {
            WebView view = activity.getBridge().getWebView();
            view.evaluateJavascript(script, answer::complete);
        });
        return answer.get(20, TimeUnit.SECONDS);
    }

    @Test
    public void anOlderWebViewForgetsAServerThatWasRemoved() throws Exception {
        try (Stub stub = new Stub(AppTest::nothing)) {
            Servers.oneStorage = true;
            Server server = signIn(stub, "anna", "one");
            // Without a storage of its own, as there.
            Servers.activate(null);
            MainActivity activity = open();
            settle(activity);
            stored(activity, "localStorage.setItem('draft', 'secret')");
            assertEquals("\"secret\"", stored(activity, "localStorage.getItem('draft')"));
            context.getSharedPreferences("servers", Context.MODE_PRIVATE).edit().putString("owner", server.id).commit();
            ask(plugin(activity)::remove, new JSONObject().put("id", server.id));
            String left = null;
            for (int i = 0; i < 40; i++) {
                left = stored(activity, "localStorage.getItem('draft')");
                if ("null".equals(left)) break;
                Thread.sleep(250);
            }
            assertEquals("null", left);
        }
    }

    private void settle(MainActivity activity) throws Exception {
        for (int i = 0; i < 80; i++) {
            if ("\"https://localhost\"".equals(stored(activity, "location.origin"))) return;
            Thread.sleep(250);
        }
        throw new AssertionError("The page did not open");
    }

    @Test
    public void aPageSomebodyWroteReachesNothing() throws Exception {
        String api = "https://localhost/api/v1/files/";
        StringBuilder html = new StringBuilder("<script>fetch('" + api + "fetch')</script>");
        for (String policy : new String[] { "", "origin", "unsafe-url", "same-origin", "no-referrer" }) {
            html.append("<img referrerpolicy='" + policy + "' src='" + api + "img-" + policy + "'>");
        }
        html.append("<script src='" + api + "script'></script><video src='" + api + "video'></video>");
        // As the server sends it.
        String policy = "sandbox allow-scripts; default-src https:; script-src 'unsafe-inline' https:";
        Stub.Answers answers = (request) ->
            request.path.endsWith("/document")
                ? new Stub.Answer(200, html.toString())
                    .header("Content-Type", "text/html")
                    .header("Referrer-Policy", "no-referrer")
                    .header("Content-Security-Policy", policy)
                : nothing(request);
        try (Stub stub = new Stub(answers)) {
            signIn(stub, "anna", "one");
            MainActivity activity = open();
            settle(activity);
            stored(activity, "(() => { history.replaceState(null, '', '/w/acme'); const f = document.createElement('iframe');"
                + "f.sandbox = 'allow-scripts'; f.referrerPolicy = 'no-referrer'; f.src = '/api/v1/html-pages/1/document';"
                + "document.body.append(f); new Image().src = '/api/v1/files/own';"
                + "const v = document.createElement('video'); v.src = '/api/v1/files/own-video'; document.body.append(v) })()");
            Thread.sleep(5000);
            List<String> asked = new ArrayList<>();
            for (Stub.Request one : stub.requests) {
                if (one.path.startsWith("/api/v1/files/") || one.path.startsWith("/api/v1/html")) asked.add(one.path);
            }
            // A video that does not play is asked for more than once.
            Set<String> expected = Set.of("/api/v1/files/own", "/api/v1/files/own-video", "/api/v1/html-pages/1/document");
            assertEquals(expected, new HashSet<>(asked));
        }
    }
}
