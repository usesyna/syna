package com.usesyna.app;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import org.json.JSONObject;

/** A server for one test: it answers what the test says and remembers what it was asked. */
final class Stub implements AutoCloseable {

    static final class Request {

        String path;
        final Map<String, String> headers = new HashMap<>();
        String body = "";
    }

    static final class Answer {

        final int status;
        final String body;
        final Map<String, String> headers = new HashMap<>();
        long after;

        Answer(int status, String body) {
            this.status = status;
            this.body = body;
        }

        Answer header(String name, String value) {
            headers.put(name, value);
            return this;
        }

        Answer after(long millis) {
            after = millis;
            return this;
        }
    }

    interface Answers {
        Answer to(Request request) throws Exception;
    }

    static Answer tokens(String name) throws Exception {
        return new Answer(200, json(name).toString());
    }

    static JSONObject json(String name) throws Exception {
        return new JSONObject()
            .put("access_token", "access-" + name)
            .put("refresh_token", "refresh-" + name)
            .put("expires_in", 900);
    }

    final List<Request> requests = new CopyOnWriteArrayList<>();
    private final ServerSocket socket = new ServerSocket(0);
    private final Answers answers;

    Stub(Answers answers) throws IOException {
        this.answers = answers;
        new Thread(() -> {
            while (!socket.isClosed()) {
                try {
                    Socket client = socket.accept();
                    new Thread(() -> serve(client)).start();
                } catch (IOException closed) {
                    return;
                }
            }
        }).start();
    }

    String url() {
        return "http://localhost:" + socket.getLocalPort();
    }

    private void serve(Socket client) {
        try (client) {
            InputStream in = new BufferedInputStream(client.getInputStream());
            Request request = new Request();
            request.path = line(in).split(" ")[1];
            for (String line; !(line = line(in)).isEmpty(); ) {
                String[] parts = line.split(": ?", 2);
                request.headers.put(parts[0].toLowerCase(Locale.ROOT), parts[1]);
            }
            byte[] body = new byte[Integer.parseInt(request.headers.getOrDefault("content-length", "0"))];
            for (int n = 0; n < body.length; ) n += in.read(body, n, body.length - n);
            request.body = new String(body, StandardCharsets.UTF_8);
            // The widgets ask by themselves, whatever a test is about.
            if (!request.path.contains("/me/tasks/feed")) requests.add(request);
            Answer answer = answers.to(request);
            Thread.sleep(answer.after);
            byte[] back = answer.body.getBytes(StandardCharsets.UTF_8);
            StringBuilder head = new StringBuilder("HTTP/1.1 " + answer.status + " X\r\nConnection: close\r\n");
            for (Map.Entry<String, String> header : answer.headers.entrySet()) {
                head.append(header.getKey()).append(": ").append(header.getValue()).append("\r\n");
            }
            head.append("Content-Length: ").append(back.length).append("\r\n\r\n");
            OutputStream out = client.getOutputStream();
            out.write(head.toString().getBytes(StandardCharsets.UTF_8));
            out.write(back);
            out.flush();
        } catch (Exception gone) {
            // Whoever asked says so.
        }
    }

    private static String line(InputStream in) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        for (int c; (c = in.read()) != '\n' && c >= 0; ) if (c != '\r') line.write(c);
        return line.toString();
    }

    @Override
    public void close() throws IOException {
        socket.close();
    }
}
