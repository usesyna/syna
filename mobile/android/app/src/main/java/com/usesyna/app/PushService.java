package com.usesyna.app;

import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;

/** Google hands the packets here: they are opened on the phone, and nowhere before. */
public class PushService extends FirebaseMessagingService {

    @Override
    public void onMessageReceived(RemoteMessage message) {
        Servers.start(getApplicationContext());
        Push.show(getApplicationContext(), message.getData().get("packet"));
        WidgetWork.ask(getApplicationContext());
    }

    /** Google gave this phone another name: what the servers have leads nowhere. */
    @Override
    public void onNewToken(String token) {
        Servers.start(getApplicationContext());
        Push.renew(getApplicationContext(), true);
    }
}
