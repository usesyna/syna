package com.usesyna.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.view.View;
import android.widget.EditText;
import android.widget.TextView;
import androidx.lifecycle.Lifecycle;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.InputStream;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

@RunWith(AndroidJUnit4.class)
public class PhoneTest {

    private final Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
    private final Lock.Asker system = Lock.asker;
    private final java.util.function.LongSupplier clock = Lock.clock;
    private ActivityScenario<?> scenario;

    @Before
    public void start() {
        Servers.start(context);
        Lock.start(context);
    }

    @After
    public void forget() {
        if (scenario != null) scenario.close();
        for (Server server : Servers.all()) Servers.remove(server.id);
        context.getSharedPreferences("lock", Context.MODE_PRIVATE).edit().clear().commit();
        Lock.restart();
        Lock.asker = system;
        Lock.clock = clock;
        Links.forget();
    }

    private static Server signIn(Stub stub, String person) throws Exception {
        Servers.add(stub.url(), new Tokens(Stub.json("one")), person, person + "@example.com");
        return Servers.active();
    }

    private static Stub.Answer nothing(Stub.Request request) {
        return new Stub.Answer(200, "{}");
    }

    private static Waiting.Source source(String name, byte[] data) {
        return new Waiting.Source() {
            @Override
            public String name() {
                return name;
            }

            @Override
            public String type() {
                return "image/jpeg";
            }

            @Override
            public InputStream open() {
                return new ByteArrayInputStream(data);
            }
        };
    }

    // --- Shared to Syna

    @Test
    public void whatWaitsComesBackWholeAndGoesWithItsServer() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            byte[] data = new byte[(2 << 20) + 7];
            for (int i = 0; i < data.length; i++) data[i] = (byte) (i / 5);
            String id = UUID.randomUUID().toString();
            List<Waiting.Source> files = List.of(source("van.jpg", data), source("empty.txt", new byte[0]));
            Waiting.add(id, new JSONObject().put("note", "secret words"), files, server.id);

            JSONObject item = Waiting.items(server.id).get(0);
            assertEquals(id, item.getString("id"));
            assertEquals("secret words", item.getString("note"));
            assertEquals(data.length, item.getJSONArray("files").getJSONObject(0).getInt("size"));
            byte[] read = new byte[data.length];
            int length = 0;
            for (int piece = 0; piece < 3; piece++) {
                byte[] part = Waiting.read(server.id, id, 0, piece);
                System.arraycopy(part, 0, read, length, part.length);
                length += part.length;
            }
            assertArrayEquals(data, read);
            assertEquals(0, Waiting.read(server.id, id, 1, 0).length);

            File home = new File(context.getFilesDir(), "waiting/" + server.id + "/" + id);
            assertFalse(new String(Files.readAllBytes(new File(home, "item").toPath())).contains("secret"));
            // A piece put in the place of another does not open.
            Files.copy(new File(home, "0").toPath(), new File(home, "2").toPath());
            assertThrows(Exception.class, () -> Waiting.read(server.id, id, 2, 0));
            assertThrows(Exception.class, () -> Waiting.read(server.id, "../" + id, 0, 0));

