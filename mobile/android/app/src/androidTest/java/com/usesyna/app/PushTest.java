package com.usesyna.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.service.notification.StatusBarNotification;
import android.util.Base64;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.UUID;
import java.util.concurrent.Callable;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

@RunWith(AndroidJUnit4.class)
public class PushTest {

    private final Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
    private final NotificationManager manager = context.getSystemService(NotificationManager.class);

    @Before
    public void start() {
        InstrumentationRegistry.getInstrumentation()
            .getUiAutomation()
            .grantRuntimePermission(context.getPackageName(), Manifest.permission.POST_NOTIFICATIONS);
        Servers.start(context);
        forget();
    }

    @After
    public void forget() {
        for (Server server : Servers.all()) Servers.remove(server.id);
        for (PushDevice device : PushDevice.all()) PushDevice.delete(device.server);
        manager.cancelAll();
    }

    private static PushDevice device(String server) throws Exception {
        PushDevice device = PushDevice.create(server, "https://push.example.com", "key", "token", "https://push.example.com/v1/x");
        device.save();
        return device;
    }

    /** A message a server encrypted for these keys: the same steps as on the phone, the other way. */
    private static String packet(PushDevice device, String text) throws Exception {
        return PushDevice.text(Sealed.seal(device, text.getBytes(StandardCharsets.UTF_8)));
    }

    private static JSONObject message(String title, String tag) throws Exception {
        return new JSONObject()
            .put("title", title)
            .put("body", "")
            .put("path", "/w/acme")
            .put("tag", tag)
            .put("workspace_id", "w")
            .put("unread", 2);
    }

    private StatusBarNotification[] shown(int count) throws Exception {
        for (int i = 0; i < 40 && manager.getActiveNotifications().length != count; i++) Thread.sleep(50);
        StatusBarNotification[] shown = manager.getActiveNotifications();
        assertEquals(count, shown.length);
        return shown;
    }

    private static String title(StatusBarNotification shown) {
        return String.valueOf(shown.getNotification().extras.getCharSequence(Notification.EXTRA_TITLE));
    }

    /** The example of RFC 8291, appendix A. */
    @Test
    public void aPacketOfTheStandardOpens() throws Exception {
        PushDevice device = device("a");
        device.values
            .put("private", "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94")
            .put("public", "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4")
            .put("secret", "BTBZMqHH6r4Tts7J_aSIgg");
        byte[] packet = Base64.decode(
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN",
            Base64.URL_SAFE
        );
        assertEquals("When I grow up, I want to be a watermelon", new String(device.open(packet), StandardCharsets.UTF_8));
        packet[packet.length - 1] ^= 1;
        assertThrows(GeneralSecurityException.class, () -> device.open(packet));
    }

    @Test
    public void aNotificationIsOpenedWithTheKeysOfItsServer() throws Exception {
        device("one");
        PushDevice two = device("two");
        Push.show(context, packet(two, message("Anna mentioned you", "conversation:1").toString()));
        StatusBarNotification first = shown(1)[0];
        assertEquals("Anna mentioned you", title(first));
        assertEquals("two conversation:1", first.getTag());
        // The same place again takes its place, another one stands beside it.
        Push.show(context, packet(two, message("Bruno mentioned you", "conversation:1").toString()));
        for (int i = 0; i < 40 && title(shown(1)[0]).startsWith("Anna"); i++) Thread.sleep(50);
        assertEquals("Bruno mentioned you", title(shown(1)[0]));
        Push.show(context, packet(two, message("A page", "page:1").toString()));
        shown(2);
        Push.clear(context, "one");
        shown(2);
        Push.clear(context, "two");
        shown(0);
    }

    @Test
    public void whatCannotBeOpenedSaysNothing() throws Exception {
        PushDevice gone = device("gone");
        String packet = packet(gone, message("secret", "x").toString());
        PushDevice.delete("gone");
        // Nobody is signed in with notifications on: there is no news to tell.
        Push.show(context, packet);
        Thread.sleep(300);
        shown(0);
        device("other");
        for (String text : new String[] { packet, null, "", "%%", "AAAA" }) Push.show(context, text);
        assertEquals(context.getString(R.string.push_unreadable), title(shown(1)[0]));
    }

    @Test
    public void anAddressIsAskedOnceForWhatItWasMadeFor() throws Exception {
        try (Stub stub = new Stub((request) -> new Stub.Answer(201, "{\"endpoint\":\"https://p/v1/" + UUID.randomUUID() + "\"}"))) {
            Callable<PushDevice> ask = () -> Push.device("a", stub.url(), "k", "token");
            PushDevice first = ask.call();
            JSONObject asked = new JSONObject(stub.requests.get(0).body);
            assertEquals("/v1/addresses", stub.requests.get(0).path);
            assertEquals("fcm token k", asked.getString("platform") + " " + asked.getString("token") + " " + asked.getString("server"));
            Push.registered("a", "d1");
            assertEquals("d1", ask.call().id());
            assertEquals(1, stub.requests.size());
            // Google gave the device another name.
            PushDevice next = Push.device("a", stub.url(), "k", "token2");
            assertNull(next.id());
            assertNotEquals(first.values.getString("private"), next.values.getString("private"));
            assertThrows(IllegalArgumentException.class, () -> Push.device("b", "http://push.example.com", "k", "t"));
        }
    }

    @Test
    public void aTapOpensItsServerAndRemovingOneForgetsItsKeys() throws Exception {
        try (Stub stub = new Stub((request) -> new Stub.Answer(200, "{}"))) {
            Servers.add(stub.url(), new Tokens(Stub.json("a")), "anna", "anna");
            Server anna = Servers.active();
            Servers.add(stub.url(), new Tokens(Stub.json("b")), "bruno", "bruno");
            Server bruno = Servers.active();
            Intent tap = new Intent().putExtra(Push.SERVER, anna.id).putExtra(Push.PATH, "/w/acme");
            assertFalse(Push.open(new Intent().putExtra(Push.SERVER, "unknown").putExtra(Push.PATH, "/")));
            assertFalse(Push.open(new Intent(tap).addFlags(Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY)));
            assertTrue(Push.open(tap));
            assertEquals(anna.id, Servers.active().id);
            assertNull(Push.take(bruno));
            assertEquals("/w/acme", Push.take(anna));
            assertNull(Push.take(anna));

            device(anna.id);
            Push.registered(anna.id, "d1");
            // Signing in again there is a new device for the server, with the same keys here.
            Servers.add(stub.url(), new Tokens(Stub.json("c")), "anna", "anna");
            assertNull(PushDevice.of(anna.id).id());
            Servers.remove(anna.id);
            assertNull(PushDevice.of(anna.id));
        }
    }

    @Test
    public void withoutItsFirebaseProjectTheAppSaysItCannotReceiveThem() {
        assertFalse(Push.supported(context));
    }
}
