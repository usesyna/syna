package com.usesyna.app;

import android.annotation.SuppressLint;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.SystemClock;
import android.provider.Settings;
import android.service.notification.StatusBarNotification;
import android.util.Base64;
import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;
import com.google.android.gms.tasks.Tasks;
import com.google.firebase.FirebaseApp;
import com.google.firebase.messaging.FirebaseMessaging;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.json.JSONException;
import org.json.JSONObject;

/** Notifications on this phone, for all its servers. */
final class Push {

    static final String SERVER = "com.usesyna.app.server";
    static final String PATH = "com.usesyna.app.path";
    private static final String CHANNEL = "messages";

    /** Where the notification the person tapped leads, until the page of that server is there. */
    private static String[] opening;

    /** The server uses a relay this app does not know. */
    static final class Unsupported extends Exception {}

    /**
     * The one relay this app gives its name to. A server cannot choose another: it would learn
     * which phone this is, and what it does with it is not known. Replaced in the tests.
     */
    static String relay = BuildConfig.PUSH_RELAY;
    /** An address is renewed after a week; nobody renews one of an app that is not opened. */
    private static final long RENEWAL = TimeUnit.DAYS.toMillis(7);
    private static final int MOST = 9999;

    private static final Object REGISTERING = new Object();
    private static final ExecutorService RENEWING = Executors.newSingleThreadExecutor();
    /** How many times each server was turned off: what was asked before is not kept. */
    private static final Map<String, Integer> turns = new HashMap<>();
    private static volatile long renewed;

    private Push() {}

    /** Whether the app was built with the file of its Firebase project. */
    static boolean supported(Context context) {
        return !FirebaseApp.getApps(context).isEmpty();
    }

    /** On, for a person who asked for it: also after they removed this device from another one. */
    static void turnOn(Context context, Server server, String relay, String key) throws Exception {
        if (!Push.relay.equals(relay)) throw new Unsupported();
        String token = token();
        synchronized (REGISTERING) {
            signedInAgain(server.id);
            register(context, server, key, token);
        }
    }

    private static String token() throws Exception {
        return Tasks.await(FirebaseMessaging.getInstance().getToken(), 30, TimeUnit.SECONDS);
    }

    /**
     * Tells the server where this device is, with a new address when what the one it has was made
     * for has changed. What was there before works until the server has the new one.
     */
    static PushDevice register(Context context, Server server, String key, String token) throws Exception {
        // One at a time, and apart from the lock of {@link #forget}: signing out waits for nobody.
        synchronized (REGISTERING) {
            int turn = turn(server.id);
            PushDevice known = PushDevice.of(server.id);
            PushDevice device = known;
            boolean old = known != null && System.currentTimeMillis() - known.values.optLong("made") > RENEWAL;
            if (known == null || old || !known.isFor(relay, key, token)) {
                JSONObject asked = new JSONObject().put("platform", "fcm").put("token", token).put("server", key);
                String endpoint = Http.call(relay + "/v1/addresses", asked, null, 10_000).getString("endpoint");
                device = PushDevice.create(server.id, relay, key, token, endpoint);
            }
            String name = Settings.Global.getString(context.getContentResolver(), Settings.Global.DEVICE_NAME);
            JSONObject body = new JSONObject()
                .put("endpoint", device.values.getString("endpoint"))
                .put(
                    "keys",
                    new JSONObject()
                        .put("p256dh", device.values.getString("public"))
                        .put("auth", device.values.getString("secret"))
                )
                .put("label", name == null || name.isEmpty() ? Build.MODEL : name)
                .put("replaces", known == null || known.id() == null ? JSONObject.NULL : known.id());
            String url = server.url + "/api/v1/notifications/push/subscriptions";
            JSONObject answer = Http.call(url, body, Servers.session(server).token(null));
            device.values.put("id", answer.getString("id"));
            synchronized (Push.class) {
                // Turned off, or signed out, while the network answered.
                if (turn(server.id) != turn || Servers.find(server.id) == null) {
                    throw new IllegalStateException("No longer on");
                }
                device.save();
            }
            return device;
        }
    }

    /**
     * Whenever the app is opened, a few times a day at most, and when Google gives this device
     * another name ({@code now}): every server with notifications on is told, not only the one on
     * screen.
     */
    static void renew(Context context, boolean now) {
        if (!supported(context)) return;
        RENEWING.execute(() -> {
            if (!now && renewed != 0 && SystemClock.elapsedRealtime() - renewed < TimeUnit.HOURS.toMillis(12)) return;
            if (PushDevice.all().isEmpty() || !NotificationManagerCompat.from(context).areNotificationsEnabled()) return;
            try {
                // Without a network, or a server that does not answer: again the next time.
                if (renew(context, token())) renewed = SystemClock.elapsedRealtime();
            } catch (Exception unreachable) {
                // As above.
            }
        });
    }

    /** Whether every server was told. */
    static boolean renew(Context context, String token) {
        boolean all = true;
        for (PushDevice device : PushDevice.all()) {
            Server server = Servers.find(device.server);
            if (server == null) {
                PushDevice.delete(device.server);
                continue;
            }
            int turn = turn(server.id);
            try {
                JSONObject instance = Http.call(server.url + "/api/v1/instance", null, null);
                // Turned off there for now, or not for this app.
                if (instance.isNull("push_public_key") || !relay.equals(instance.optString("push_relay_url"))) continue;
                // Turned off here since the list was read.
                if (turn(server.id) != turn || PushDevice.of(server.id) == null) continue;
                register(context, server, instance.getString("push_public_key"), token);
            } catch (Http.Refused refused) {
                // The person removed this device from another one.
                if ("push.not_found".equals(refused.code)) forget(context, server.id);
                else all = false;
            } catch (Exception failed) {
                all = false;
            }
        }
        return all;
    }