            Servers.remove(server.id);
            assertFalse(home.exists());
        }
    }

    @Test
    public void filesTooLargeLeaveNothingBehind() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            Waiting.setMaxBytes(server.id, 60 << 20);
            byte[] data = new byte[(60 << 20) + 1];
            String id = UUID.randomUUID().toString();
            List<Waiting.Source> one = List.of(source("film.mov", data));
            assertThrows(Waiting.TooLarge.class, () -> Waiting.add(id, new JSONObject(), one, server.id));
            Waiting.Source half = source("half.mov", Arrays.copyOf(data, 51 << 20));
            assertThrows(Waiting.TooMuch.class, () -> Waiting.add(id, new JSONObject(), List.of(half, half), server.id));
            assertEquals(0, new File(context.getFilesDir(), "waiting/" + server.id).list().length);
        }
    }

    @Test
    public void nothingIsKeptForAServerTakenOutMeanwhile() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            Waiting.Source last = source("van.jpg", new byte[9]);
            // It goes while its file is being read.
            Waiting.Source file = new Waiting.Source() {
                @Override
                public String name() {
                    return last.name();
                }

                @Override
                public String type() {
                    return last.type();
                }

                @Override
                public InputStream open() throws java.io.IOException {
                    Servers.remove(server.id);
                    return last.open();
                }
            };
            String id = UUID.randomUUID().toString();
            assertThrows(Waiting.Gone.class, () -> Waiting.add(id, new JSONObject(), List.of(file), server.id));
            assertThrows(Waiting.Gone.class, () -> Waiting.add(id, new JSONObject(), List.of(), server.id));
            File left = new File(context.getFilesDir(), "waiting/" + server.id);
            assertFalse(left.exists());
            // What a removal that was stopped left behind goes at the next start.
            assertTrue(left.mkdirs());
            Waiting.keepOnly(Servers.all());
            assertFalse(left.exists());
        }
    }

    @Test
    public void whatIsKeptAgainDoesNotStartItsDaysAgain() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            long day = 86_400_000L, now = System.currentTimeMillis();
            for (long days : new long[] { 29, 31 }) {
                JSONObject said = new JSONObject().put("text", "of " + days).put("at", now - days * day);
                Waiting.add(UUID.randomUUID().toString(), said, List.of(), server.id);
            }
            Waiting.dropOld(server.id);
            List<JSONObject> left = Waiting.items(server.id);
            assertEquals(1, left.size());
            assertEquals("of 29", left.get(0).getString("text"));
            assertEquals(now - 29 * day, left.get(0).getLong("at"));
        }
    }

    @Test
    public void whatCannotBeDeletedIsNotCalledDeleted() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            String id = UUID.randomUUID().toString();
            Waiting.add(id, new JSONObject().put("note", "x"), List.of(), server.id);
            File home = new File(context.getFilesDir(), "waiting/" + server.id);
            assertTrue(home.setWritable(false));
            try {
                assertThrows(java.io.IOException.class, () -> Waiting.forget(server.id, id));
                assertEquals(1, Waiting.items(server.id).size());
            } finally {
                assertTrue(home.setWritable(true));
            }
            Waiting.forget(server.id, id);
            assertEquals(0, home.list().length);
            Waiting.forget(server.id, id);
        }
    }

    /** Files that can be read only once {@link #let} says so. */
    private static final class Slow implements Waiting.Source {

        final java.util.concurrent.CountDownLatch let = new java.util.concurrent.CountDownLatch(1);
        final AtomicInteger opened = new AtomicInteger();
        boolean fails;

        @Override
        public String name() {
            return "van.jpg";
        }

        @Override
        public String type() {
            return "image/jpeg";
        }

        @Override
        public InputStream open() throws java.io.IOException {
            opened.incrementAndGet();
            try {
                let.await();
            } catch (InterruptedException stopped) {
                throw new java.io.IOException(stopped);
            }
            if (fails) throw new java.io.IOException("Not now");
            return new ByteArrayInputStream(new byte[9]);
        }
    }

    private static void waitFor(ActivityScenario<ShareActivity> sheet, ShareActivity.Keeping.Step step) throws Exception {
        AtomicReference<ShareActivity.Keeping.Step> now = new AtomicReference<>();
        for (int i = 0; i < 50; i++) {
            sheet.onActivity((activity) -> now.set(activity.keeping.step.getValue()));
            if (now.get() == step) return;
            Thread.sleep(50);
        }
        assertEquals(step, now.get());
    }

    @Test
    public void turningThePhoneSavesOnceAndNobodyLeavesHalfway() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            Intent share = new Intent(context, ShareActivity.class).setAction(Intent.ACTION_SEND).setType("text/plain");
            share.putExtra(Intent.EXTRA_TEXT, "Words");
            ActivityScenario<ShareActivity> sheet = ActivityScenario.launch(share);
            scenario = sheet;
            Slow slow = new Slow();
            sheet.onActivity((activity) -> {
                activity.files.add(slow);
                activity.findViewById(R.id.save).performClick();
            });
            sheet.recreate();
            sheet.onActivity((activity) -> {
                activity.findViewById(R.id.save).performClick();
                activity.findViewById(R.id.cancel).callOnClick();
                assertFalse(activity.findViewById(R.id.save).isEnabled());
                assertFalse(activity.findViewById(R.id.cancel).isEnabled());
                activity.getOnBackPressedDispatcher().onBackPressed();
                assertFalse(activity.isFinishing());
            });
            slow.let.countDown();
            waitFor(sheet, ShareActivity.Keeping.Step.SAVED);
            assertEquals(1, slow.opened.get());
            assertEquals(1, Waiting.items(server.id).size());
        }
    }

    @Test
    public void aNoteTakenOutAfterAFailureDoesNotComeBack() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            Intent share = new Intent(context, ShareActivity.class).setAction(Intent.ACTION_SEND).setType("text/plain");
            share.putExtra(Intent.EXTRA_TEXT, "Words");
            ActivityScenario<ShareActivity> sheet = ActivityScenario.launch(share);
            scenario = sheet;
            Slow slow = new Slow();
            slow.fails = true;
            slow.let.countDown();
            sheet.onActivity((activity) -> {
                activity.files.add(slow);
                ((EditText) activity.findViewById(R.id.note)).setText("A secret");
                activity.findViewById(R.id.save).performClick();
            });
            waitFor(sheet, null);
            sheet.onActivity((activity) -> {
                assertEquals(View.VISIBLE, activity.findViewById(R.id.problem).getVisibility());
                activity.files.clear();
                ((EditText) activity.findViewById(R.id.note)).setText("");
                activity.findViewById(R.id.save).performClick();
            });
            waitFor(sheet, ShareActivity.Keeping.Step.SAVED);
            assertFalse(Waiting.items(server.id).get(0).has("note"));
        }
    }

    @Test
    public void aLinkSharedFromTheBrowserIsKeptForTheChosenServer() throws Exception {
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            Server server = signIn(stub, "anna");
            Intent share = new Intent(context, ShareActivity.class).setAction(Intent.ACTION_SEND).setType("text/plain");
            share.putExtra(Intent.EXTRA_TEXT, "https://example.com/a").putExtra(Intent.EXTRA_SUBJECT, "A page");
            // A way to a file of ours is not something another app lends.
            share.putExtra(Intent.EXTRA_STREAM, Uri.parse("content://" + context.getPackageName() + ".fileprovider/x/y"));
            ActivityScenario<ShareActivity> sheet = ActivityScenario.launch(share);
            scenario = sheet;
            sheet.onActivity((activity) -> {
                // It is said before anything is saved without it.
                TextView problem = activity.findViewById(R.id.problem);
                assertEquals(context.getString(R.string.share_missing, 1, 1), problem.getText().toString());
                assertEquals(View.VISIBLE, problem.getVisibility());
                ((EditText) activity.findViewById(R.id.note)).setText("Read it");
                activity.findViewById(R.id.save).performClick();
            });
            for (int i = 0; i < 40 && Waiting.items(server.id).isEmpty(); i++) Thread.sleep(100);
            JSONObject item = Waiting.items(server.id).get(0);
            assertEquals("https://example.com/a", item.getString("url"));
            assertEquals("A page", item.getString("title"));
            assertEquals("Read it", item.getString("note"));
            assertEquals(0, item.getJSONArray("files").length());
            assertEquals(0, stub.requests.size());
        }
    }

    // --- The lock

    @Test
    public void theSystemMayAskForThePerson() {
        assertEquals(PackageManager.PERMISSION_GRANTED, context.checkSelfPermission(Manifest.permission.USE_BIOMETRIC));
    }

    @Test
    public void itLocksAfterTheTimeAndOpensOnlyForThePerson() throws Exception {
        AtomicLong now = new AtomicLong(1000);
        AtomicBoolean own = new AtomicBoolean(true);
        AtomicInteger asked = new AtomicInteger();
        Lock.clock = now::get;
        Lock.asker = (activity, reason, answer) -> {
            asked.incrementAndGet();
            answer.accept(own.get());
        };
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            signIn(stub, "anna");
            ActivityScenario<MainActivity> app = ActivityScenario.launch(MainActivity.class);
            scenario = app;
            app.moveToState(Lifecycle.State.RESUMED);
            app.onActivity((activity) -> Lock.set(activity, 60, (done) -> assertTrue(done)));

            leaveFor(app, now, 59);
            app.onActivity((activity) -> assertFalse(covered(activity)));

            own.set(false);
            asked.set(0);
            leaveFor(app, now, 60);
            app.onActivity((activity) -> {
                assertTrue(covered(activity));
                assertEquals(1, asked.get());
                Lock.set(activity, Lock.NEVER, (done) -> assertFalse("Turned off while locked", done));
            });
            own.set(true);
            app.onActivity((activity) -> activity.findViewById(R.id.unlock).performClick());
            app.onActivity((activity) -> assertFalse(covered(activity)));
        }
    }

    @Test
    public void leavingWhileAskedIsNoted() throws Exception {
        AtomicLong now = new AtomicLong(1000);
        AtomicReference<java.util.function.Consumer<Boolean>> question = new AtomicReference<>();
        Lock.clock = now::get;
        Lock.asker = (activity, reason, answer) -> answer.accept(true);
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            signIn(stub, "anna");
            ActivityScenario<MainActivity> app = ActivityScenario.launch(MainActivity.class);
            scenario = app;
            app.onActivity((activity) -> Lock.set(activity, 60, (done) -> assertTrue(done)));
            Lock.asker = (activity, reason, answer) -> question.set(answer);
            for (boolean own : new boolean[] { true, false }) {
                app.onActivity((activity) -> Lock.set(activity, 60, (done) -> activity.cover()));
                leaveFor(app, now, 60);
                app.onActivity((activity) -> {
                    assertTrue(covered(activity));
                    question.get().accept(own);
                    assertEquals(!own, covered(activity));
                });
            }
        }
    }

    @Test
    public void behindTheLockNoPageStarts() throws Exception {
        AtomicBoolean own = new AtomicBoolean(false);
        AtomicInteger asked = new AtomicInteger();
        Lock.asker = (activity, reason, answer) -> {
            asked.incrementAndGet();
            answer.accept(own.get());
        };
        context.getSharedPreferences("lock", Context.MODE_PRIVATE).edit().putInt("after", 0).commit();
        Lock.restart();
        try (Stub stub = new Stub(PhoneTest::nothing)) {
            signIn(stub, "anna");
            ActivityScenario<MainActivity> app = ActivityScenario.launch(MainActivity.class);
            scenario = app;
            app.onActivity((activity) -> {
                assertNull(activity.getBridge());
                assertNotNull(activity.findViewById(R.id.unlock));
            });
            Thread.sleep(1000);
            assertEquals(0, stub.requests.size());
            own.set(true);
            asked.set(0);
            app.onActivity((activity) -> activity.findViewById(R.id.unlock).performClick());
            InstrumentationRegistry.getInstrumentation().waitForIdleSync();
            app.onActivity((activity) -> {
                assertNotNull(activity.getBridge());
                assertNull(activity.findViewById(R.id.unlock));
            });
            app.recreate();
            app.onActivity((activity) -> assertFalse(covered(activity)));
            assertEquals("Starting again is not leaving", 1, asked.get());
        }
    }

    private static boolean covered(MainActivity activity) {
        View page = activity.getBridge().getWebView();
        boolean cover = activity.findViewById(R.id.unlock) != null;
        assertEquals(cover, page.getVisibility() != View.VISIBLE);
        return cover;
    }

    private static void leaveFor(ActivityScenario<MainActivity> app, AtomicLong now, int seconds) {
        app.moveToState(Lifecycle.State.CREATED);
        now.addAndGet(seconds * 1000L);
        app.moveToState(Lifecycle.State.RESUMED);
    }

    // --- Links

    private static Uri link(String url) {
        return Uri.parse("syna://open").buildUpon().appendQueryParameter("url", url).build();
    }

    @Test
    public void aLinkIsOnlyAPageOfAServer() {
        String page = "https://syna.example.com/w/acme/p/a?view=1&x=%20#here";
        assertEquals(page, Links.address(link(page)).toString());
        for (String wrong : Arrays.asList(
            "http://syna.example.com/w/a", "javascript:alert(1)", "https://user@syna.example.com/w/a", "/w/a",
            "https://syna.example.com/api/v1/files/1", "https://syna.example.com//App/authorize")) {
            assertNull(wrong, Links.address(link(wrong)));
        }
        assertNull(Links.address(Uri.parse("syna://signed-in?url=https://syna.example.com/w/a")));
    }

    @Test
    public void aLinkOpensItsServerAndAnUnknownOneIsOnlyNamed() throws Exception {
        try (Stub one = new Stub(PhoneTest::nothing); Stub two = new Stub(PhoneTest::nothing)) {
            Server first = signIn(one, "anna");
            Server second = signIn(two, "anna");
            ActivityScenario<MainActivity> app = ActivityScenario.launch(MainActivity.class);
            scenario = app;
            Intent open = new Intent(context, MainActivity.class).setAction(Intent.ACTION_VIEW);
            app.onActivity((activity) -> activity.startActivity(open.setData(link(one.url() + "/w/acme?x=1#y"))));
            AtomicReference<Server> shown = new AtomicReference<>();
            for (int i = 0; i < 20 && !first.id.equals(shown.get() == null ? null : shown.get().id); i++) {
                Thread.sleep(200);
                app.onActivity((activity) -> shown.set(activity.server));
            }
            assertEquals(first.id, Servers.active().id);
            assertEquals(first.id, shown.get().id);
            assertNull(Links.take(second));
        }
        Links.receive(link("https://unknown.example.com/w/a"));
        assertEquals("https://unknown.example.com", Links.unknown());
        assertEquals(2, Servers.all().size());
        assertNull(Links.another(null));
    }
}
