package com.usesyna.app;

import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

/** "My things today": the rows assigned to the person that are due today or late. */
public class TodayWidget extends AppWidgetProvider {

    /** Added, resized, after the phone starts, or a day that begins: drawn again from what is kept. */
    @Override
    public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        Servers.start(context.getApplicationContext());
        PendingResult result = goAsync();
        // None when it is called, not received.
        Widgets.show(result == null ? null : result::finish);
    }

    @Override
    public void onDeleted(Context context, int[] widgets) {
        SharedPreferences.Editor choices = Widgets.choices(context).edit();
        for (int widget : widgets) choices.remove(String.valueOf(widget));
        choices.apply();
    }
}
