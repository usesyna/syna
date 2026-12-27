package com.usesyna.app;

import android.app.Activity;
import android.app.KeyguardManager;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.os.Build;
import android.os.CancellationSignal;
import android.os.SystemClock;
import java.util.function.Consumer;
import java.util.function.LongSupplier;

/**
 * The lock of the app, off until the person turns it on: their finger, their face or the code of
 * the phone. While it is on, the list of the apps shows nothing of what is inside, and the page of
 * a server does not even start before the first unlock.
 */
final class Lock {

    /** The choices, in seconds. */
    static final int[] CHOICES = { 0, 60, 300, 900, 3600 };
    static final int NEVER = -1;
    /** The answer of the system to {@link #ask} on a phone older than Android 11. */
    static final int REQUEST = 7301;

    /** Asks the person, and says whether it is them. Replaced in the tests. */
    interface Asker {
        void ask(Activity activity, String reason, Consumer<Boolean> answer);
    }

    static Asker asker = Lock::askTheSystem;
    /** Counts also while the phone sleeps, and nobody can set it back. */
    static LongSupplier clock = SystemClock::elapsedRealtime;

    private static SharedPreferences saved;
    private static boolean locked;
    private static boolean asking;
    /** Asked by itself once for each time the person comes back: refused, it waits for the button. */
    private static boolean offered;
    private static long leftAt = -1;
    private static Consumer<Boolean> waiting;

    private Lock() {}

    static void start(Context context) {
        if (saved != null) return;
        saved = context.getSharedPreferences("lock", Context.MODE_PRIVATE);
        locked = after() != NEVER;
    }

    /** How long after leaving the app it locks, in seconds. */
    static int after() {
        return saved.getInt("after", NEVER);
    }

    static boolean locked() {
        return locked;
    }

    /** As when the process starts. For the tests. */
    static void restart() {
        locked = after() != NEVER;
        offered = asking = false;
        leftAt = -1;
    }

    /** Also while the person is being asked: they may go away without an answer. */
    static void leave() {
        if (after() == NEVER) return;
        // The system may ask over the app: what brings back here then is its answer.
        if (!asking) offered = false;
        if (!locked) leftAt = clock.getAsLong();
    }

    static void enter() {
        int after = after();
        if (after == NEVER) return;
        if (leftAt >= 0 && clock.getAsLong() - leftAt >= after * 1000L) locked = true;
        leftAt = -1;
    }

    /** Whether to ask by itself now. */
    static boolean offer() {
        if (!locked || asking || offered) return false;
        offered = true;
        return true;
    }

    static void unlock(Activity activity, Runnable opened) {
        if (!locked) return;
        ask(activity, activity.getString(R.string.lock_reason_open), (own) -> {
            if (!own) return;
            locked = false;
            leftAt = -1;
            opened.run();
        });
    }

    /** Turning it on, off or changing when: the person of the phone, each time. */
    static void set(Activity activity, int after, Consumer<Boolean> done) {
        if (locked) {
            done.accept(false);
            return;
        }
        ask(activity, activity.getString(R.string.lock_reason_change), (own) -> {
            if (own) {
                // It is them: whatever was noted while they were asked no longer counts.
                locked = false;
                leftAt = -1;
                if (after == NEVER) saved.edit().remove("after").commit();
                else saved.edit().putInt("after", after).commit();
                // From now on they say nothing of what is inside (Push): neither do those shown.
                if (after != NEVER) activity.getSystemService(NotificationManager.class).cancelAll();
                Widgets.lockChanged();
            }
            done.accept(own);
        });
    }

    private static void ask(Activity activity, String reason, Consumer<Boolean> answer) {
        if (asking) {
            answer.accept(false);
            return;
        }
        asking = true;
        asker.ask(activity, reason, (own) -> {
            asking = false;
            answer.accept(own);
        });
    }

    // --- The system

    /** What the phone knows its person by. */
    static String kind(Context context) {
        if (!context.getSystemService(KeyguardManager.class).isDeviceSecure()) return "none";
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return "code";
        int can = context.getSystemService(BiometricManager.class)
            .canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_WEAK);
        return can == BiometricManager.BIOMETRIC_SUCCESS ? "biometric" : "code";
    }

    private static void askTheSystem(Activity activity, String reason, Consumer<Boolean> answer) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            Intent ask = activity.getSystemService(KeyguardManager.class).createConfirmDeviceCredentialIntent(reason, null);
            if (ask == null) {
                answer.accept(false);
                return;
            }
            waiting = answer;
            activity.startActivityForResult(ask, REQUEST);
            return;
        }
        int allowed = BiometricManager.Authenticators.BIOMETRIC_WEAK | BiometricManager.Authenticators.DEVICE_CREDENTIAL;
        new BiometricPrompt.Builder(activity)
            .setTitle(reason)
            .setAllowedAuthenticators(allowed)
            .setConfirmationRequired(false)
            .build()
            .authenticate(new CancellationSignal(), activity.getMainExecutor(), new BiometricPrompt.AuthenticationCallback() {
                @Override
                public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                    answer.accept(true);
                }

                @Override
                public void onAuthenticationError(int code, CharSequence text) {
                    answer.accept(false);
                }
            });
    }

    /** What the older phones answered, or nothing when it is not an answer of theirs. */
    static boolean answered(int request, int result) {
        if (request != REQUEST) return false;
        Consumer<Boolean> answer = waiting;
        waiting = null;
        if (answer != null) answer.accept(result == Activity.RESULT_OK);
        return true;
    }
}
