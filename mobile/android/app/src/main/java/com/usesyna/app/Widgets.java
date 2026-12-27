package com.usesyna.app;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.SystemClock;
import android.text.format.DateFormat;
import android.view.View;
import android.widget.RemoteViews;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.Collection;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Supplier;

/**
 * Keeps what the widgets show up to date, for the servers they are of: when the app opens, when it
 * leaves and when a notification comes. With no widget of the things to do nothing is asked. A
 * widget only draws what is kept: it asks no server.
 */
final class Widgets {

    private static final ExecutorService ASKING = Executors.newCachedThreadPool();
    /** One at a time: the last drawn is what is there now. */
    private static final ExecutorService DRAWING = Executors.newSingleThreadExecutor();
    /** How many times what a server left was cleared: an answer asked before that is not kept. */
    private static final Map<String, Integer> turns = new HashMap<>();
    private static final Set<String> asked = new HashSet<>();
    /** Asked again in the meantime: what is under way may have read too early. */
    private static final Set<String> again = new HashSet<>();
    /** The app opens many times in a row: once in this long is enough. */
    static final long PAUSE = 30_000;
    private static final Map<String, Long> answered = new HashMap<>();
    /** The "My things today" widgets on the screen. Replaced in the tests. */
    static Supplier<int[]> onScreen = Widgets::placed;
    private static Context context;

    private Widgets() {}

    static void start(Context context) {
        Widgets.context = context;
        Lock.start(context);
        Glance.keepOnly(Servers.all());
    }

    // --- Kept

    /** The servers that a widget shows. */
    static Collection<Server> wanted() {
        Map<String, Server> servers = new HashMap<>();
        for (int widget : onScreen.get()) {
            Server server = server(context, widget);
            if (server != null) servers.put(server.id, server);
        }
        return servers.values();
    }

    private static int[] placed() {
        AppWidgetManager manager = context == null ? null : AppWidgetManager.getInstance(context);
        // A device with no home screen has none.
        return manager == null ? new int[0] : manager.getAppWidgetIds(new ComponentName(context, TodayWidget.class));
    }

    static void refresh() {
        refresh(0);
    }

    /** Not again for a server that answered less than {@code pause} ago. */
    static void refresh(long pause) {
        for (Server server : wanted()) refresh(server, pause);
    }

    /** For who has to know when it is over. */
    static void refreshAndWait() {
        Collection<Server> servers = wanted();
        for (Server server : servers) refresh(server, 0);
        synchronized (Widgets.class) {
            try {
                while (servers.stream().anyMatch((server) -> asked.contains(server.id))) Widgets.class.wait();
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            }
        }
    }

    private static synchronized void refresh(Server server, long pause) {
        Long last = answered.get(server.id);
        if (pause > 0 && last != null && SystemClock.elapsedRealtime() - last < pause) return;
        if (!asked.add(server.id)) {
            if (pause == 0) again.add(server.id);
            return;
        }
        ASKING.execute(() -> {
            do ask(server);
            while (more(server.id));
        });
    }

    private static synchronized boolean more(String server) {
        if (again.remove(server)) return true;
        asked.remove(server);
        Widgets.class.notifyAll();
        return false;
    }

    private static void ask(Server server) {
        int turn = turn(server.id);
        try {
            DeviceSession session = Servers.session(server);
            String url = server.url + "/api/v1/me/tasks/feed?limit=" + Glance.MOST;
            String token = session.token(null);
            Glance rows;
            try {
                rows = Glance.from(Http.call(url, null, token, 15_000), System.currentTimeMillis());
            } catch (Http.Refused refused) {
                if (refused.status != 401) throw refused;
                rows = Glance.from(Http.call(url, null, session.token(token), 15_000), System.currentTimeMillis());
            }
            keep(server, rows, turn);
        } catch (Http.Refused refused) {
            // The server no longer lets this person, or the app, read them.
            if ((refused.status == 401 || refused.status == 403) && turn(server.id) == turn) clear(server.id);
        } catch (Exception unreachable) {
            // What is there stays, and says how old it is.
        }
    }

    private static synchronized int turn(String server) {
        return turns.getOrDefault(server, 0);
    }

    private static synchronized void keep(Server server, Glance rows, int turn) {
        if (turn(server.id) != turn || Servers.find(server.id) == null) return;
        answered.put(server.id, SystemClock.elapsedRealtime());
        rows.keep(server.id, quiet());
        show();
    }

