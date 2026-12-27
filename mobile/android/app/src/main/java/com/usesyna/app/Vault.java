package com.usesyna.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.List;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * The refresh token of each server, the keys of its notifications and the key of {@link Waiting},
 * encrypted with a key that never leaves the keystore of the device. The web side has no way to
 * ask for one.
 */
final class Vault {

    private static final String KEY = "refresh";
    private static final String CIPHER = "AES/GCM/NoPadding";
    private static SharedPreferences saved;

    private Vault() {}

    static void start(Context context) {
        saved = context.getSharedPreferences("vault", Context.MODE_PRIVATE);
    }

    /** The names of what is kept that start like this. */
    static synchronized List<String> accounts(String start) {
        List<String> found = new ArrayList<>();
        for (String account : saved.getAll().keySet()) if (account.startsWith(start)) found.add(account);
        return found;
    }

    static synchronized String read(String account) {
        String value = saved.getString(account, null);
        if (value == null) return null;
        try {
            String[] parts = value.split(":");
            Cipher cipher = Cipher.getInstance(CIPHER);
            cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, bytes(parts[0])));
            cipher.updateAAD(account.getBytes(StandardCharsets.UTF_8));
            return new String(cipher.doFinal(bytes(parts[1])), StandardCharsets.UTF_8);
        } catch (Exception unreadable) {
            // The key is gone, as after moving to another phone: the person signs in again.
            return null;
        }
    }

    static synchronized void write(String value, String account) throws GeneralSecurityException {
        try {
            Cipher cipher = Cipher.getInstance(CIPHER);
            cipher.init(Cipher.ENCRYPT_MODE, key());
            cipher.updateAAD(account.getBytes(StandardCharsets.UTF_8));
            String text = text(cipher.doFinal(value.getBytes(StandardCharsets.UTF_8)));
            if (!saved.edit().putString(account, text(cipher.getIV()) + ":" + text).commit()) {
                throw new GeneralSecurityException("Not saved");
            }
        } catch (java.io.IOException failed) {
            throw new GeneralSecurityException(failed);
        }
    }

    static synchronized void delete(String account) {
        saved.edit().remove(account).commit();
    }

    private static SecretKey key() throws GeneralSecurityException, java.io.IOException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey) store.getKey(KEY, null);
        if (key != null) return key;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(
            new KeyGenParameterSpec.Builder(KEY, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build()
        );
        return generator.generateKey();
    }

    private static String text(byte[] bytes) {
        return Base64.encodeToString(bytes, Base64.NO_WRAP);
    }

    private static byte[] bytes(String text) {
        return Base64.decode(text, Base64.NO_WRAP);
    }
}
