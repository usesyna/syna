package com.usesyna.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Base64;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * What was shared to Syna and is still on this phone, waiting for the app to send it. Every piece
 * is encrypted with a key that {@link Vault} keeps, and goes with its server when that is removed.
 */
final class Waiting {

    /** A file to keep. The other app lends it only for a while: it is read once, piece by piece. */
    interface Source {
        String name();

        String type();

        InputStream open() throws IOException;
    }

    static final class TooLarge extends IOException {

        final String name;

        TooLarge(String name) {
            super("Too large");
            this.name = name;
        }
    }

    static final class TooMuch extends IOException {}

    /** The server was taken out of the app in the meantime. */
    static final class Gone extends IOException {}

    static final int PIECE = 1 << 20;
    /** The files of one capture: CAPTURE_FILES and CAPTURE_TOTAL_MB of the server. */
    static final int MOST = 10;
    private static final int TOTAL_MAX = 100 << 20;
    private static final long LONGEST = 30 * 86_400_000L;
    private static final int NONCE = 12;
    private static final int SEAL = 16;
    private static final int USUAL_MAX = 25 << 20;
    private static final String KEY = "waiting";

    private static File folder;
    private static SharedPreferences limits;

    private Waiting() {}

    static void start(Context context) {
        folder = new File(context.getFilesDir(), "waiting");
        limits = context.getSharedPreferences("waiting", Context.MODE_PRIVATE);
    }

    // --- The servers

    /** The largest file a server takes, once the app has asked it. */
    static int maxBytes(String server) {
        return limits.getInt(server, USUAL_MAX);
    }

    static void setMaxBytes(String server, int bytes) {
        limits.edit().putInt(server, bytes).apply();
    }

    static int totalMax(String server) {
        return Math.max(TOTAL_MAX, maxBytes(server));
    }

    /** Everything that waits for a server that is no longer here goes. */
    static void keepOnly(List<Server> servers) {
        File[] places = folder.listFiles();
        if (places == null) return;
        for (File place : places) {
            if (servers.stream().noneMatch((server) -> server.id.equals(place.getName()))) delete(place);
        }
    }

    /** Called holding the lock of {@link Servers}, as {@link #publish}. */
    static void removeServer(String server) {
        delete(new File(folder, server));
        limits.edit().remove(server).apply();
    }

    /** What waited too long for a person who was signed out. */
    static void dropOld(String server) {
        File[] places = new File(folder, server).listFiles();
        if (places == null) return;
        for (File place : places) {
            if (place.lastModified() < System.currentTimeMillis() - LONGEST) delete(place);
        }
    }

    static boolean has(String server, String id) {
        return home(server, id).exists();
    }

    // --- Writing

    /** Keeps a thing with its files, all of it or nothing. {@code said}: url, title, text, note, more. */
    static void add(String id, JSONObject said, List<Source> files, String server) throws Exception {
        SecretKeySpec key = key(true);
        // Hidden until it is whole: the app may look at any moment.
        File started = new File(new File(folder, server), "." + id);
        delete(started);
        if (!started.mkdirs()) throw new IOException("No room");
        try {
            JSONArray list = new JSONArray();
            long total = 0;
            for (int i = 0; i < files.size(); i++) {
                Source file = files.get(i);
                long size = seal(file, new File(started, String.valueOf(i)), key, id, i, maxBytes(server));
                total += size;
                if (total > totalMax(server)) throw new TooMuch();
                list.put(new JSONObject().put("name", file.name()).put("type", file.type()).put("size", size));
            }
            long now = System.currentTimeMillis(), at = Math.min(now, said.optLong("at", now));
            JSONObject item = new JSONObject(said.toString()).put("files", list).put("at", at);
            try (OutputStream out = new FileOutputStream(new File(started, "item"))) {
                byte[] text = item.toString().getBytes(StandardCharsets.UTF_8);
                out.write(seal(key, text, text.length, id, -1, 0));
            }
            // Its days count from when it was written.
            started.setLastModified(at);
            publish(started, server, id);
        } catch (Exception failed) {
            delete(started);
            synchronized (Servers.class) {
                if (Servers.find(server) != null) throw failed;
                delete(new File(folder, server));
                throw new Gone();
            }
        }
    }

    /** The server is there until the end, or nothing of this stays. */
    private static void publish(File started, String server, String id) throws IOException {
        synchronized (Servers.class) {
            if (Servers.find(server) == null) throw new Gone();
            if (!started.renameTo(home(server, id))) throw new IOException("Not kept");
        }
    }

