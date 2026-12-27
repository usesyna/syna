package com.usesyna.app;

import android.annotation.SuppressLint;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.service.notification.StatusBarNotification;
import android.util.Base64;
import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;
import com.google.android.gms.tasks.Tasks;
import com.google.firebase.FirebaseApp;
import com.google.firebase.messaging.FirebaseMessaging;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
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

    private Push() {}

    /** Whether the app was built with the file of its Firebase project. */
    static boolean supported(Context context) {
        return !FirebaseApp.getApps(context).isEmpty();
    }

    /** The device for this server, with a new address when what it was made for has changed. */
    static PushDevice device(String server, String relay, String key) throws Exception {
        String token = Tasks.await(FirebaseMessaging.getInstance().getToken(), 30, TimeUnit.SECONDS);
        return device(server, relay, key, token);
    }

    static synchronized PushDevice device(String server, String relay, String key, String token) throws Exception {
        PushDevice known = PushDevice.of(server);
        if (known != null && known.isFor(relay, key, token)) return known;
        Uri url = Uri.parse(relay);
        boolean local = BuildConfig.DEBUG && "http".equals(url.getScheme()) && "localhost".equals(url.getHost());
        if (!"https".equals(url.getScheme()) && !local) throw new IllegalArgumentException("Not https");
        JSONObject asked = new JSONObject().put("platform", "fcm").put("token", token).put("server", key);
        String endpoint = Http.call(relay + "/v1/addresses", asked, null).getString("endpoint");
        PushDevice device = PushDevice.create(server, relay, key, token, endpoint);
        device.save();
        return device;
    }

    private static void put(PushDevice device, String name, Object value) {
        try {
            device.values.put(name, value);
            device.save();
        } catch (JSONException | GeneralSecurityException failed) {
            // As before: the next start of the app tries again.
        }
    }

    static synchronized void registered(String server, String id) {
        PushDevice device = PushDevice.of(server);
        if (device != null) put(device, "id", id);
    }

    /** What arrives from now on cannot be opened, whether or not the server knows. */
    static synchronized void forget(Context context, String server) {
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
        String body = message.optString("body");
        NotificationCompat.Builder builder = builder(context)
            .setContentTitle(message.getString("title"))
            .setNumber(message.optInt("unread"))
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