    private static synchronized int turn(String server) {
        return turns.getOrDefault(server, 0);
    }

    /** The person signed in to this server again: for it this is another device. */
    static synchronized void signedInAgain(String server) {
        turns.merge(server, 1, Integer::sum);
        PushDevice device = PushDevice.of(server);
        if (device == null) return;
        device.values.remove("id");
        try {
            device.save();
        } catch (GeneralSecurityException failed) {
            // As before: the server then says that it does not know the device.
        }
    }

    /** What arrives from now on cannot be opened, whether or not the server knows. */
    static synchronized void forget(Context context, String server) {
        turns.merge(server, 1, Integer::sum);
        if (PushDevice.of(server) == null) return;
        PushDevice.delete(server);
        clear(context, server);
        // Google forgets the device as well, once no server needs it.
        if (PushDevice.all().isEmpty() && supported(context)) FirebaseMessaging.getInstance().deleteToken();
    }

    /** All read elsewhere: what is still shown is old. */
    static void clear(Context context, String server) {
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        for (StatusBarNotification shown : manager.getActiveNotifications()) {
            if (shown.getTag() != null && shown.getTag().startsWith(server + " ")) {
                manager.cancel(shown.getTag(), shown.getId());
            }
        }
    }

    /** Shows what arrived, opened with the keys of the server that wrote it. */
    static void show(Context context, String packet) {
        byte[] bytes;
        try {
            bytes = Base64.decode(packet == null ? "" : packet, Base64.URL_SAFE);
        } catch (IllegalArgumentException notBase64) {
            bytes = new byte[0];
        }
        boolean any = false;
        for (PushDevice device : PushDevice.all()) {
            any = true;
            try {
                JSONObject message = new JSONObject(new String(device.open(bytes), StandardCharsets.UTF_8));
                show(context, device.server, message);
                return;
            } catch (GeneralSecurityException | JSONException notOfThisServer) {
                // Another one wrote it.
            }
        }
        // With no server left the person has turned them off: nothing is news here.
        if (!any) return;
        notify(context, "unreadable", builder(context).setContentTitle(context.getString(R.string.push_unreadable)));
    }

    private static void show(Context context, String server, JSONObject message) throws JSONException {
        String tag = server + " " + message.optString("tag");
        Intent open = new Intent(context, MainActivity.class)
            // Told apart by this: two notifications must not open the same place.
            .setData(Uri.fromParts("syna-push", tag, null))
            .setFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            .putExtra(SERVER, server)
            .putExtra(PATH, message.getString("path"));
        // Who locks the app does not want to read on the lock screen what is inside.
        Lock.start(context);
        boolean quiet = Lock.after() != Lock.NEVER;
        String body = quiet ? "" : message.optString("body");
        NotificationCompat.Builder builder = builder(context)
            .setContentTitle(quiet ? context.getString(R.string.push_quiet) : message.getString("title"))
            .setNumber(Math.min(Math.max(message.optInt("unread"), 0), MOST))
            .setGroup(server + " " + message.optString("workspace_id"))
            .setContentIntent(
                PendingIntent.getActivity(
                    context,
                    0,
                    open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
                )
            );
        if (!body.isEmpty()) {
            builder.setContentText(body).setStyle(new NotificationCompat.BigTextStyle().bigText(body));
        }
        notify(context, tag, builder);
    }

    private static NotificationCompat.Builder builder(Context context) {
        Intent open = new Intent(context, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return new NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            // On a locked phone that hides them, the system shows only that there is one.
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setContentIntent(PendingIntent.getActivity(context, 0, open, PendingIntent.FLAG_IMMUTABLE));
    }

    /** A newer one with the same tag takes the place of the one before. */
    @SuppressLint("MissingPermission")
    private static void notify(Context context, String tag, NotificationCompat.Builder builder) {
        NotificationManagerCompat manager = NotificationManagerCompat.from(context);
        if (!manager.areNotificationsEnabled()) return;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                CHANNEL,
                context.getString(R.string.push_channel),
                NotificationManager.IMPORTANCE_HIGH
            );
            context.getSystemService(NotificationManager.class).createNotificationChannel(channel);
        }
        manager.notify(tag, 0, builder.build());
    }

    /**
     * The place a tapped notification leads to; its server becomes the one in use. Says whether
     * the view on screen is of another one.
     */
    static boolean open(Intent intent) {
        String server = intent.getStringExtra(SERVER);
        String path = intent.getStringExtra(PATH);
        // From the list of recent apps the same intent comes again.
        boolean again = (intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0;
        if (server == null || path == null || again || Servers.find(server) == null) return false;
        opening = new String[] { server, path };
        Server active = Servers.active();
        if (active != null && active.id.equals(server)) return false;
        Servers.activate(server);
        return true;
    }

    /** The path to open in the page of this server, once. */
    static String take(Server server) {
        if (opening == null || server == null || !server.id.equals(opening[0])) return null;
        String path = opening[1];
        opening = null;
        return path;
    }
}
