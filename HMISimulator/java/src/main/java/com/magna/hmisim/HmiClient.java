package com.magna.hmisim;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.WebSocket;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BiConsumer;
import java.util.function.Consumer;
import java.util.function.DoublePredicate;

/**
 * Java client for the hmisim control API (ws://host:8600/api/ws). JDK 17+ only.
 *
 * <p>Requests carry an id and complete with the engine's reply; pushed events
 * (values, status, frames, timeout, scenario_log, scenario_test, scenario_result)
 * go to listeners on the WebSocket thread. Thread safe.
 *
 * <pre>
 * try (HmiClient hmi = HmiClient.connect("ws://127.0.0.1:8600/api/ws")) {
 *     hmi.set("GearPosition", "D");
 *     hmi.press("swc_volumeup");
 *     hmi.waitUntil("TGT_Volume", v -&gt; v &gt;= 11, Duration.ofSeconds(2));
 * }
 * </pre>
 */
public final class HmiClient implements AutoCloseable {
    /** Default URL of a locally running engine. */
    public static final String DEFAULT_URL = "ws://127.0.0.1:8600/api/ws";

    private final URI url;
    private final AtomicInteger nextId = new AtomicInteger();
    private final Map<Integer, CompletableFuture<Map<String, Object>>> pending = new ConcurrentHashMap<>();
    private final Map<String, Double> values = new ConcurrentHashMap<>();
    private final List<Consumer<Map<String, Double>>> valueListeners = new CopyOnWriteArrayList<>();
    private final List<BiConsumer<String, Map<String, Object>>> eventListeners = new CopyOnWriteArrayList<>();
    private final Object sendLock = new Object();
    private volatile WebSocket ws;
    private volatile Map<String, Object> model = Map.of();
    private volatile Map<String, Object> status = Map.of();
    private final Map<String, Map<String, Object>> signals = new ConcurrentHashMap<>();
    private Duration requestTimeout = Duration.ofSeconds(10);
    private CompletableFuture<Void> lastSend = CompletableFuture.completedFuture(null);

    private HmiClient(URI url) {
        this.url = url;
    }

    /** Connects to the engine and loads its model and current values. */
    public static HmiClient connect(String url) throws HmiException {
        HmiClient c = new HmiClient(URI.create(url));
        try {
            c.ws = HttpClient.newHttpClient().newWebSocketBuilder()
                    .connectTimeout(Duration.ofSeconds(5))
                    .buildAsync(c.url, c.new Listener())
                    .get(10, TimeUnit.SECONDS);
            c.hello();
            return c;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new HmiException("interrupted while connecting to " + url);
        } catch (ExecutionException | TimeoutException e) {
            throw new HmiException("cannot connect to " + url + ": " + rootMessage(e));
        }
    }

    /** Connects to {@link #DEFAULT_URL}. */
    public static HmiClient connect() throws HmiException {
        return connect(DEFAULT_URL);
    }

    public URI url() {
        return url;
    }

    public void setRequestTimeout(Duration d) {
        requestTimeout = d;
    }

    /** The engine's model: database, transports, pdus, controls. */
    public Map<String, Object> model() {
        return model;
    }

    /** Last pushed engine status. */
    public Map<String, Object> status() {
        return status;
    }

    /** Latest physical value of every signal. */
    public Map<String, Double> values() {
        return Collections.unmodifiableMap(values);
    }

    /** Signal definition (from the model) by name, or null. */
    public Map<String, Object> signal(String name) {
        return signals.get(name);
    }

    /** Called with the changed values every time the engine pushes them (every 50 ms on change). */
    public void onValues(Consumer<Map<String, Double>> listener) {
        valueListeners.add(listener);
    }

    /** Called for every pushed message: (type, message). */
    public void onEvent(BiConsumer<String, Map<String, Object>> listener) {
        eventListeners.add(listener);
    }

    // ------------------------------------------------------------------ requests

    /** Sends a command and waits for its reply. */
    public Map<String, Object> request(String cmd, Map<String, Object> args) throws HmiException {
        int id = nextId.incrementAndGet();
        Map<String, Object> msg = new LinkedHashMap<>();
        if (args != null) msg.putAll(args);
        msg.put("cmd", cmd);
        msg.put("id", id);
        CompletableFuture<Map<String, Object>> f = new CompletableFuture<>();
        pending.put(id, f);
        try {
            sendText(Json.write(msg));
            Map<String, Object> reply = f.get(requestTimeout.toMillis(), TimeUnit.MILLISECONDS);
            if (Boolean.FALSE.equals(reply.get("ok"))) {
                Object err = reply.get("error");
                throw new HmiException(cmd + ": " + (err == null ? "request failed" : err));
            }
            return reply;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new HmiException(cmd + ": interrupted");
        } catch (ExecutionException e) {
            throw new HmiException(cmd + ": " + rootMessage(e));
        } catch (TimeoutException e) {
            throw new HmiException(cmd + ": no reply within " + requestTimeout.toMillis() + " ms");
        } finally {
            pending.remove(id);
        }
    }

