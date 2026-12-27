package com.usesyna.app;

import android.content.Context;
import android.util.Base64;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.LongSupplier;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * What a person opened on a server, kept to be read again without a network. Each server has a key
 * of its own, that {@link Vault} keeps, and a folder that no backup takes: without the key the
 * folder says nothing, so erasing begins with the key and is over even if the app is stopped there.
 *
 * <p>What was kept is what the server let the person read then. Whenever the server is reached
 * again after it was not, a new round begins ({@link #challenge}), and what belongs to an earlier
 * one is not shown until the server gives it again: that is the only way to know it may still be
 * read. So without a network one finds what was confirmed in the last round. What the server
 * refuses meanwhile is forgotten at once.
 */
final class Offline {

    /** Why there is nothing to show: {@code nothing}, {@code expired} or {@code locked}. */
    static final class Missing extends Exception {

        Missing(String why) {
            super(why);
        }
    }

    static final class Entry {

        final String address;
        final String type;
        final long at;
        final int round;
        byte[] body;

        private Entry(JSONObject said) throws JSONException {
            address = said.getString("address");
            type = said.getString("type");
            at = said.getLong("at");
            round = said.getInt("round");
        }
    }

    static final int MOST = 300;
    static final long MOST_BYTES = 200L << 20;
    static final int LARGEST = 10 << 20;
    static final long LONGEST = 7 * 86_400_000L;
    /** How long a round lasts at most: then all is asked again, also if the server never went away. */
    static final long ROUND = 86_400_000L;
    /** How many of the last ones are confirmed without being opened. */
    static final int RECENT = 50;
    private static final long PAUSE = 600_000;
    private static final int NONCE = 12;
    private static final int SEAL = 16;
    private static final String STATE = "state";

    static LongSupplier clock = System::currentTimeMillis;
    private static File folder;

    private Offline() {}

    static void start(Context context) {
        folder = new File(context.getNoBackupFilesDir(), "offline");
    }

    // --- Whether anything is kept

    /**
     * Nothing is kept until the server says it may be, by the setting of its administrator. Said
     * again in a round of its own, it is the only thing that makes the days start again: what the
     * widgets or the notifications ask of the server says nothing of what is kept.
     */
    static void allow(boolean on, String server) throws Exception {
        // The lock of the servers first, as whoever removes one.
        synchronized (Servers.class) {
            synchronized (Offline.class) {
                if (!on) {
                    erase(server);
                    return;
                }
                if (Servers.find(server) == null || DeviceSession.isShut(server)) throw new Missing("nothing");
                JSONObject state = state(server);
                long now = clock.getAsLong();
                if (state != null && now - state.getLong("reached") <= LONGEST) {
                    // `asking`: a round began, and the server has not said since that this may be kept.
                    boolean asking = state.optBoolean("asking");
                    if (!asking && Math.abs(now - state.getLong("reached")) <= ROUND) return;
                    if (!asking) state.put("round", state.getInt("round") + 1);
                    write(state.put("asking", false).put("reached", now).put("seen", now), server);
                    return;
                }
                erase(server);
                if (!home(server).mkdirs()) throw new IOException("No room");
                byte[] key = new byte[32];
                new SecureRandom().nextBytes(key);
                Vault.write(Base64.encodeToString(key, Base64.NO_WRAP), account(server));
                write(new JSONObject().put("reached", now).put("seen", now).put("round", 0), server);
            }
        }
    }

    /** The key goes first: from then on what is left on the disk cannot be read. */
    static synchronized void erase(String server) {
        Vault.delete(account(server));
        delete(home(server));
    }

    /** What is left of servers that are gone, and what is too old, also if nobody opens it. */
    static synchronized void clean(List<Server> servers) {
        File[] places = folder.listFiles();
        if (places == null) return;
        for (File place : places) {
            String id = place.getName();
            if (servers.stream().noneMatch((server) -> server.id.equals(id)) || DeviceSession.isShut(id)) {
                erase(id);
                continue;
            }
            try {
                current(id);
            } catch (Exception nothingToRead) {
                // What was too old is gone.
            }
        }
    }

    // --- The server

    /** The server is back after it could not be reached: what is kept waits to be confirmed. */
    static synchronized void challenge(String server) throws Exception {
        JSONObject state = state(server);
        if (state == null) return;
        try {
            write(state.put("asking", true).put("round", state.getInt("round") + 1), server);
        } catch (Exception notClosed) {
            // What cannot be closed goes.
            erase(server);
            throw notClosed;
        }
    }

    /** Fails with {@code expired} once what was read may no longer be, also where it is on screen. */
    static synchronized void left(String server) throws Exception {
        current(server);
    }

    // --- Keeping and reading

    static synchronized void save(byte[] data, String type, String address, String server) throws Exception {
        if (data.length > LARGEST) {
            forget(address, server);
            return;
        }
        JSONObject state = state(server);
        SecretKeySpec key = key(server);
        if (state == null || key == null) return;
        String name = name(address, key);
        JSONObject entry = new JSONObject()
            .put("address", address)
            .put("type", type)
            .put("at", clock.getAsLong())
            .put("round", state.getInt("round"));
        byte[] head = seal(key, entry.toString().getBytes(StandardCharsets.UTF_8), name + "/head");
        byte[] body = seal(key, data, name + "/body");
        byte[] length = ByteBuffer.allocate(4).putInt(head.length).array();
        place(new File(home(server), name), length, head, body);
        trim(server);
    }

    static Entry read(String address, String server) throws Exception {
        if (Lock.locked()) throw new Missing("locked");
        synchronized (Offline.class) {
            JSONObject state = current(server);
            SecretKeySpec key = key(server);
            if (key == null) throw new Missing("nothing");
            File place = new File(home(server), name(address, key));
            Entry entry = entry(place, key, true);
            if (entry == null || entry.round != state.getInt("round")) throw new Missing("nothing");
            // Read again, it is among the last to go.
            place.setLastModified(clock.getAsLong());
            return entry;
        }
    }

    static synchronized void forget(String address, String server) throws GeneralSecurityException {
        SecretKeySpec key = key(server);
        if (key != null) new File(home(server), name(address, key)).delete();
    }

    /** The next of the last ones that the server has not confirmed since it is back. */
    static synchronized String unconfirmed(String server) throws Exception {
        JSONObject state = current(server);
        SecretKeySpec key = key(server);
        List<File> entries = entries(server);
        for (File place : entries.subList(0, Math.min(RECENT, entries.size()))) {
            Entry entry = entry(place, key, false);
            if (entry != null && entry.round != state.getInt("round")) return entry.address;
        }
        return null;
    }

    // --- On the disk

    /** What holds now, or why nothing may be read. */
    private static JSONObject current(String server) throws Exception {
        if (!new File(home(server), STATE).exists()) throw new Missing("nothing");
        JSONObject state = state(server);
        if (state == null) throw new Missing("expired");
        long now = clock.getAsLong();
        if (now - state.getLong("reached") > LONGEST) {
            // The state stays, without its key: it still says why.
            Vault.delete(account(server));
            for (File place : entries(server)) place.delete();
            throw new Missing("expired");
        }
        // A clock set back does not give more days.
        long since = now - state.getLong("seen");
        if (since < -PAUSE / 2) throw new Missing("expired");
        if (since > PAUSE) write(state.put("seen", now), server);
        return state;
    }

    private static JSONObject state(String server) {
        try {
            SecretKeySpec key = key(server);
            if (key == null) return null;
            byte[] sealed = Files.readAllBytes(new File(home(server), STATE).toPath());
            return new JSONObject(new String(open(key, sealed, STATE), StandardCharsets.UTF_8));
        } catch (Exception unreadable) {
            return null;
        }
    }

    private static void write(JSONObject state, String server) throws Exception {
        SecretKeySpec key = key(server);
        if (key == null) throw new Missing("nothing");
        byte[] sealed = seal(key, state.toString().getBytes(StandardCharsets.UTF_8), STATE);
        place(new File(home(server), STATE), sealed);
    }

    /** All of it or nothing: what was there stays until this is whole. */
    private static void place(File place, byte[]... parts) throws IOException {
        File started = new File(place.getParentFile(), "." + place.getName());
        try (FileOutputStream out = new FileOutputStream(started)) {
            for (byte[] part : parts) out.write(part);
        }
        if (!started.renameTo(place)) throw new IOException("Not kept");
    }

    private static Entry entry(File place, SecretKeySpec key, boolean whole) {
        try (DataInputStream in = new DataInputStream(new FileInputStream(place))) {
            byte[] head = new byte[in.readInt()];
            in.readFully(head);
            String name = place.getName();
            Entry entry = new Entry(new JSONObject(new String(open(key, head, name + "/head"), StandardCharsets.UTF_8)));
            if (whole) entry.body = open(key, all(in), name + "/body");
            return entry;
        } catch (Exception unreadable) {
            return null;
        }
    }

    static byte[] all(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] block = new byte[1 << 16];
        for (int n; (n = in.read(block)) > 0; ) out.write(block, 0, n);
        return out.toByteArray();
    }

    /** The oldest go first. */
    private static void trim(String server) {
        long bytes = 0;
        List<File> entries = entries(server);
        for (int i = 0; i < entries.size(); i++) {
            bytes += entries.get(i).length();
            if (i >= MOST || bytes > MOST_BYTES) entries.get(i).delete();
        }
    }

    /** The last ones kept or read come first. */
    private static List<File> entries(String server) {
        File[] files = home(server).listFiles((file) -> file.getName().length() == 64);
        if (files == null) return new ArrayList<>();
        // Read once: a date that changes while they are put in order would break it.
        Map<File, Long> dates = new HashMap<>();
        for (File file : files) dates.put(file, file.lastModified());
        List<File> entries = new ArrayList<>(Arrays.asList(files));
        entries.sort((a, b) -> Long.compare(dates.get(b), dates.get(a)));
        return entries;
    }

    private static File home(String server) {
        return new File(folder, server);
    }

    private static String account(String server) {
        return "offline." + server;
    }

    private static void delete(File file) {
        File[] inside = file.listFiles();
        if (inside != null) for (File one : inside) delete(one);
        file.delete();
    }

    // --- The key

    private static SecretKeySpec key(String server) {
        String saved = Vault.read(account(server));
        return saved == null ? null : new SecretKeySpec(Base64.decode(saved, Base64.NO_WRAP), "AES");
    }

    /** The names say nothing of what was opened either. */
    private static String name(String address, SecretKeySpec key) throws GeneralSecurityException {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(key);
        StringBuilder name = new StringBuilder();
        for (byte one : mac.doFinal(address.getBytes(StandardCharsets.UTF_8))) name.append(String.format("%02x", one));
        return name.toString();
    }

    /** {@code mark} ties it to its place: moved elsewhere, it no longer opens. */
    private static byte[] seal(SecretKeySpec key, byte[] data, String mark) throws GeneralSecurityException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key);
        cipher.updateAAD(mark.getBytes(StandardCharsets.UTF_8));
        byte[] sealed = cipher.doFinal(data);
        return ByteBuffer.allocate(NONCE + sealed.length).put(cipher.getIV()).put(sealed).array();
    }

    private static byte[] open(SecretKeySpec key, byte[] sealed, String mark) throws GeneralSecurityException {
        if (sealed.length < NONCE + SEAL) throw new GeneralSecurityException("Cut");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(SEAL * 8, sealed, 0, NONCE));
        cipher.updateAAD(mark.getBytes(StandardCharsets.UTF_8));
        return cipher.doFinal(sealed, NONCE, sealed.length - NONCE);
    }
}
