package com.usesyna.app;

import android.util.Base64;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.SecureRandom;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPublicKeySpec;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.KeyAgreement;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** What a Syna server does to a message for a device (RFC 8291). */
final class Sealed {

    static byte[] seal(PushDevice device, byte[] text) throws Exception {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("EC");
        generator.initialize(new ECGenParameterSpec("secp256r1"));
        KeyPair pair = generator.generateKeyPair();
        ECPublicKey mine = (ECPublicKey) pair.getPublic();
        byte[] receiver = Base64.decode(device.values.getString("public"), Base64.URL_SAFE);
        ECPoint point = new ECPoint(
            new BigInteger(1, Arrays.copyOfRange(receiver, 1, 33)),
            new BigInteger(1, Arrays.copyOfRange(receiver, 33, 65))
        );
        KeyAgreement agreement = KeyAgreement.getInstance("ECDH");
        agreement.init(pair.getPrivate());
        agreement.doPhase(KeyFactory.getInstance("EC").generatePublic(new ECPublicKeySpec(point, mine.getParams())), true);
        byte[] sender = PushDevice.point(mine.getW());
        byte[] secret = Base64.decode(device.values.getString("secret"), Base64.URL_SAFE);
        byte[] input = derive(secret, agreement.generateSecret(), PushDevice.join(ascii("WebPush: info\0"), receiver, sender), 32);
        byte[] salt = new byte[16];
        new SecureRandom().nextBytes(salt);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(
            Cipher.ENCRYPT_MODE,
            new SecretKeySpec(derive(salt, input, ascii("Content-Encoding: aes128gcm\0"), 16), "AES"),
            new GCMParameterSpec(128, derive(salt, input, ascii("Content-Encoding: nonce\0"), 12))
        );
        byte[] sealed = cipher.doFinal(PushDevice.join(text, new byte[] { 2 }));
        return PushDevice.join(salt, new byte[] { 0, 0, 16, 0, 65 }, sender, sealed);
    }

    private static byte[] ascii(String text) {
        return text.getBytes(StandardCharsets.US_ASCII);
    }

    private static byte[] derive(byte[] salt, byte[] input, byte[] info, int length) throws Exception {
        return Arrays.copyOf(hmac(hmac(salt, input), PushDevice.join(info, new byte[] { 1 })), length);
    }

    private static byte[] hmac(byte[] key, byte[] data) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key, "HmacSHA256"));
        return mac.doFinal(data);
    }
}