    private void sendText(String text) {
        // java.net.http.WebSocket allows one outstanding send at a time: chain them.
        synchronized (sendLock) {
            WebSocket w = ws;
            lastSend = lastSend.handle((v, e) -> null).thenCompose(v -> w.sendText(text, true)).thenApply(x -> null);
        }
    }

    private static Map<String, Object> args(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int k = 0; k + 1 < kv.length; k += 2) if (kv[k + 1] != null) m.put((String) kv[k], kv[k + 1]);
        return m;
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> hello() throws HmiException {
        Map<String, Object> r = request("hello", null);
        model = (Map<String, Object>) r.get("model");
        signals.clear();
        for (Object p : (List<Object>) model.getOrDefault("pdus", List.of())) {
            Map<String, Object> pdu = (Map<String, Object>) p;
            for (Object s : (List<Object>) pdu.getOrDefault("signals", List.of())) {
                Map<String, Object> sig = new LinkedHashMap<>((Map<String, Object>) s);
                sig.put("pdu", pdu.get("name"));
                sig.put("direction", pdu.get("direction"));
                signals.put((String) sig.get("name"), sig);
            }
        }
        if (r.get("values") instanceof Map<?, ?> v) mergeValues((Map<String, Object>) v);
        if (r.get("status") instanceof Map<?, ?> s) status = (Map<String, Object>) s;
        return model;
    }

    /** Reads a signal's physical value from the engine. */
    public double get(String signal) throws HmiException {
        double v = ((Number) request("get", args("signal", signal)).get("value")).doubleValue();
        values.put(signal, v);
        return v;
    }

    /** Sets a signal to a number or an enum label (for example "D"). */
    public void set(String signal, Object value) throws HmiException {
        request("set", args("signal", signal, "value", value));
    }

    /** Sets several signals at once. */
    public void setMany(Map<String, Object> newValues) throws HmiException {
        request("set", args("values", newValues));
    }

    /** Presses a control and releases it after 150 ms. */
    public void press(String control) throws HmiException {
        press(control, 0.15);
    }

    /** Presses a control and releases it after the given seconds. */
    public void press(String control, double durationS) throws HmiException {
        request("press", args("control", control, "duration", durationS));
    }

    /** Presses a signal directly (1 then 0). */
    public void pressSignal(String signal, double durationS) throws HmiException {
        request("press", args("signal", signal, "duration", durationS));
    }

    /** Turns a rotary control by detents (negative = counter-clockwise). */
    public void rotate(String control, int steps) throws HmiException {
        request("rotate", args("control", control, "steps", steps));
    }

    /** Touches the screen at pixel (x, y); pressed=false lifts the finger. */
    public void touch(String control, int x, int y, boolean pressed) throws HmiException {
        request("touch", args("control", control, "x", x, "y", y, "pressed", pressed));
    }

    /** Stops (or resumes) cyclic sending of a PDU. */
    public void pausePdu(String pdu, boolean paused) throws HmiException {
        request("pause_pdu", args("pdu", pdu, "paused", paused));
    }

    /** Sends a PDU once, now. */
    public void sendPdu(String pdu) throws HmiException {
        request("send_pdu", args("pdu", pdu));
    }

    /** Resets every signal to its initial value. */
    public void reset() throws HmiException {
        request("reset", null);
    }

    public void setVehicleModel(boolean enabled) throws HmiException {
        request("vehicle_model", args("enabled", enabled));
    }

    /** Turns the frame trace on for this connection ("frames" events). */
    public void setTrace(boolean enabled) throws HmiException {
        request("trace", args("enabled", enabled));
    }

    /** Replaces the transports (for example a new target IP) and restarts the engine. */
    public void configureTransports(List<Map<String, Object>> transports) throws HmiException {
        request("configure_transports", args("transports", transports));
    }

    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> listScenarios() throws HmiException {
        return (List<Map<String, Object>>) request("scenario_list", null).get("scenarios");
    }

