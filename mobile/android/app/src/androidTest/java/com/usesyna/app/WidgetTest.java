package com.usesyna.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProviderInfo;
import android.content.ComponentName;
import android.content.Context;
import android.net.Uri;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.RemoteViews;
import android.widget.TextView;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import androidx.work.WorkInfo;
import androidx.work.WorkManager;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;
import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

@RunWith(AndroidJUnit4.class)
public class WidgetTest {

    private final Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
    private final Lock.Asker system = Lock.asker;
    private final Supplier<int[]> placed = Widgets.onScreen;

    @Before
    public void start() {
        Servers.start(context);
        Widgets.onScreen = () -> new int[] { 7 };
    }

    @After
    public void forget() {
        for (Server server : Servers.all()) Servers.remove(server.id);
        context.getSharedPreferences("lock", Context.MODE_PRIVATE).edit().clear().commit();
        Lock.restart();
        Lock.asker = system;
        Links.forget();
        Widgets.onScreen = placed;
        Widgets.choices(context).edit().clear().commit();
    }

    private static JSONObject row(String title, Object due) throws Exception {
        return new JSONObject()
            .put("id", UUID.randomUUID().toString())
            .put("title", title)
            .put("project_name", "Secret project")
            .put("due", due);
    }

    private static Stub.Answer feed(Stub.Request request) throws Exception {
        if (!request.path.contains("/me/tasks/feed")) return new Stub.Answer(200, "{}");
        LocalDate today = LocalDate.now();
        JSONArray tasks = new JSONArray()
            .put(row("Secret offer", today.minusDays(1).toString()))
            .put(row("Secret paint", today.toString()))
            .put(row("Far", today.plusDays(30).toString()))
            .put(row("Never", JSONObject.NULL));
        return new Stub.Answer(200, new JSONObject().put("tasks", tasks).toString());
    }

    private static Server signIn(Stub stub, String person) throws Exception {
        Servers.add(stub.url(), new Tokens(Stub.json("one")), person, person + "@example.com");
        return Servers.active();
    }

    private static void until(BooleanSupplier done) throws Exception {
        for (int i = 0; i < 100 && !done.getAsBoolean(); i++) Thread.sleep(50);
        assertTrue(done.getAsBoolean());
    }

    private static int kept(Server server) {
        Glance rows = Glance.read(server.id);
        return rows == null ? -1 : rows.rows.size();
    }

    /** The widget on the home screen, where each drawing goes over the one before. */
    private View home;

    /** The words a person reads on it. */
    private List<String> words(RemoteViews views) {
        List<String> words = new ArrayList<>();
        InstrumentationRegistry.getInstrumentation().runOnMainSync(() -> {
            if (home == null) home = views.apply(context, new FrameLayout(context));
            else views.reapply(context, home);
            read(home, words);
        });
        return words;
    }

    private static void read(View view, List<String> words) {
        if (view.getVisibility() != View.VISIBLE) return;
        if (view instanceof TextView) words.add(((TextView) view).getText().toString());
        if (!(view instanceof ViewGroup)) return;
        for (int i = 0; i < ((ViewGroup) view).getChildCount(); i++) read(((ViewGroup) view).getChildAt(i), words);
    }

    @Test
    public void whatIsDueSoonIsKeptAndIsNotReadable() throws Exception {
        try (Stub stub = new Stub(WidgetTest::feed)) {
            Server server = signIn(stub, "anna");
            until(() -> kept(server) == 2);
            assertEquals("Secret offer", Glance.read(server.id).rows.get(0).title);
            String saved = context.getSharedPreferences("vault", Context.MODE_PRIVATE).getAll().toString();
            assertFalse(saved.contains("Secret"));
            List<String> words = words(Widgets.today(server, 300, 180));
            assertTrue(words.contains("Secret offer"));
            assertTrue(words.contains(context.getString(R.string.widget_day)));
            // In a low one there is room for one row.
            assertFalse(words(Widgets.today(server, 300, 100)).contains("Secret paint"));
        }
    }

