package com.usesyna.app;

import android.content.ContentResolver;
import android.content.Context;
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
import androidx.activity.OnBackPressedCallback;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.lifecycle.MutableLiveData;
import androidx.lifecycle.ViewModel;
import androidx.lifecycle.ViewModelProvider;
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

    /** The one try at a time to keep what was shared, whatever happens to the screen. */
    public static final class Keeping extends ViewModel {

        /** Null before a try and after one that failed, with its problem. */
        enum Step { SAVING, SAVED }

        /** The same for every try: it is kept once. */
        String id;
        String problem;
        final MutableLiveData<Step> step = new MutableLiveData<>();

        void start(Context context, JSONObject said, List<Waiting.Source> files, Server server) {
            if (step.getValue() != null) return;
            problem = null;
            step.setValue(Step.SAVING);
            ServersPlugin.WORK.execute(() -> {
                try {
                    Waiting.add(id, said, files, server.id);
                    step.postValue(Step.SAVED);
                    return;
                } catch (Waiting.TooLarge one) {
                    problem = context.getString(R.string.share_too_large, one.name, Waiting.maxBytes(server.id) >> 20);
                } catch (Waiting.TooMuch many) {
                    problem = context.getString(R.string.share_too_much, Waiting.totalMax(server.id) >> 20);
                } catch (Waiting.Gone gone) {
                    problem = context.getString(R.string.share_gone, Uri.parse(server.url).getAuthority());
                } catch (Exception failed) {
                    problem = context.getString(R.string.share_failed);
                }
                step.postValue(null);
            });
        }
    }

    Keeping keeping;
    private final JSONObject said = new JSONObject();
    final List<Waiting.Source> files = new ArrayList<>();
    private List<Server> servers;
    private Server chosen;
    /** What was shared and is not here: said before it is saved without it. */
    private String missing;
    /** Too late to go back while it is being saved: it would be kept all the same. */
    private final OnBackPressedCallback stay = new OnBackPressedCallback(false) {
        @Override
        public void handleOnBackPressed() {}
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        EdgeToEdge.enable(this);
        Servers.start(getApplicationContext());
        keeping = new ViewModelProvider(this).get(Keeping.class);
        if (keeping.id == null) keeping.id = state == null ? UUID.randomUUID().toString() : state.getString("id");
        getOnBackPressedDispatcher().addCallback(this, stay);
        setContentView(R.layout.share);
        View page = findViewById(R.id.page);
        ViewCompat.setOnApplyWindowInsetsListener(page, (view, insets) -> {
            Insets room = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.ime() | WindowInsetsCompat.Type.displayCutout());
            view.setPadding(room.left, room.top, room.right, room.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        findViewById(R.id.cancel).setOnClickListener((view) -> {
            if (!stay.isEnabled()) finish();
        });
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
        keeping.step.observe(this, this::show);
        tell(missing);
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putString("id", keeping.id);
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
            if (files.size() < Waiting.MOST && lent(uri)) files.add(new Lent(getApplicationContext().getContentResolver(), uri));
        }
        if (files.size() < streams.size()) {
            missing = files.size() == Waiting.MOST
                ? getString(R.string.share_too_many, files.size(), streams.size())
                : getString(R.string.share_missing, streams.size() - files.size(), streams.size());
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

    private static final class Lent implements Waiting.Source {

        /** Of the app, not of this screen, which may be gone while the file is read. */
        private final ContentResolver resolver;
        private final Uri uri;
        private final String name;
        private final String type;

        Lent(ContentResolver resolver, Uri uri) {
            this.resolver = resolver;
            this.uri = uri;
            String known = resolver.getType(uri);
            type = known == null || known.contains("*") ? "application/octet-stream" : known;
            name = named();
        }

        private String named() {
            String name = null;
            try (Cursor row = resolver.query(uri, new String[] { OpenableColumns.DISPLAY_NAME }, null, null, null)) {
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
                return resolver.openInputStream(uri);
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
        problem.setVisibility(text == null ? View.GONE : View.VISIBLE);
    }

    // --- Keeping it

    private void save() {
        // Another object for every try: a note taken out again must not come back.
        JSONObject item;
        try {
            item = new JSONObject(said.toString());
            String note = ((EditText) findViewById(R.id.note)).getText().toString().trim();
            if (!note.isEmpty()) item.put("note", cut(note, 4000));
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
        keeping.start(getApplicationContext(), item, files, chosen);
    }

    private void show(Keeping.Step step) {
        boolean free = step == null;
        stay.setEnabled(!free);
        for (int part : new int[] { R.id.cancel, R.id.save, R.id.note }) {
            findViewById(part).setEnabled(free);
            findViewById(part).setAlpha(free || part == R.id.save ? 1 : 0.4f);
        }
        RadioGroup group = findViewById(R.id.servers);
        for (int i = 0; i < group.getChildCount(); i++) group.getChildAt(i).setEnabled(free);
        if (step == Keeping.Step.SAVED) {
            ((TextView) findViewById(R.id.save)).setText(R.string.share_saved);
            new Handler(Looper.getMainLooper()).postDelayed(this::finish, 900);
        } else if (keeping.problem != null) {
            tell(keeping.problem);
        }
    }
}
