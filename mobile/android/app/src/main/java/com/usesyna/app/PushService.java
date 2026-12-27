package com.usesyna.app;

import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;

/** Google hands the packets here: they are opened on the phone, and nowhere before. */
public class PushService extends FirebaseMessagingService {

    @Override
    public void onMessageReceived(RemoteMessage message) {
        Vault.start(getApplicationContext());
        Push.show(getApplicationContext(), message.getData().get("packet"));
    }
    // A new token needs nothing here: the app looks at it whenever it starts, and meanwhile the
    // server is told that the old one is gone.
}
