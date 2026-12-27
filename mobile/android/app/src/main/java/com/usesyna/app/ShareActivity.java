package com.usesyna.app;

import android.content.ContentResolver;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.view.View;
import android.webkit.MimeTypeMap;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.TextView;
import androidx.activity.EdgeToEdge;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * "Share to Syna" from another app. It leaves what it is given on this phone, encrypted, for the
 * app to send: it asks for no token and speaks to no server.
 */
public class ShareActivity extends AppCompatActivity {

    private static final int FILES = 10;

    /** The same for every try, also after the screen turned: it is kept once. */
    private String id;
    private final JSONObject said = new JSONObject();
    private final List<Waiting.Source> files = new ArrayList<>();
    private List<Server> servers;
    private Server chosen;
    private String large;
    private boolean saving;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        EdgeToEdge.enable(this);
        Servers.start(getApplicationContext());
        id = state == null ? UUID.randomUUID().toString() : state.getString("id");
        setContentView(R.layout.share);
        View page = findViewById(R.id.page);
        ViewCompat.setOnApplyWindowInsetsListener(page, (view, insets) -> {
            Insets room = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.ime() | WindowInsetsCompat.Type.displayCutout());
            view.setPadding(room.left, room.top, room.right, room.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        findViewById(R.id.cancel).setOnClickListener((view) -> finish());
        try {
            read(getIntent());
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
        servers = Servers.all();
        Server active = Servers.active();
        // The one in use comes first: it is the one proposed.
        if (active != null && servers.remove(active)) servers.add(0, active);
        if (servers.isEmpty() || (said.length() == 0 && files.isEmpty())) {
            findViewById(R.id.form).setVisibility(View.GONE);
            findViewById(R.id.save).setVisibility(View.GONE);
            tell(getString(servers.isEmpty() ? R.string.share_no_server : R.string.share_nothing));
            return;
        }
        show();
        choose(state);
        findViewById(R.id.save).setOnClickListener((view) -> save());
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putString("id", id);
        if (chosen != null) state.putString("server", chosen.id);
    }

    // --- What is shared

    private void read(Intent intent) throws JSONException {
        List<Uri> streams = new ArrayList<>();
        if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            List<Uri> many = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (many != null) streams.addAll(many);
        } else {
            Uri one = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (one != null) streams.add(one);
        }
        for (Uri uri : streams) {
            if (files.size() < FILES && lent(uri)) files.add(new Lent(uri));
        }
        CharSequence extra = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
        String text = extra == null ? "" : extra.toString().trim();
        String title = intent.getStringExtra(Intent.EXTRA_SUBJECT);
        if (text.matches("(?i)https?://\\S+")) said.put("url", text);
        else if (!text.isEmpty()) said.put("text", cut(text, 50_000));
        // Beside a file or nothing at all, a title alone says little.
        if (title != null && !title.trim().isEmpty() && !text.isEmpty()) said.put("title", cut(title.trim(), 300));
    }

    private static String cut(String text, int length) {
        return text.length() <= length ? text : text.substring(0, length);
    }

    /** Lent by another app, and not a way to our own files. */
    private boolean lent(Uri uri) {
        String owner = uri.getAuthority();
        return ContentResolver.SCHEME_CONTENT.equals(uri.getScheme())
            && owner != null
            && !owner.endsWith(getPackageName() + ".fileprovider");
    }

    private final class Lent implements Waiting.Source {

        private final Uri uri;
        private final String name;
        private final String type;

        Lent(Uri uri) {
            this.uri = uri;
            String known = getContentResolver().getType(uri);
            type = known == null || known.contains("*") ? "application/octet-stream" : known;
            name = named();
        }

        private String named() {
            String name = null;
            try (Cursor row = getContentResolver().query(uri, new String[] { OpenableColumns.DISPLAY_NAME }, null, null, null)) {
                if (row != null && row.moveToFirst()) name = row.getString(0);
            } catch (RuntimeException unwilling) {
                // An app that does not say how its file is called.
            }
            if (name == null || name.trim().isEmpty()) name = "file";
            String ending = MimeTypeMap.getSingleton().getExtensionFromMimeType(type);
            return name.contains(".") || ending == null ? name : name + "." + ending;
        }

        @Override
        public String name() {
            return name;
        }

        @Override
        public String type() {
            return type;
        }

        @Override
        public InputStream open() throws IOException {
            try {
                return getContentResolver().openInputStream(uri);
            } catch (SecurityException over) {
                throw new IOException(over);
            }
        }
    }

    // --- What is seen

    private void show() {
        String name = said.optString("title", said.optString("url", said.optString("text")));
        if (name.isEmpty()) name = files.size() > 1 ? getString(R.string.share_files, files.size()) : files.get(0).name();
        ((TextView) findViewById(R.id.name)).setText(name);
        String host = said.has("title") && said.has("url") ? Uri.parse(said.optString("url")).getHost() : null;
        TextView detail = findViewById(R.id.detail);
        detail.setText(host);
        detail.setVisibility(host == null ? View.GONE : View.VISIBLE);
        if (files.isEmpty() || !files.get(0).type().startsWith("image/")) return;
        ServersPlugin.WORK.execute(() -> {
            Bitmap picture = picture(files.get(0));
            if (picture == null) return;
            runOnUiThread(() -> {
                ImageView view = findViewById(R.id.picture);
                view.setImageBitmap(picture);
                view.setVisibility(View.VISIBLE);
            });
        });
    }

    /** Small, and read small. */
    private static Bitmap picture(Waiting.Source file) {
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        try (InputStream in = file.open()) {
            BitmapFactory.decodeStream(in, null, options);
        } catch (IOException none) {
            return null;
        }
        options.inJustDecodeBounds = false;
        options.inSampleSize = Math.max(1, Integer.highestOneBit(Math.max(options.outWidth, options.outHeight) / 800));
        try (InputStream in = file.open()) {
            return BitmapFactory.decodeStream(in, null, options);
        } catch (IOException | OutOfMemoryError none) {
            return null;
        }
    }

    private void choose(Bundle state) {
        RadioGroup group = findViewById(R.id.servers);
        String before = state == null ? null : state.getString("server");
        chosen = servers.get(0);
        for (Server server : servers) if (server.id.equals(before)) chosen = server;
        TextView only = findViewById(R.id.server);
        if (servers.size() == 1) {
            only.setText(describe(chosen));
        } else {
            only.setVisibility(View.GONE);
            for (Server server : servers) {
                RadioButton button = new RadioButton(this);
                button.setId(View.generateViewId());
                button.setText(describe(server));
                button.setMinHeight(Math.round(52 * getResources().getDisplayMetrics().density));
                group.addView(button, new RadioGroup.LayoutParams(-1, -2));
                if (server == chosen) group.check(button.getId());
                button.setOnClickListener((view) -> {
                    chosen = server;
                    later();
                });
            }
        }
        later();
    }

    private static String describe(Server server) {
        return Uri.parse(server.url).getAuthority() + "\n" + server.person;
    }

    private void later() {
        ((TextView) findViewById(R.id.later)).setText(
            servers.size() == 1
                ? getString(R.string.share_later)
                : getString(R.string.share_later_there, Uri.parse(chosen.url).getAuthority())
        );
    }

    private void tell(String text) {
        TextView problem = findViewById(R.id.problem);
        problem.setText(text);
        problem.setVisibility(View.VISIBLE);
    }

    // --- Keeping it

    private void save() {
        if (saving) return;
        saving = true;
        TextView button = findViewById(R.id.save);
        button.setEnabled(false);
        String note = ((EditText) findViewById(R.id.note)).getText().toString().trim();
        Server server = chosen;
        ServersPlugin.WORK.execute(() -> {
            int wrong = 0;
            try {
                if (!note.isEmpty()) said.put("note", cut(note, 4000));
                Waiting.add(id, said, files, server.id);
            } catch (Waiting.TooLarge one) {
                large = one.name;
                wrong = R.string.share_too_large;
            } catch (Exception failed) {
                wrong = R.string.share_failed;
            }
            int problem = wrong;
            runOnUiThread(() -> {
                saving = false;
                if (problem == 0) {
                    button.setText(R.string.share_saved);
                    new Handler(Looper.getMainLooper()).postDelayed(this::finish, 900);
                    return;
                }
                button.setEnabled(true);
                boolean size = problem == R.string.share_too_large;
                tell(size ? getString(problem, large, Waiting.maxBytes(server.id) >> 20) : getString(problem));
            });
        });
    }
}