    /** Runs a scenario file from the engine's scenario folder and waits for its result. */
    public Map<String, Object> runScenario(String file, Duration timeout) throws HmiException {
        CompletableFuture<Map<String, Object>> done = new CompletableFuture<>();
        BiConsumer<String, Map<String, Object>> l = (type, m) -> {
            if ("scenario_result".equals(type)) done.complete(m);
        };
        eventListeners.add(l);
        try {
            request("scenario_run", args("file", file));
            return done.get(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new HmiException("scenario interrupted");
        } catch (ExecutionException | TimeoutException e) {
            throw new HmiException("scenario " + file + " did not finish within " + timeout.toSeconds() + " s");
        } finally {
            eventListeners.remove(l);
        }
    }

    public void stopScenario() throws HmiException {
        request("scenario_stop", null);
    }

    /** Starts recording to a JSONL file in the engine's recording folder; returns its path. */
    public String startRecording(String file) throws HmiException {
        return (String) request("record_start", args("file", file)).get("file");
    }

    public String stopRecording() throws HmiException {
        return (String) request("record_stop", null).get("file");
    }

    /** Replays a recording ("tx", "rx" or "all"). */
    public void replay(String file, double speed, String direction) throws HmiException {
        request("replay", args("file", file, "speed", speed, "direction", direction));
    }

    /** Waits until a signal satisfies the predicate, using pushed values. Returns the value. */
    public double waitUntil(String signal, DoublePredicate predicate, Duration timeout) throws HmiException {
        Double now = values.get(signal);
        if (now != null && predicate.test(now)) return now;
        CompletableFuture<Double> f = new CompletableFuture<>();
        Consumer<Map<String, Double>> l = changed -> {
            Double v = changed.get(signal);
            if (v != null && predicate.test(v)) f.complete(v);
        };
        valueListeners.add(l);
        try {
            now = values.get(signal);
            if (now != null && predicate.test(now)) return now;
            return f.get(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new HmiException("interrupted");
        } catch (ExecutionException | TimeoutException e) {
            throw new HmiException(signal + " did not reach the expected value within " + timeout.toMillis() + " ms (last " + values.get(signal) + ")");
        } finally {
            valueListeners.remove(l);
        }
    }

    /** Formats a signal's current value with its enum label or unit. */
    @SuppressWarnings("unchecked")
    public String format(String signal) {
        Double v = values.get(signal);
        if (v == null) return "—";
        Map<String, Object> s = signals.get(signal);
        if (s == null) return v.toString();
        double factor = s.get("factor") instanceof Number n ? n.doubleValue() : 1;
        double offset = s.get("offset") instanceof Number n ? n.doubleValue() : 0;
        if (s.get("enum") instanceof Map<?, ?> e) {
            double raw = (v - offset) / factor;
            long r = Math.round(raw);
            Object label = ((Map<String, Object>) e).get(Long.toString(r));
            if (label != null && Math.abs(raw - r) < 1e-9) return label.toString();
        }
        String unit = s.get("unit") instanceof String u ? " " + u : "";
        return (v == Math.rint(v) ? Long.toString(v.longValue()) : v.toString()) + unit;
    }

    // ------------------------------------------------------------------ receive

    @SuppressWarnings("unchecked")
    private void dispatch(String text) {
        Map<String, Object> msg;
        try {
            msg = Json.parseObject(text);
        } catch (IllegalArgumentException e) {
            return;
        }
        Object type = msg.get("type");
        if ("reply".equals(type)) {
            if (msg.get("id") instanceof Number n) {
                CompletableFuture<Map<String, Object>> f = pending.get(n.intValue());
                if (f != null) f.complete(msg);
            }
            return;
        }
        if ("values".equals(type) && msg.get("values") instanceof Map<?, ?> v) {
            Map<String, Double> changed = mergeValues((Map<String, Object>) v);
            for (Consumer<Map<String, Double>> l : valueListeners) l.accept(changed);
        } else if ("status".equals(type)) {
            status = msg;
        }
        for (BiConsumer<String, Map<String, Object>> l : eventListeners) l.accept(String.valueOf(type), msg);
    }

    private Map<String, Double> mergeValues(Map<String, Object> v) {
        Map<String, Double> changed = new LinkedHashMap<>();
        for (Map.Entry<String, Object> e : v.entrySet()) {
            if (e.getValue() instanceof Number n) {
                values.put(e.getKey(), n.doubleValue());
                changed.put(e.getKey(), n.doubleValue());
            }
        }
        return changed;
    }

    private final class Listener implements WebSocket.Listener {
        private final StringBuilder buf = new StringBuilder();

        @Override
        public CompletionStage<?> onText(WebSocket webSocket, CharSequence data, boolean last) {
            buf.append(data);
            if (last) {
                String text = buf.toString();
                buf.setLength(0);
                dispatch(text);
            }
            webSocket.request(1);
            return null;
        }

        @Override
        public CompletionStage<?> onClose(WebSocket webSocket, int statusCode, String reason) {
            failPending("connection closed");
            return null;
        }

        @Override
        public void onError(WebSocket webSocket, Throwable error) {
            failPending("connection error: " + error.getMessage());
        }
    }

    private void failPending(String why) {
        for (CompletableFuture<Map<String, Object>> f : new ArrayList<>(pending.values())) f.completeExceptionally(new HmiException(why));
    }

    private static String rootMessage(Throwable t) {
        while (t.getCause() != null) t = t.getCause();
        return t.getMessage() == null ? t.getClass().getSimpleName() : t.getMessage();
    }

    @Override
    public void close() {
        WebSocket w = ws;
        if (w == null) return;
        try {
            w.sendClose(WebSocket.NORMAL_CLOSURE, "bye").get(2, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (ExecutionException | TimeoutException e) {
            w.abort();
        }
    }
}