    private static long seal(Source file, File place, SecretKeySpec key, String id, int number, int max)
        throws IOException, GeneralSecurityException {
        byte[] block = new byte[PIECE];
        long size = 0;
        try (InputStream in = file.open(); OutputStream out = new FileOutputStream(place)) {
            if (in == null) throw new FileNotFoundException(file.name());
            for (int piece = 0; ; piece++) {
                int length = fill(in, block);
                size += length;
                if (size > max) throw new TooLarge(file.name());
                if (length > 0) out.write(seal(key, block, length, id, number, piece));
                if (length < PIECE) return size;
            }
        }
    }

    /** Reads until the block is full or there is no more. */
    private static int fill(InputStream in, byte[] block) throws IOException {
        int length = 0;
        for (int n; length < block.length && (n = in.read(block, length, block.length - length)) > 0; ) length += n;
        return length;
    }

    private static byte[] seal(SecretKeySpec key, byte[] data, int length, String id, int file, int piece)
        throws GeneralSecurityException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key);
        cipher.updateAAD(mark(id, file, piece));
        byte[] sealed = cipher.doFinal(data, 0, length);
        byte[] nonce = cipher.getIV();
        byte[] all = Arrays.copyOf(nonce, NONCE + sealed.length);
        System.arraycopy(sealed, 0, all, NONCE, sealed.length);
        return all;
    }

    // --- Reading

    /** What waits for a server, the oldest first. What cannot be read any more is let go. */
    static List<JSONObject> items(String server) throws Exception {
        List<JSONObject> items = new ArrayList<>();
        File[] places = new File(folder, server).listFiles();
        if (places == null) return items;
        SecretKeySpec key = key(false);
        for (File place : places) {
            String id = place.getName();
            if (id.startsWith(".")) {
                // One that was never finished, unless it is being written right now.
                if (place.lastModified() < System.currentTimeMillis() - 3_600_000) delete(place);
                continue;
            }
            // Without the key nothing can be read now: it is not a reason to lose anything.
            if (key == null) continue;
            try (InputStream in = new FileInputStream(new File(place, "item"))) {
                byte[] text = open(key, all(in), id, -1, 0);
                items.add(new JSONObject(new String(text, StandardCharsets.UTF_8)).put("id", id));
            } catch (GeneralSecurityException | JSONException | FileNotFoundException unreadable) {
                delete(place);
            }
        }
        items.sort((a, b) -> Long.compare(a.optLong("at"), b.optLong("at")));
        return items;
    }

    /** One piece of a file of an item: all of them have {@link #PIECE} bytes, but the last. */
    static byte[] read(String server, String id, int number, int piece) throws Exception {
        try (RandomAccessFile file = new RandomAccessFile(new File(home(server, id), String.valueOf(number)), "r")) {
            long start = (long) piece * (NONCE + PIECE + SEAL);
            long left = file.length() - start;
            if (left <= 0) return new byte[0];
            byte[] sealed = new byte[(int) Math.min(left, NONCE + PIECE + SEAL)];
            file.seek(start);
            file.readFully(sealed);
            return open(key(true), sealed, id, number, piece);
        }
    }

    private static byte[] open(SecretKeySpec key, byte[] sealed, String id, int file, int piece)
        throws GeneralSecurityException {
        if (sealed.length < NONCE + SEAL) throw new GeneralSecurityException("Cut");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(SEAL * 8, sealed, 0, NONCE));
        cipher.updateAAD(mark(id, file, piece));
        return cipher.doFinal(sealed, NONCE, sealed.length - NONCE);
    }

    private static byte[] all(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] block = new byte[8192];
        for (int n; (n = in.read(block)) > 0; ) out.write(block, 0, n);
        return out.toByteArray();
    }

    /** Out of the list in one step, then deleted. Fails when it is still there. */
    static void forget(String server, String id) throws IOException {
        File place = home(server, id);
        File gone = new File(place.getParentFile(), "." + place.getName());
        delete(gone);
        if (!place.renameTo(gone) && place.exists()) throw new IOException("Still there");
        delete(gone);
    }

    /** Only the name of an item, never a way out of its folder. */
    private static File home(String server, String id) {
        return new File(new File(folder, server), UUID.fromString(id).toString());
    }

    private static void delete(File file) {
        File[] inside = file.listFiles();
        if (inside != null) for (File one : inside) delete(one);
        file.delete();
    }

    /** Ties a piece to its place: moved elsewhere, it no longer opens. */
    private static byte[] mark(String id, int file, int piece) {
        return (id + "/" + file + "/" + piece).getBytes(StandardCharsets.UTF_8);
    }

    private static synchronized SecretKeySpec key(boolean make) throws GeneralSecurityException {
        String saved = Vault.read(KEY);
        if (saved == null) {
            if (!make) return null;
            byte[] bytes = new byte[32];
            new SecureRandom().nextBytes(bytes);
            saved = Base64.encodeToString(bytes, Base64.NO_WRAP);
            Vault.write(saved, KEY);
        }
        return new SecretKeySpec(Base64.decode(saved, Base64.NO_WRAP), "AES");
    }
}