    @Test
    public void withTheLockOnThereAreOnlyNumbers() throws Exception {
        Lock.asker = (activity, reason, answer) -> answer.accept(true);
        AtomicInteger asked = new AtomicInteger();
        try (Stub stub = new Stub((request) -> {
            if (request.path.contains("/me/tasks/feed")) asked.incrementAndGet();
            return feed(request);
        })) {
            Server server = signIn(stub, "anna");
            until(() -> kept(server) == 2);
            assertTrue(words(Widgets.today(server, 300, 300)).contains("Secret offer"));
            try (ActivityScenario<MainActivity> app = ActivityScenario.launch(MainActivity.class)) {
                app.onActivity((activity) -> Lock.set(activity, 0, (own) -> assertTrue(own)));
                // At once, and also in what comes next.
                assertNull(Glance.read(server.id).rows.get(0).title);
                int before = asked.get();
                Widgets.refresh();
                until(() -> asked.get() > before);
                Thread.sleep(500);
                assertNull(Glance.read(server.id).rows.get(0).title);
                assertNull(Glance.read(server.id).rows.get(0).id);
                List<String> words = words(Widgets.today(server, 300, 300));
                assertFalse(words.toString().contains("Secret"));
                assertEquals(2, words.stream().filter("1"::equals).count());

                app.onActivity((activity) -> Lock.set(activity, Lock.NEVER, (own) -> assertTrue(own)));
                until(() -> Glance.read(server.id).rows.get(0).title != null);
                words = words(Widgets.today(server, 300, 300));
                assertTrue(words.contains("Secret offer"));
                assertFalse(words.contains("1"));
            }
        }
    }

    @Test
    public void nothingIsLeftOfAServerThatIsOut() throws Exception {
        AtomicBoolean slow = new AtomicBoolean();
        try (Stub stub = new Stub((request) -> feed(request).after(slow.get() && request.path.contains("feed") ? 600 : 0))) {
            Server server = signIn(stub, "anna");
            until(() -> kept(server) == 2);
            // An answer that comes after the sign out is not kept.
            slow.set(true);
            Widgets.refresh();
            Thread.sleep(200);
            Servers.session(server).signOut();
            assertEquals(-1, kept(server));
            Thread.sleep(1000);
            assertEquals(-1, kept(server));
            assertEquals(List.of(), Vault.accounts("glance:"));
        }
    }

    @Test
    public void anEndedSessionClearsAndNoNetworkDoesNot() throws Exception {
        AtomicInteger state = new AtomicInteger(200);
        AtomicInteger asked = new AtomicInteger();
        try (Stub stub = new Stub((request) -> {
            asked.incrementAndGet();
            if (state.get() == 200) return feed(request);
            JSONObject expired = new JSONObject().put("code", "app.sign_in_expired");
            return new Stub.Answer(state.get(), expired.toString());
        })) {
            Server server = signIn(stub, "anna");
            until(() -> kept(server) == 2);
            state.set(500);
            int before = asked.get();
            Widgets.refresh();
            until(() -> asked.get() > before);
            Thread.sleep(500);
            assertEquals(2, kept(server));
            state.set(401);
            Widgets.refresh();
            until(() -> kept(server) == -1);
        }
    }

    @Test
    public void theDaysPassWithoutTheApp() {
        long now = 1_798_369_200_000L;
        LocalDate today = Glance.day(now);
        List<Glance.Row> rows = new ArrayList<>();
        for (int days : new int[] { -7, 0, 1 }) rows.add(new Glance.Row(today.plusDays(days), "1", "x", "y"));
        Glance kept = new Glance(now, rows);
        assertEquals(2, kept.due(now).size());
        assertFalse(kept.old(now));
        assertEquals(3, kept.due(now + 24 * 3600_000L).size());
        assertTrue(kept.old(now + 24 * 3600_000L));
    }

    @Test
    public void aDateOfTheServerIsTheDayItIsHere() {
        assertEquals(LocalDate.of(2026, 12, 27), Glance.day("2026-12-27"));
        assertEquals(LocalDate.of(2026, 12, 27), Glance.day("2026-12-27T23:30:00"));
        LocalDate here = Glance.day(java.time.Instant.parse("2026-12-27T23:30:00Z").toEpochMilli());
        for (String text : new String[] {
            "2026-12-27T23:30:00Z", "2026-12-27T23:30:00.123+00:00", "2026-12-27T23:30Z", "2026-12-28T01:30:00+02:00" }) {
            assertEquals(text, here, Glance.day(text));
        }
        assertNull(Glance.day("soon"));
    }

    /**
     * Two accounts on one server: the link opens the one of the widget. Anybody can write such a
     * link, so without the key it chooses nothing and begins nothing.
     */
    @Test
    public void onlyALinkOfAWidgetChoosesTheAccountAndBegins() throws Exception {
        try (Stub stub = new Stub(WidgetTest::feed)) {
            Server first = signIn(stub, "anna");
            Server second = signIn(stub, "bruno");
            Links.receive(Glance.link(first, "/capture", "voice", "guessed"));
            assertNull(Links.another(second));
            Links.Taken taken = Links.take(second);
            assertEquals("/capture", taken.path);
            assertNull(taken.start);

            Links.receive(Glance.link(first, "/capture", "voice", Glance.key()));
            assertEquals(first.id, Links.another(second).id);
            assertNull(Links.take(second));
            taken = Links.take(first);
            assertEquals("/capture", taken.path);
            assertEquals("voice", taken.start);
            assertNull(Links.take(first));
        }
    }

