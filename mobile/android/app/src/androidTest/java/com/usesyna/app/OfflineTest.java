package com.usesyna.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.net.Uri;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Collections;
import java.util.List;
import java.util.UUID;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

@RunWith(AndroidJUnit4.class)
public class OfflineTest {

    private static final long DAY = 86_400_000;
    private final Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();

    @Before
    public void start() {
        Servers.start(context);
        Lock.start(context);
    }

    @After
    public void forget() {
        Offline.clock = System::currentTimeMillis;
        for (Server server : Servers.all()) Servers.remove(server.id);
    }

    private static String signIn(Stub stub, String person) throws Exception {
        Servers.add(stub.url(), new Tokens(Stub.json("one")), person, person + "@example.com");
        return Servers.active().id;
    }

    private static Stub.Answer nothing(Stub.Request request) {
        return new Stub.Answer(200, "{}");
    }

    private File home(String server) {
        return new File(context.getNoBackupFilesDir(), "offline/" + server);
    }

    private static void keep(String text, String address, String server) throws Exception {
        Offline.save(text.getBytes(StandardCharsets.UTF_8), "application/json", address, server);
    }

    private static String read(String address, String server) throws Exception {
        try {
            return new String(Offline.read(address, server).body, StandardCharsets.UTF_8);
        } catch (Offline.Missing missing) {
            return missing.getMessage();
        }
    }

    @Test
    public void whatIsKeptIsReadAgainAndSaysNothingOnTheDisk() throws Exception {
        try (Stub stub = new Stub(OfflineTest::nothing)) {
            String server = signIn(stub, "anna");
            // Nothing before the server says it may be.
            keep("secret words", "secret", server);
            assertEquals("nothing", read("secret", server));
            Offline.allow(true, server);
            keep("secret words", "secret", server);
            assertEquals("secret words", read("secret", server));
            for (File file : home(server).listFiles()) {
                String inside = new String(Files.readAllBytes(file.toPath()), StandardCharsets.ISO_8859_1);
                assertFalse(inside.contains("secret"));
                assertFalse(file.getName().contains("secret"));
            }
            // One put in the place of another does not open.
            keep("other", "other", server);
            File[] files = home(server).listFiles((file) -> !file.getName().equals("state"));
            byte[] first = Files.readAllBytes(files[0].toPath());
            Files.write(files[0].toPath(), Files.readAllBytes(files[1].toPath()));
            Files.write(files[1].toPath(), first);
            assertEquals("nothing", read("secret", server));
            assertEquals("nothing", read("other", server));
            // Too large for what is kept, the one of before does not stay in its place.
            keep("small", "large", server);
            Offline.save(new byte[Offline.LARGEST + 1], "image/png", "large", server);
            assertEquals("nothing", read("large", server));
        }
    }

    @Test
    public void onceTheServerIsBackOnlyWhatItConfirmsIsShown() throws Exception {
        try (Stub stub = new Stub(OfflineTest::nothing)) {
            String server = signIn(stub, "anna");
            Offline.allow(true, server);
            for (String name : List.of("one", "two", "three")) keep(name, name, server);
            assertNull(Offline.unconfirmed(server));
            Offline.challenge(server);
            assertEquals("nothing", read("one", server));
            assertNotNull(Offline.unconfirmed(server));
            keep("one again", "one", server);
            Offline.forget("two", server);
            assertEquals("three", Offline.unconfirmed(server));
            assertEquals("one again", read("one", server));
            // Asking twice whether it may be kept does not bring back what waits.
            Offline.allow(true, server);
            assertEquals("nothing", read("three", server));
        }
    }

    @Test
    public void afterSevenDaysOrWithTheClockSetBackNothingOpens() throws Exception {
        try (Stub stub = new Stub(OfflineTest::nothing)) {
            String server = signIn(stub, "anna");
            Offline.allow(true, server);
            keep("text", "one", server);
            Offline.clock = () -> System.currentTimeMillis() + 6 * DAY;
            assertEquals("text", read("one", server));
            Offline.clock = () -> System.currentTimeMillis() + 3 * DAY;
            assertEquals("expired", read("one", server));
            Offline.clock = () -> System.currentTimeMillis() + 8 * DAY;
            Offline.clean(Servers.all());
            assertEquals(1, home(server).list().length);
            Offline.clock = System::currentTimeMillis;
            assertEquals("expired", read("one", server));
            // The server answers again: it starts from nothing.
            Offline.allow(true, server);
            assertEquals("nothing", read("one", server));
            keep("new", "one", server);
            assertEquals("new", read("one", server));
        }
    }

