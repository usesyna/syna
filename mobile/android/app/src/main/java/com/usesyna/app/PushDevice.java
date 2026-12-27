package com.usesyna.app;

import android.util.Base64;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.AlgorithmParameters;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PublicKey;
import java.security.SecureRandom;
import java.security.interfaces.ECPrivateKey;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPrivateKeySpec;
import java.security.spec.ECPublicKeySpec;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import javax.crypto.Cipher;
import javax.crypto.KeyAgreement;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * This device as one server knows it for notifications. It has keys of its own for each server:
 * what opens a packet says which server wrote it. Kept in {@link Vault}.
 */
final class PushDevice {

    private static final String PLACE = "push:";

    /** The id of the server in {@link Servers}. */
    final String server;
    /**
     * {@code relay}, {@code serverKey} and {@code token} (the name Google knows this device by)
     * are what {@code endpoint} was made for: when one changes, another address is needed.
     */
    final JSONObject values;

    private PushDevice(String server, JSONObject values) {
        this.server = server;
        this.values = values;
    }

    static PushDevice create(String server, String relay, String serverKey, String token, String endpoint)
        throws GeneralSecurityException, JSONException {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
        generator.initialize(new ECGenParameterSpec("secp256r1"));
        KeyPair pair = generator.generateKeyPair();
        byte[] secret = new byte[16];
        new SecureRandom().nextBytes(secret);
        JSONObject values = new JSONObject()
            .put("relay", relay)
            .put("serverKey", serverKey)
            .put("token", token)
            .put("endpoint", endpoint)
            // The address ends if nobody renews it.
            .put("made", System.currentTimeMillis())
            .put("private", text(fixed(((ECPrivateKey) pair.getPrivate()).getS())))
            .put("public", text(point(((ECPublicKey) pair.getPublic()).getW())))
            .put("secret", text(secret));
        return new PushDevice(server, values);
    }

    static PushDevice of(String server) {
        String saved = Vault.read(PLACE + server);
        try {
            return saved == null ? null : new PushDevice(server, new JSONObject(saved));
        } catch (JSONException unreadable) {
            return null;
        }
    }

    static List<PushDevice> all() {
        List<PushDevice> all = new ArrayList<>();
        for (String place : Vault.accounts(PLACE)) {
            PushDevice device = of(place.substring(PLACE.length()));
            if (device != null) all.add(device);
        }
        return all;
    }

    void save() throws GeneralSecurityException {
        Vault.write(values.toString(), PLACE + server);
    }

    static void delete(String server) {
        Vault.delete(PLACE + server);
    }

    boolean isFor(String relay, String serverKey, String token) {
        return (
            relay.equals(values.optString("relay")) &&
            serverKey.equals(values.optString("serverKey")) &&
            token.equals(values.optString("token"))
        );
    }

    /** What the server calls it, once it has it. */
    String id() {
        return values.isNull("id") ? null : values.optString("id", null);
    }

    /** A message encrypted for this device (RFC 8291, one record of the aes128gcm of RFC 8188). */
    byte[] open(byte[] packet) throws GeneralSecurityException {
        // 16 bytes of salt, 4 of record size, the length of the key of the sender, and the key.
        if (packet.length <= 86 + 16 || packet[20] != 65 || packet[21] != 4) {
            throw new GeneralSecurityException("Not a packet");
        }
        byte[] salt = Arrays.copyOf(packet, 16);
        byte[] sender = Arrays.copyOfRange(packet, 21, 86);
        AlgorithmParameters parameters = AlgorithmParameters.getInstance("EC");
        parameters.init(new ECGenParameterSpec("secp256r1"));
        ECParameterSpec curve = parameters.getParameterSpec(ECParameterSpec.class);
        KeyFactory keys = KeyFactory.getInstance("EC");
        ECPoint point = new ECPoint(
            new BigInteger(1, Arrays.copyOfRange(sender, 1, 33)),
            new BigInteger(1, Arrays.copyOfRange(sender, 33, 65))
        );
        PublicKey other = keys.generatePublic(new ECPublicKeySpec(point, curve));
        KeyAgreement agreement = KeyAgreement.getInstance("ECDH");
        agreement.init(keys.generatePrivate(new ECPrivateKeySpec(new BigInteger(1, bytes("private")), curve)));
        agreement.doPhase(other, true);
        byte[] info = join("WebPush: info\0".getBytes(StandardCharsets.UTF_8), bytes("public"), sender);
        byte[] input = derive(bytes("secret"), agreement.generateSecret(), info, 32);
        byte[] key = derive(salt, input, "Content-Encoding: aes128gcm\0".getBytes(StandardCharsets.UTF_8), 16);
        byte[] nonce = derive(salt, input, "Content-Encoding: nonce\0".getBytes(StandardCharsets.UTF_8), 12);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce));
        byte[] text = cipher.doFinal(packet, 86, packet.length - 86);
        // The text ends with a 2, and zeros may follow.
        int end = text.length - 1;
        while (end >= 0 && text[end] == 0) end--;
        if (end < 0 || text[end] != 2) throw new GeneralSecurityException("Not a packet");
        return Arrays.copyOf(text, end);
    }

    /** HKDF with SHA-256 (RFC 5869), with the one block that is needed here. */
    private static byte[] derive(byte[] salt, byte[] input, byte[] info, int length) throws GeneralSecurityException {
        return Arrays.copyOf(hmac(hmac(salt, input), join(info, new byte[] { 1 })), length);
    }

    private static byte[] hmac(byte[] key, byte[] data) throws GeneralSecurityException {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key, "HmacSHA256"));
        return mac.doFinal(data);
    }

    static byte[] join(byte[]... parts) {
        int length = 0;
        for (byte[] part : parts) length += part.length;
        byte[] all = new byte[length];
        int at = 0;
        for (byte[] part : parts) {
            System.arraycopy(part, 0, all, at, part.length);
            at += part.length;
        }
        return all;
    }

    static byte[] point(ECPoint point) {
        return join(new byte[] { 4 }, fixed(point.getAffineX()), fixed(point.getAffineY()));
    }

    /** The 32 bytes of a number, which may come with fewer or with a zero before. */
    private static byte[] fixed(BigInteger number) {
        byte[] bytes = number.toByteArray();
        byte[] fixed = new byte[32];
        int count = Math.min(bytes.length, 32);
        System.arraycopy(bytes, bytes.length - count, fixed, 32 - count, count);
        return fixed;
    }

    private byte[] bytes(String name) {
        return Base64.decode(values.optString(name), Base64.URL_SAFE);
    }

    static String text(byte[] bytes) {
        return Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }
}