    @Test
    public void aWidgetIsOfTheServerThatWasChosen() throws Exception {
        try (Stub stub = new Stub(WidgetTest::feed)) {
            assertNull(Widgets.server(context, 7));
            Server first = signIn(stub, "anna");
            Server second = signIn(stub, "bruno");
            assertEquals(second.id, Widgets.server(context, 7).id);
            Widgets.choices(context).edit().putString("7", first.id).commit();
            assertEquals(first.id, Widgets.server(context, 7).id);
            // Another one would not be what was asked.
            Servers.remove(first.id);
            assertNull(Widgets.server(context, 7));
            assertEquals(List.of(context.getString(R.string.widget_today), context.getString(R.string.widget_sign_in)),
                words(Widgets.today(null, 300, 180)));
            new TodayWidget().onDeleted(context, new int[] { 7 });
            assertNotNull(Widgets.server(context, 7));
        }
    }

    /**
     * The account of the widget went away, or its server is another: nothing opens, and nothing
     * begins, in the account that is left.
     */
    @Test
    public void aWidgetOfAnAccountThatIsGoneOpensNothing() throws Exception {
        try (Stub stub = new Stub(WidgetTest::feed)) {
            Server first = signIn(stub, "anna");
            Server second = signIn(stub, "bruno");
            Uri link = Glance.link(first, "/capture", "photo", Glance.key());
            Uri other = Uri.parse(link.toString().replace(Uri.encode(first.url), Uri.encode("https://other.example.com")));
            assertFalse(Links.receive(other));
            // Only a capture is begun.
            assertTrue(Links.receive(Glance.link(first, "/tasks", "photo", Glance.key())));
            Links.Taken taken = Links.take(first);
            assertEquals("/tasks", taken.path);
            assertNull(taken.start);

            // Gone while the link waits, then before it is touched.
            assertTrue(Links.receive(link));
            Servers.remove(first.id);
            assertNull(Links.another(second));
            assertNull(Links.take(second));
            assertNull(Links.unknown());
            assertFalse(Links.receive(link));
            assertNull(Links.take(second));
        }
    }

    @Test
    public void withTheLockOnTheSettingsNameNobody() throws Exception {
        try (Stub stub = new Stub(WidgetTest::feed)) {
            String host = Uri.parse(signIn(stub, "anna").url).getAuthority();
            assertEquals(host, WidgetSettings.names(context, Servers.all())[1]);
            signIn(stub, "bruno");
            assertEquals(host + ", bruno@example.com", WidgetSettings.names(context, Servers.all())[2]);
            context.getSharedPreferences("lock", Context.MODE_PRIVATE).edit().putInt("after", 0).commit();
            Lock.restart();
            Lock.start(context);
            assertArrayEquals(
                new String[] { context.getString(R.string.widget_in_use), "Server 1", "Server 2" },
                WidgetSettings.names(context, Servers.all())
            );
        }
    }

    @Test
    public void onlyTheServersOfTheWidgetsAreAskedAndNotOverAndOver() throws Exception {
        AtomicInteger asked = new AtomicInteger();
        try (Stub stub = new Stub((request) -> {
            if (request.path.contains("/me/tasks/feed")) asked.incrementAndGet();
            return feed(request);
        })) {
            Widgets.onScreen = () -> new int[0];
            Server first = signIn(stub, "anna");
            Server second = signIn(stub, "bruno");
            Widgets.refreshAndWait();
            assertEquals(0, asked.get());

            Widgets.onScreen = () -> new int[] { 7 };
            Widgets.choices(context).edit().putString("7", first.id).commit();
            Widgets.refreshAndWait();
            assertEquals(1, asked.get());
            assertEquals(2, kept(first));
            assertEquals(-1, kept(second));
            Widgets.refresh(Widgets.PAUSE);
            Thread.sleep(500);
            assertEquals(1, asked.get());
            // Leaving the app is always worth it.
            Widgets.refreshAndWait();
            assertEquals(2, asked.get());
        }
    }