    @Test
    public void onlyARoundTheServerAllowsMakesTheDaysStartAgain() throws Exception {
        Stub.Answers answers = (request) ->
            request.path.endsWith("/refresh") ? new Stub.Answer(200, Stub.json("two").toString()) : nothing(request);
        try (Stub stub = new Stub(answers)) {
            String server = signIn(stub, "anna");
            Offline.allow(true, server);
            keep("text", "one", server);
            // A widget or a notification that renews the token says nothing of what is kept.
            Offline.clock = () -> System.currentTimeMillis() + 6 * DAY;
            Servers.session(Servers.active()).token("access-one");
            Offline.left(server);
            Offline.clock = () -> System.currentTimeMillis() + 8 * DAY;
            assertEquals("expired", assertThrows(Offline.Missing.class, () -> Offline.left(server)).getMessage());
            // Nor does a round alone, before the setting is known, nor what is kept in it.
            Offline.clock = System::currentTimeMillis;
            Offline.allow(true, server);
            Offline.clock = () -> System.currentTimeMillis() + 6 * DAY;
            Offline.challenge(server);
            keep("again", "one", server);
            Offline.clock = () -> System.currentTimeMillis() + 8 * DAY;
            assertEquals("expired", read("one", server));
            Offline.clock = System::currentTimeMillis;
            Offline.allow(true, server);
            Offline.clock = () -> System.currentTimeMillis() + 6 * DAY;
            Offline.challenge(server);
            Offline.allow(true, server);
            keep("again", "one", server);
            Offline.clock = () -> System.currentTimeMillis() + 12 * DAY;
            assertEquals("again", read("one", server));
            // Said again a day later without a round, it begins one: all is asked again.
            Offline.allow(true, server);
            assertEquals("nothing", read("one", server));
        }
    }

    @Test
    public void halfAFileIsNotLeftBehind() throws Exception {
        File file = ServerFiles.place(context, null, "part");
        ServersPlugin.append("b25l", file);
        ServersPlugin.append("IHR3bw==", file);
        assertEquals("one two", new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8));
        assertThrows(Exception.class, () -> ServersPlugin.append("a", file));
        assertFalse(file.getParentFile().exists());
    }

    @Test
    public void theOldestGoFirst() throws Exception {
        try (Stub stub = new Stub(OfflineTest::nothing)) {
            String server = signIn(stub, "anna");
            Offline.allow(true, server);
            for (int i = 0; i < Offline.MOST; i++) keep("" + i, "" + i, server);
            Offline.clock = () -> System.currentTimeMillis() + 60_000;
            assertEquals("0", read("0", server));
            keep("last", "last", server);
            assertEquals("0", read("0", server));
            assertEquals("last", read("last", server));
            assertEquals(Offline.MOST + 1, home(server).list().length);
        }
    }

    @Test
    public void itIsErasedWhenTheServerClosesTheDeviceOut() throws Exception {
        for (String code : List.of("app.sign_in_again", "app.sign_in_expired", "app.disabled")) {
            String body = new JSONObject().put("code", code).toString();
            int status = code.equals("app.disabled") ? 403 : 401;
            Stub.Answers answers = (request) ->
                request.path.endsWith("/refresh") ? new Stub.Answer(status, body) : nothing(request);
            try (Stub stub = new Stub(answers)) {
                String server = signIn(stub, "anna");
                Offline.allow(true, server);
                keep("text", "one", server);
                String id = UUID.randomUUID().toString();
                Waiting.add(id, new JSONObject().put("text", "not sent"), Collections.emptyList(), server);
                assertThrows(Exception.class, () -> Servers.session(Servers.active()).token("access-one"));
                assertFalse(code, home(server).exists());
                assertNull(code, Vault.read("offline." + server));
                // An answer that comes late keeps nothing.
                assertThrows(Offline.Missing.class, () -> Offline.allow(true, server));
                keep("late", "one", server);
                assertFalse(code, home(server).exists());
                // What was not sent waits for the same person.
                assertTrue(DeviceSession.isShut(server));
                assertEquals(server, signIn(stub, "anna"));
                assertFalse(DeviceSession.isShut(server));
                assertEquals("not sent", Waiting.items(server).get(0).getString("text"));
                Servers.remove(server);
            }
        }
    }

    @Test
    public void eachServerHasItsOwnAndOneGoesAlone() throws Exception {
        try (Stub stub = new Stub(OfflineTest::nothing)) {
            String anna = signIn(stub, "anna");
            String bruno = signIn(stub, "bruno");
            for (String server : List.of(anna, bruno)) {
                Offline.allow(true, server);
                keep(server.equals(anna) ? "of anna" : "of bruno", "one", server);
            }
            assertEquals("of anna", read("one", anna));
            Servers.remove(anna);
            assertFalse(home(anna).exists());
            assertThrows(Offline.Missing.class, () -> Offline.allow(true, anna));
            assertEquals("of bruno", read("one", bruno));
            // The administrator turned it off.
            Offline.allow(false, bruno);
            assertFalse(home(bruno).exists());
            assertNull(Vault.read("offline." + bruno));
        }
    }

    @Test
    public void onlyImagesAreKeptOfTheFiles() {
        String api = "https://localhost/api/v1";
        Uri image = Uri.parse(api + "/attachments/a/content?size=2");
        assertEquals(
            "IMAGE /api/v1/attachments/a/content?size=2", ServerFiles.keepable(image, "GET", Collections.emptyMap()));
        assertNull(ServerFiles.keepable(image, "HEAD", Collections.emptyMap()));
        assertNull(ServerFiles.keepable(image, "GET", Collections.singletonMap("Range", "bytes=0-1")));
        for (String path : List.of("/conversations/a/attachments/b/content", "/users/a/avatar", "/workspaces/a/emoji/b/image")) {
            assertNotNull(path, ServerFiles.keepable(Uri.parse(api + path), "GET", Collections.emptyMap()));
        }
        for (String path : List.of("/exports/a/download", "/memory/items/a/file", "/instance/audit", "/attachments/a/content/b")) {
            assertNull(path, ServerFiles.keepable(Uri.parse(api + path), "GET", Collections.emptyMap()));
        }
        assertTrue(ServerFiles.isAway(503));
        assertFalse(ServerFiles.isAway(500));
    }
}