    /** Signed out, removed, or a session that ended. */
    static synchronized void clear(String server) {
        turns.merge(server, 1, Integer::sum);
        answered.remove(server);
        Glance.forget(server);
        show();
    }

    /** The lock of the app is on: nothing but numbers. */
    static boolean quiet() {
        return Lock.after() != Lock.NEVER;
    }

    /** With the lock on, what was kept loses its names at once. Off, they are asked again. */
    static synchronized void lockChanged() {
        if (quiet()) {
            for (Server server : Servers.all()) {
                Glance rows = Glance.read(server.id);
                if (rows != null) rows.keep(server.id, true);
            }
        }
        show();
        if (!quiet()) refresh();
    }

    // --- The server of a widget, chosen in its settings: the one in use until the person says so

    static SharedPreferences choices(Context context) {
        return context.getSharedPreferences("widgets", Context.MODE_PRIVATE);
    }

    /** None when the one chosen is no longer in the app: another would not be what was asked. */
    static Server server(Context context, int widget) {
        String chosen = choices(context).getString(String.valueOf(widget), null);
        if (chosen != null) return Servers.find(chosen);
        List<Server> all = Servers.all();
        Server active = Servers.active();
        return active != null || all.isEmpty() ? active : all.get(0);
    }

    // --- Drawn

    static void show() {
        show(null);
    }

    /** {@code done}: once they are on the screen. */
    static void show(Runnable done) {
        if (context == null) return;
        DRAWING.execute(() -> {
            try {
                AppWidgetManager manager = AppWidgetManager.getInstance(context);
                // A device with no home screen has none.
                if (manager == null) return;
                for (int id : manager.getAppWidgetIds(new ComponentName(context, CaptureWidget.class))) {
                    manager.updateAppWidget(id, both(manager, id, Widgets::capture));
                }
                int[] today = placed();
                for (int id : today) manager.updateAppWidget(id, both(manager, id, Widgets::today));
                if (today.length > 0) wake(today);
            } finally {
                if (done != null) done.run();
            }
        });
    }

    private interface Draw {
        RemoteViews draw(Server server, int width, int height);
    }