    /** The system keeps the app alive for it: over only when a new token has been saved. */
    @Test
    public void afterANotificationTheUpdateIsWaitedFor() throws Exception {
        AtomicBoolean expired = new AtomicBoolean();
        try (Stub stub = new Stub((request) -> {
            if (request.path.contains("/refresh")) {
                expired.set(false);
                return Stub.tokens("two").after(600);
            }
            return expired.get() ? new Stub.Answer(401, "{}") : feed(request);
        })) {
            Server server = signIn(stub, "anna");
            until(() -> kept(server) == 2);
            Glance.forget(server.id);
            expired.set(true);
            WidgetWork.wait = 0;
            WorkManager works = WorkManager.getInstance(context);
            WidgetWork.ask(context);
            WidgetWork.ask(context);
            for (int i = 0; i < 200 && !done(works); i++) Thread.sleep(20);
            assertTrue(done(works));
            assertEquals(2, kept(server));
            assertEquals("refresh-two", Vault.read(server.id));
        } finally {
            WidgetWork.wait = 10;
            WorkManager.getInstance(context).cancelUniqueWork(WidgetWork.NAME);
        }
    }

    /** What changes while the update runs is asked for once more, however many say it. */
    @Test
    public void aNotificationDuringAnUpdateIsNotLeftOut() throws Exception {
        AtomicInteger asked = new AtomicInteger();
        AtomicBoolean slow = new AtomicBoolean();
        try (Stub stub = new Stub((request) -> {
            if (request.path.contains("/me/tasks/feed")) asked.incrementAndGet();
            return feed(request).after(slow.get() ? 1000 : 0);
        })) {
            Server server = signIn(stub, "anna");
            until(() -> kept(server) == 2);
            Widgets.refreshAndWait();
            int before = asked.get();
            slow.set(true);
            WidgetWork.wait = 0;
            WidgetWork.ask(context);
            until(() -> asked.get() == before + 1);
            for (int i = 0; i < 3; i++) WidgetWork.ask(context);
            until(() -> asked.get() == before + 2);
            Thread.sleep(2500);
            assertEquals(before + 2, asked.get());
        } finally {
            WidgetWork.wait = 10;
            WorkManager.getInstance(context).cancelUniqueWork(WidgetWork.NAME);
        }
    }

    private static boolean done(WorkManager works) throws Exception {
        List<WorkInfo> all = works.getWorkInfosForUniqueWork(WidgetWork.NAME).get();
        assertEquals(1, all.size());
        return all.get(0).getState() == WorkInfo.State.SUCCEEDED;
    }

    @Test
    public void theThingsToDoAreNotForTheLockScreen() {
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        boolean found = false;
        for (AppWidgetProviderInfo widget : manager.getInstalledProviders()) {
            if (!widget.provider.equals(new ComponentName(context, TodayWidget.class))) continue;
            found = true;
            assertTrue((widget.widgetCategory & AppWidgetProviderInfo.WIDGET_CATEGORY_NOT_KEYGUARD) != 0);
        }
        assertTrue(found);
    }

    /** Only the camera of the capture, and only while it can take a photo: whatever has the focus. */
    @Test
    public void onlyTheCameraOfTheCaptureIsPressed() throws Exception {
        String page =
            "document.body.innerHTML = '<button id=other>x</button><input id=camera type=file capture>';" +
            "window.pressed = 'none'; const seen = (e) => { e.preventDefault(); window.pressed = e.target.id };" +
            "document.getElementById('other').onclick = seen; document.getElementById('camera').onclick = seen;" +
            "document.getElementById('other').focus();";
        try (ActivityScenario<MainActivity> app = ActivityScenario.launch(MainActivity.class)) {
            for (int i = 0; i < 100 && !"true".equals(run(app, "!!document.querySelector('button')")); i++) Thread.sleep(100);
            assertEquals("\"camera\"", pressed(app, page, "camera"));
            assertEquals("\"none\"", pressed(app, page, "other"));
            assertEquals("\"none\"", pressed(app, page, "gone"));
            assertEquals("\"none\"", pressed(app, page + "document.getElementById('camera').disabled = true;", "camera"));
        }
    }

    private static String pressed(ActivityScenario<MainActivity> app, String page, String id) throws Exception {
        run(app, "(() => {" + page + "})()");
        app.onActivity((activity) -> PhonePlugin.press(activity.getBridge().getWebView(), id));
        Thread.sleep(700);
        return run(app, "window.pressed");
    }

    private static String run(ActivityScenario<MainActivity> app, String script) throws Exception {
        CompletableFuture<String> answer = new CompletableFuture<>();
        app.onActivity((activity) -> activity.getBridge().getWebView().evaluateJavascript(script, answer::complete));
        return answer.get(20, TimeUnit.SECONDS);
    }
}
