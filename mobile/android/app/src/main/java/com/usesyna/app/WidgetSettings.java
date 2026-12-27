package com.usesyna.app;

import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import androidx.appcompat.app.AlertDialog;
import androidx.appcompat.app.AppCompatActivity;
import java.util.List;

/** Which server a widget is of. */
public class WidgetSettings extends AppCompatActivity {

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Servers.start(getApplicationContext());
        int widget = getIntent().getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID);
        Intent answer = new Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widget);
        setResult(Activity.RESULT_CANCELED, answer);
        if (widget == AppWidgetManager.INVALID_APPWIDGET_ID) {
            finish();
            return;
        }
        List<Server> servers = Servers.all();
        String before = Widgets.choices(this).getString(String.valueOf(widget), null);
        String[] names = names(this, servers);
        int checked = before == null ? 0 : -1;
        for (int i = 0; i < servers.size(); i++) {
            if (servers.get(i).id.equals(before)) checked = i + 1;
        }
        new AlertDialog.Builder(this)
            .setTitle(R.string.widget_server)
            .setSingleChoiceItems(names, checked, (dialog, which) -> {
                String chosen = which == 0 ? null : servers.get(which - 1).id;
                Widgets.choices(this).edit().putString(String.valueOf(widget), chosen).commit();
                Widgets.show();
                setResult(Activity.RESULT_OK, answer);
                dialog.dismiss();
            })
            .setNegativeButton(R.string.share_cancel, null)
            .setOnDismissListener((dialog) -> finish())
            .show();
    }

    /** With the lock of the app on they are only counted: whoever holds the phone gets here. */
    static String[] names(Context context, List<Server> servers) {
        String[] names = new String[servers.size() + 1];
        names[0] = context.getString(R.string.widget_in_use);
        for (int i = 0; i < servers.size(); i++) {
            Server server = servers.get(i);
            // Two accounts on the same server are told apart by who they are of.
            boolean alone = servers.stream().filter((other) -> other.url.equals(server.url)).count() == 1;
            String host = Uri.parse(server.url).getAuthority();
            if (Widgets.quiet()) names[i + 1] = context.getString(R.string.widget_server_number, i + 1);
            else names[i + 1] = alone ? host : host + ", " + server.person;
        }
        return names;
    }
}