    /** Lying down and standing up a widget has another size. */
    private static RemoteViews both(AppWidgetManager manager, int widget, Draw draw) {
        Bundle size = manager.getAppWidgetOptions(widget);
        Server server = server(context, widget);
        return new RemoteViews(
            draw.draw(
                server,
                size.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH),
                size.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT)
            ),
            draw.draw(
                server,
                size.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH),
                size.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT)
            )
        );
    }

    /** At midnight, and when what is kept becomes old. It does not wake the phone for it. */
    private static void wake(int[] widgets) {
        long now = System.currentTimeMillis();
        long next = Glance.day(now).plusDays(1).atStartOfDay(ZoneId.systemDefault()).toInstant().toEpochMilli();
        for (int widget : widgets) {
            Server server = server(context, widget);
            Glance rows = server == null ? null : Glance.read(server.id);
            if (rows != null && !rows.old(now)) next = Math.min(next, rows.at + Glance.OLD);
        }
        PendingIntent show = PendingIntent.getBroadcast(
            context,
            0,
            new Intent(context, TodayWidget.class),
            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT
        );
        context.getSystemService(AlarmManager.class).set(AlarmManager.RTC, next, show);
    }

    static RemoteViews capture(Server server, int width, int height) {
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.widget_capture);
        boolean title = height >= 130;
        views.setViewVisibility(R.id.title, title ? View.VISIBLE : View.GONE);
        int[] tiles = { R.id.note, R.id.photo, R.id.voice };
        int[] names = { R.id.note_name, R.id.photo_name, R.id.voice_name };
        for (int i = 0; i < tiles.length; i++) {
            views.setViewVisibility(names[i], width >= 170 && height >= 72 ? View.VISIBLE : View.GONE);
            views.setOnClickPendingIntent(tiles[i], open(server, "/capture", Glance.STARTS.get(i)));
        }
        return views;
    }

    static RemoteViews today(Server server, int width, int height) {
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.widget_today);
        // The home screen draws over what is there: with the lock just turned on, that has names.
        views.removeAllViews(R.id.rows);
        for (int part : new int[] { R.id.rows, R.id.numbers, R.id.count, R.id.said, R.id.updated }) {
            views.setViewVisibility(part, View.GONE);
        }
        views.setOnClickPendingIntent(android.R.id.background, open(server, "/", null));
        Glance kept = server == null ? null : Glance.read(server.id);
        if (kept == null) {
            say(views, server == null ? R.string.widget_sign_in : R.string.widget_update);
            return views;
        }
        long now = System.currentTimeMillis();
        LocalDate today = Glance.day(now);
        List<Glance.Row> due = kept.due(now);
        String more = due.size() >= Glance.MOST ? "+" : "";
        if (kept.old(now)) {
            views.setViewVisibility(R.id.updated, View.VISIBLE);
            Date at = new Date(kept.at);
            String when = Glance.day(kept.at).equals(today) ? DateFormat.getTimeFormat(context).format(at) : date(Glance.day(kept.at));
            views.setTextViewText(R.id.updated, context.getString(R.string.widget_updated, when));
        }
        if (due.isEmpty()) {
            say(views, R.string.widget_none);
        } else if (quiet()) {
            int late = (int) due.stream().filter((row) -> row.day.isBefore(today)).count();
            views.setViewVisibility(R.id.numbers, View.VISIBLE);
            views.setTextViewText(R.id.today_number, due.size() - late + more);
            views.setTextViewText(R.id.late_number, late + more);
            views.setViewVisibility(R.id.late, late > 0 ? View.VISIBLE : View.GONE);
        } else {
            views.setViewVisibility(R.id.count, View.VISIBLE);
            views.setTextViewText(R.id.count, due.size() + more);
            views.setContentDescription(R.id.count, context.getString(R.string.widget_total, due.size()));
            list(views, server, due, today, width, height - (kept.old(now) ? 20 : 0));
        }
        return views;
    }

    private static void say(RemoteViews views, int words) {
        views.setViewVisibility(R.id.said, View.VISIBLE);
        views.setTextViewText(R.id.said, context.getString(words));
    }

    /** As many rows as there is room for. A narrow widget has the day under the name. */
    private static void list(RemoteViews views, Server server, List<Glance.Row> due, LocalDate today, int width, int height) {
        float text = context.getResources().getConfiguration().fontScale;
        boolean narrow = width < 200;
        // With room for them, the names of the projects.
        boolean projects = !narrow && height >= 280;
        float each = 13 + (narrow || projects ? 36 : 20) * text;
        int room = Math.max(1, (int) ((height - 30 - 24 * text) / each));
        views.setViewVisibility(R.id.rows, View.VISIBLE);
        for (Glance.Row row : due.subList(0, Math.min(room, due.size()))) {
            // Kept before the lock was turned off: only its day is known.
            if (row.id == null) continue;
            RemoteViews line = new RemoteViews(context.getPackageName(), narrow ? R.layout.widget_row_narrow : R.layout.widget_row);
            line.setTextViewText(R.id.name, row.title.isEmpty() ? context.getString(R.string.widget_untitled) : row.title);
            if (projects) {
                line.setViewVisibility(R.id.project, View.VISIBLE);
                line.setTextViewText(R.id.project, row.project);
            }
            boolean late = row.day.isBefore(today);
            line.setViewVisibility(R.id.late, late ? View.VISIBLE : View.GONE);
            line.setViewVisibility(R.id.today, late ? View.GONE : View.VISIBLE);
            if (late) {
                line.setTextViewText(R.id.late, date(row.day));
                line.setContentDescription(R.id.late, context.getString(R.string.widget_late_since, date(row.day)));
            }
            line.setOnClickPendingIntent(R.id.row, open(server, "/pages/" + Uri.encode(row.id), null));
            views.addView(R.id.rows, line);
        }
    }

    private static String date(LocalDate day) {
        Locale locale = context.getResources().getConfiguration().getLocales().get(0);
        String shape = DateFormat.getBestDateTimePattern(locale, "dMMM");
        return day.format(java.time.format.DateTimeFormatter.ofPattern(shape, locale));
    }

    /** The app, by the same way as any other link to it. */
    private static PendingIntent open(Server server, String path, String start) {
        Intent open = new Intent(context, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (server == null) open.setAction(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        else open.setAction(Intent.ACTION_VIEW).setData(Glance.link(server, path, start, Glance.key()));
        return PendingIntent.getActivity(context, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
}
