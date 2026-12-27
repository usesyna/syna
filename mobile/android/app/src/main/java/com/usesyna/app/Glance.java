package com.usesyna.app;

import android.net.Uri;
import java.security.GeneralSecurityException;
import java.time.Instant;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * What the widgets show, kept in {@link Vault}: for each server the rows assigned to the person
 * that have a day, and with the lock of the app on only the days.
 */
final class Glance {

    /** The largest page of the server. With as many as this there may be more. */
    static final int MOST = 100;
    /** Rows further away than this wait for the next time the app is opened. */
    static final int AHEAD = 7;
    /** After this a widget says when it was updated. */
    static final long OLD = 3 * 3600_000L;
    /** What a widget may begin. */
    static final List<String> STARTS = List.of("note", "photo", "voice");

    private static final String ROWS = "glance:";
    private static final String KEY = "widgets-key";

    static final class Row {

        final LocalDate day;
        /** The names are null with the lock on. */
        final String id;
        final String title;
        final String project;

        Row(LocalDate day, String id, String title, String project) {
            this.day = day;
            this.id = id;
            this.title = title;
            this.project = project;
        }
    }

    /** When they were read, the oldest first. */
    final long at;
    final List<Row> rows;

    Glance(long at, List<Row> rows) {
        this.at = at;
        this.rows = rows;
    }

    // --- Kept

    static Glance read(String server) {
        String text = Vault.read(ROWS + server);
        if (text == null) return null;
        try {
            JSONObject all = new JSONObject(text);
            JSONArray list = all.getJSONArray("rows");
            List<Row> rows = new ArrayList<>();
            for (int i = 0; i < list.length(); i++) {
                JSONObject row = list.getJSONObject(i);
                rows.add(
                    new Row(
                        LocalDate.parse(row.getString("day")),
                        row.optString("id", null),
                        row.optString("title", null),
                        row.optString("project", null)
                    )
                );
            }
            return new Glance(all.getLong("at"), rows);
        } catch (JSONException unreadable) {
            return null;
        }
    }

    /** What cannot be written is deleted: the one before may say more than it should. */
    boolean keep(String server, boolean quiet) {
        try {
            JSONArray list = new JSONArray();
            for (Row row : rows) {
                JSONObject one = new JSONObject().put("day", row.day.toString());
                if (!quiet) one.put("id", row.id).put("title", row.title).put("project", row.project);
                list.put(one);
            }
            Vault.write(new JSONObject().put("at", at).put("rows", list).toString(), ROWS + server);
            return true;
        } catch (GeneralSecurityException | JSONException failed) {
            forget(server);
            return false;
        }
    }

    static void forget(String server) {
        Vault.delete(ROWS + server);
    }

    static void keepOnly(List<Server> servers) {
        for (String account : Vault.accounts(ROWS)) {
            String id = account.substring(ROWS.length());
            if (servers.stream().noneMatch((server) -> server.id.equals(id))) forget(id);
        }
    }

    // --- Read from the server

    static Glance from(JSONObject feed, long now) throws JSONException {
        LocalDate last = day(now).plusDays(AHEAD);
        JSONArray tasks = feed.getJSONArray("tasks");
        List<Row> rows = new ArrayList<>();
        for (int i = 0; i < tasks.length(); i++) {
            JSONObject task = tasks.getJSONObject(i);
            LocalDate day = task.isNull("due") ? null : day(task.getString("due"));
            if (day == null || day.isAfter(last)) continue;
            rows.add(new Row(day, task.getString("id"), task.getString("title"), task.getString("project_name")));
        }
        return new Glance(now, rows);
    }

    static LocalDate day(long at) {
        return Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault()).toLocalDate();
    }

    /** The day of a date of the server: one with a time is an instant, seen from here. */
    static LocalDate day(String due) {
        try {
            return OffsetDateTime.parse(due).atZoneSameInstant(ZoneId.systemDefault()).toLocalDate();
        } catch (DateTimeParseException noInstant) {
            try {
                return LocalDate.parse(due.substring(0, Math.min(10, due.length())));
            } catch (DateTimeParseException unknown) {
                return null;
            }
        }
    }

    // --- What is shown

    /** Those due by the day of {@code now}: the days pass also when the app is not opened. */
    List<Row> due(long now) {
        LocalDate today = day(now);
        List<Row> due = new ArrayList<>();
        for (Row row : rows) if (!row.day.isAfter(today)) due.add(row);
        return due;
    }

    boolean old(long now) {
        return now - at >= OLD;
    }

    // --- Links

    /** What tells a link of a widget from one of a page or of another app. */
    static synchronized String key() {
        String key = Vault.read(KEY);
        if (key != null) return key;
        key = UUID.randomUUID().toString();
        try {
            Vault.write(key, KEY);
        } catch (GeneralSecurityException notKept) {
            // The links of the widgets are then like any other.
        }
        return key;
    }

    /**
     * A link of a widget: the ordinary one of the app, with which of the servers it is for and what
     * to begin. {@link Links} listens to those two only with the key.
     */
    static Uri link(Server server, String path, String start, String key) {
        Uri.Builder link = new Uri.Builder()
            .scheme(SignIn.SCHEME)
            .authority(Links.HOST)
            .appendQueryParameter("url", server.url + path)
            .appendQueryParameter("server", server.id)
            .appendQueryParameter("key", key);
        if (start != null) link.appendQueryParameter("start", start);
        return link.build();
    }
}
