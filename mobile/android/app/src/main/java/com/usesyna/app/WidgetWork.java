package com.usesyna.app;

import android.content.Context;
import androidx.annotation.NonNull;
import androidx.work.Constraints;
import androidx.work.ExistingWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.OneTimeWorkRequest;
import androidx.work.WorkInfo;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;
import java.util.concurrent.TimeUnit;

/**
 * Updates the widgets after a notification. The system keeps the app alive until it is done:
 * stopped halfway, a new token could be lost and the device would be signed out.
 */
public class WidgetWork extends Worker {

    static final String NAME = "widgets";
    /** Notifications that come together are one update. */
    static long wait = 10;

    public WidgetWork(@NonNull Context context, @NonNull WorkerParameters parameters) {
        super(context, parameters);
    }

    /** One that waits is enough. One that runs may have read too early: another goes after it. */
    static synchronized void ask(Context context) throws Exception {
        if (Widgets.wanted().isEmpty()) return;
        WorkManager works = WorkManager.getInstance(context);
        boolean running = false;
        for (WorkInfo work : works.getWorkInfosForUniqueWork(NAME).get()) {
            if (work.getState() == WorkInfo.State.ENQUEUED || work.getState() == WorkInfo.State.BLOCKED) return;
            running |= work.getState() == WorkInfo.State.RUNNING;
        }
        OneTimeWorkRequest work = new OneTimeWorkRequest.Builder(WidgetWork.class)
            .setInitialDelay(wait, TimeUnit.SECONDS)
            .setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build();
        ExistingWorkPolicy policy = running ? ExistingWorkPolicy.APPEND_OR_REPLACE : ExistingWorkPolicy.KEEP;
        // Kept before the notification is over: the app may stop right after.
        works.enqueueUniqueWork(NAME, policy, work).getResult().get();
    }

    @NonNull
    @Override
    public Result doWork() {
        Servers.start(getApplicationContext());
        // Whatever the servers said: what is there stays, and says how old it is.
        Widgets.refreshAndWait();
        return Result.success();
    }
}
