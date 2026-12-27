package com.usesyna.app;

import android.content.Context;
import androidx.annotation.NonNull;
import androidx.work.Constraints;
import androidx.work.ExistingWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.OneTimeWorkRequest;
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

    static void ask(Context context) {
        if (Widgets.wanted().isEmpty()) return;
        OneTimeWorkRequest work = new OneTimeWorkRequest.Builder(WidgetWork.class)
            .setInitialDelay(wait, TimeUnit.SECONDS)
            .setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build();
        WorkManager.getInstance(context).enqueueUniqueWork(NAME, ExistingWorkPolicy.KEEP, work);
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
