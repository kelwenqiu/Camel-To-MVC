package io.tape.runtime;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Array;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.net.URI;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CharsetDecoder;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.Comparator;
import java.util.Deque;
import java.util.GregorianCalendar;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import java.util.WeakHashMap;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Pattern;

/**
 * Bootstrap-safe recorder. It intentionally has zero external dependencies and only references JDK types,
 * because it is loaded by the bootstrap class loader (see tape-agent).
 */
public final class TapeRuntime {

    public static final String[] CATEGORIES = {"http-server", "http-client", "sql", "file", "message"};
    private static final Map<String, String> EVENT_TYPES = Map.of(
            "http-server", "http_server",
            "http-client", "http_client",
            "sql", "sql",
            "file", "file",
            "message", "message");
    private static final DateTimeFormatter RUN_TIME = DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss")
            .withZone(ZoneId.systemDefault());

    private static final Object LIFECYCLE_LOCK = new Object();
    private static final AtomicLong SEQ = new AtomicLong(1);
    private static final Map<String, AtomicLong> COUNTS = new ConcurrentHashMap<>();
    private static final Object STORE_LOCK = new Object();
    /** One bucket per trace: the inbound HTTP request plus all side effects recorded under that trace. */
    private static final Map<String, RequestBucket> BUCKETS = new LinkedHashMap<>();
    /** Events without any trace (startup SQL, background jobs, ...). */
    private static final List<Map<String, Object>> BACKGROUND = new ArrayList<>();
    private static final ThreadLocal<Deque<TraceFrame>> TRACES = ThreadLocal.withInitial(ArrayDeque::new);
    private static final ThreadLocal<Integer> SUPPRESS = ThreadLocal.withInitial(() -> 0);
    private static final Map<Object, String> OPEN_STREAMS =
            Collections.synchronizedMap(new WeakHashMap<>());
    private static final ConcurrentHashMap<String, AtomicInteger> ERROR_COUNTS = new ConcurrentHashMap<>();
    private static final AtomicBoolean HOOK_INSTALLED = new AtomicBoolean(false);

    private static volatile boolean started;
    private static volatile boolean closing;
    private static volatile TapeConfig config;
    private static volatile Path runDir;
    private static volatile String startedAt;
    private static volatile String finishedAt;

    private TapeRuntime() {
    }

    // ------------------------------------------------------------------ lifecycle

    public static void start(Map<String, String> options) {
        synchronized (LIFECYCLE_LOCK) {
            if (started) {
                return;
            }
            TapeConfig cfg = new TapeConfig(options == null ? Collections.emptyMap() : options);
            config = cfg;
            if (!cfg.enabled) {
                return;
            }
            try {
                Path base = Paths.get(cfg.outputDir).toAbsolutePath().normalize();
                Files.createDirectories(base);
                String baseRun = (cfg.runId == null ? "run-" + RUN_TIME.format(Instant.now()) : cfg.runId)
                        .replaceAll("[^A-Za-z0-9._-]", "_");
                Path dir = base.resolve(baseRun);
                int suffix = 2;
                while (Files.exists(dir)) {
                    dir = base.resolve(baseRun + "-" + suffix++);
                }
                runDir = dir;
                Files.createDirectories(runDir.resolve("blobs"));
                Files.createDirectories(runDir.resolve("requests"));
                startedAt = Instant.now().toString();
                finishedAt = null;
                closing = false;
                if (cfg.httpServer) {
                    enableCategory("http-server");
                }
                if (cfg.httpClient) {
                    enableCategory("http-client");
                }
                if (cfg.jdbc) {
                    enableCategory("sql");
                }
                if (cfg.file) {
                    enableCategory("file");
                }
                if (cfg.message) {
                    enableCategory("message");
                }
                BUCKETS.clear();
                BACKGROUND.clear();
                started = true;
                Runtime.getRuntime().addShutdownHook(new Thread(TapeRuntime::shutdown, "tape-shutdown"));
                writeManifest("running");
            } catch (Throwable t) {
                System.err.println("[tape] failed to start recorder: " + t);
                t.printStackTrace(System.err);
                started = false;
                closing = true;
            }
        }
    }

    private static void enableCategory(String category) {
        COUNTS.put(category, new AtomicLong());
    }

    public static void shutdown() {
        synchronized (LIFECYCLE_LOCK) {
            if (!started || closing) {
                return;
            }
            closing = true;
            finishedAt = Instant.now().toString();
            pushSuppress();
            try {
                flushStore();
                writeManifest("finished");
            } catch (Throwable ignored) {
                // best effort on shutdown
            } finally {
                popSuppress();
            }
        }
    }

    private static void writeManifest(String status) throws IOException {
        if (runDir == null) {
            return;
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("tool", "tape-agent");
        m.put("version", TapeConfig.VERSION);
        m.put("runId", runDir.getFileName().toString());
        m.put("runDir", runDir.toString());
        m.put("status", status);
        m.put("startedAt", startedAt);
        m.put("finishedAt", finishedAt);
        List<String> captured = new ArrayList<>();
        Map<String, Object> counts = new LinkedHashMap<>();
        for (String category : CATEGORIES) {
            if (COUNTS.containsKey(category)) {
                captured.add(category);
                counts.put(category, COUNTS.get(category).get());
            }
        }
        m.put("capturedCategories", captured);
        m.put("counts", counts);
        synchronized (STORE_LOCK) {
            int requests = 0;
            for (RequestBucket b : BUCKETS.values()) {
                if (b.serverEvent != null) {
                    requests++;
                }
            }
            m.put("requestFiles", requests);
            m.put("backgroundEvents", BACKGROUND.size());
        }
        m.put("layout", Map.of(
                "requests", "requests/<seq>-<METHOD>-<path>.json (one formatted JSON file per inbound HTTP request)",
                "background", "background.json (events without a trace, e.g. startup SQL)"));
        m.put("config", config == null ? null : config.toManifestMap());
        m.put("javaVersion", System.getProperty("java.version"));
        m.put("javaVendor", System.getProperty("java.vendor"));
        m.put("pid", ProcessHandle.current().pid());
        Files.writeString(runDir.resolve("manifest.json"), TapeJson.stringify(m, true) + "\n",
                StandardCharsets.UTF_8);
    }

    // ------------------------------------------------------------------ basic state

    public static boolean isRecording() {
        TapeConfig c = config;
        return started && !closing && c != null && c.enabled;
    }

    public static boolean isHttpServerEnabled() {
        TapeConfig c = config;
        return isRecording() && c.httpServer;
    }

    public static boolean isHttpClientEnabled() {
        TapeConfig c = config;
        return isRecording() && c.httpClient;
    }

    public static boolean isJdbcEnabled() {
        TapeConfig c = config;
        return isRecording() && c.jdbc;
    }

    public static boolean isFileEnabled() {
        TapeConfig c = config;
        return isRecording() && c.file;
    }

    public static boolean isMessageEnabled() {
        TapeConfig c = config;
        return isRecording() && c.message;
    }

    public static boolean isDebug() {
        TapeConfig c = config;
        return c != null && c.debug;
    }

    public static Path getRunDir() {
        return runDir;
    }

    public static TapeConfig getConfig() {
        return config;
    }

    public static void markHookInstalled() {
        HOOK_INSTALLED.set(true);
    }

    public static boolean isHookInstalled() {
        return HOOK_INSTALLED.get();
    }

    // ------------------------------------------------------------------ tracing / thread context

    public static String resolveTraceId(String incoming) {
        if (incoming != null) {
            String t = incoming.trim();
            if (!t.isEmpty()) {
                return t;
            }
        }
        return UUID.randomUUID().toString();
    }

    public static void pushTrace(String traceId) {
        TRACES.get().push(new TraceFrame(traceId, System.nanoTime()));
    }

    public static void popTrace() {
        Deque<TraceFrame> stack = TRACES.get();
        if (!stack.isEmpty()) {
            stack.pop();
        }
        if (stack.isEmpty()) {
            TRACES.remove();
        }
    }

    public static String currentTraceId() {
        TraceFrame f = TRACES.get().peek();
        return f == null ? null : f.traceId;
    }

    public static long currentTraceStartNanos() {
        TraceFrame f = TRACES.get().peek();
        return f == null ? 0L : f.startNanos;
    }

    public static boolean shouldRecordServer(String path) {
        TapeConfig c = config;
        if (c == null) {
            return false;
        }
        for (Pattern p : c.excludePatterns) {
            if (p.matcher(path == null ? "" : path).matches()) {
                return false;
            }
        }
        return true;
    }

    // ------------------------------------------------------------------ hook recursion guard

    public static boolean isSuppressed() {
        return SUPPRESS.get() > 0;
    }

    public static void pushSuppress() {
        SUPPRESS.set(SUPPRESS.get() + 1);
    }

    public static void popSuppress() {
        int next = SUPPRESS.get() - 1;
        if (next <= 0) {
            SUPPRESS.remove();
        } else {
            SUPPRESS.set(next);
        }
    }

    public static void adviceError(String where, Throwable t) {
        if (t == null) {
            return;
        }
        AtomicInteger c = ERROR_COUNTS.computeIfAbsent(where, k -> new AtomicInteger());
        int n = c.incrementAndGet();
        if (n > 3) {
            return;
        }
        System.err.println("[tape] internal error in " + where + ": " + t);
        TapeConfig cfg = config;
        if (cfg != null && cfg.debug) {
            t.printStackTrace(System.err);
        }
    }

    // ------------------------------------------------------------------ event writer

    private static void recordEvent(String category, String traceId, Map<String, Object> fields) {
        if (!started || closing) {
            return;
        }
        if (!COUNTS.containsKey(category)) {
            return;
        }
        Map<String, Object> event = new LinkedHashMap<>();
        event.put("seq", SEQ.getAndIncrement());
        event.put("type", EVENT_TYPES.get(category));
        event.put("traceId", traceId);
        event.put("timestamp", Instant.now().toString());
        event.putAll(fields);
        synchronized (STORE_LOCK) {
            try {
                if ("http-server".equals(category)) {
                    RequestBucket bucket = BUCKETS.get(traceId);
                    if (bucket == null) {
                        bucket = new RequestBucket(traceId);
                        BUCKETS.put(traceId, bucket);
                    } else if (bucket.serverEvent != null) {
                        // Same trace id reused by another inbound request: keep the old request file and start a fresh bucket.
                        writeBucket(bucket);
                        bucket = new RequestBucket(traceId);
                        BUCKETS.put(traceId, bucket);
                    }
                    bucket.serverEvent = event;
                    bucket.fileId = buildRequestFileId(event);
                    writeBucket(bucket);
                } else if (traceId != null) {
                    RequestBucket bucket = BUCKETS.get(traceId);
                    if (bucket == null) {
                        bucket = new RequestBucket(traceId);
                        BUCKETS.put(traceId, bucket);
                    }
                    bucket.events.add(event);
                    if (bucket.serverEvent != null) {
                        writeBucket(bucket);
                    }
                } else {
                    BACKGROUND.add(event);
                    writeBackground();
                }
                COUNTS.get(category).incrementAndGet();
            } catch (Throwable t) {
                adviceError("event writer " + category, t);
            }
        }
    }

    private static final class RequestBucket {
        final String traceId;
        Map<String, Object> serverEvent;
        String fileId;
        final List<Map<String, Object>> events = new ArrayList<>();

        RequestBucket(String traceId) {
            this.traceId = traceId;
        }
    }

    private static String buildRequestFileId(Map<String, Object> serverEvent) {
        Object request = serverEvent.get("request");
        String method = "";
        String path = "";
        if (request instanceof Map) {
            Map<?, ?> req = (Map<?, ?>) request;
            method = req.get("method") == null ? "" : String.valueOf(req.get("method")).toUpperCase(Locale.ROOT);
            path = req.get("path") == null ? "" : String.valueOf(req.get("path"));
        }
        String slug = path.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]+", "-").replaceAll("(^-+|-+$)", "");
        if (slug.isEmpty()) {
            slug = "root";
        }
        if (slug.length() > 60) {
            slug = slug.substring(0, 60).replaceAll("-+$", "");
        }
        long seq = serverEvent.get("seq") instanceof Number ? ((Number) serverEvent.get("seq")).longValue() : 0L;
        String methodPart = method.isEmpty() ? "HTTP" : method;
        return String.format("%04d-%s-%s", seq, methodPart, slug);
    }

    private static void writeBucket(RequestBucket bucket) {
        if (bucket.serverEvent == null || bucket.fileId == null) {
            return;
        }
        Map<String, Object> root = new LinkedHashMap<>();
        root.put("runId", runDir.getFileName().toString());
        root.put("requestId", bucket.fileId);
        root.put("traceId", bucket.serverEvent.get("traceId"));
        root.put("timestamp", bucket.serverEvent.get("timestamp"));
        root.put("durationMs", bucket.serverEvent.get("durationMs"));
        root.put("request", bucket.serverEvent.get("request"));
        root.put("response", bucket.serverEvent.get("response"));
        List<Map<String, Object>> sorted = new ArrayList<>(bucket.events);
        sorted.sort(Comparator.comparingLong(e -> e.get("seq") instanceof Number ? ((Number) e.get("seq")).longValue() : 0L));
        List<Map<String, Object>> sideEffects = new ArrayList<>();
        for (Map<String, Object> e : sorted) {
            Map<String, Object> copy = new LinkedHashMap<>(e);
            copy.remove("traceId");
            sideEffects.add(copy);
        }
        root.put("events", sideEffects);
        writePretty(runDir.resolve("requests").resolve(bucket.fileId + ".json"), root);
    }

    private static void writeBackground() {
        Map<String, Object> root = new LinkedHashMap<>();
        root.put("runId", runDir.getFileName().toString());
        List<Map<String, Object>> sorted = new ArrayList<>(BACKGROUND);
        sorted.sort(Comparator.comparingLong(e -> e.get("seq") instanceof Number ? ((Number) e.get("seq")).longValue() : 0L));
        root.put("events", sorted);
        writePretty(runDir.resolve("background.json"), root);
    }

    private static void flushStore() {
        synchronized (STORE_LOCK) {
            for (RequestBucket bucket : BUCKETS.values()) {
                if (bucket.serverEvent != null) {
                    writeBucket(bucket);
                } else {
                    BACKGROUND.addAll(bucket.events);
                }
            }
            if (!BACKGROUND.isEmpty()) {
                writeBackground();
            }
        }
    }

    private static void writePretty(Path file, Object value) {
        pushSuppress();
        try {
            Files.createDirectories(file.getParent());
            String json = TapeJson.stringify(value, true) + "\n";
            Path tmp = file.resolveSibling(file.getFileName().toString() + ".tmp");
            Files.writeString(tmp, json, StandardCharsets.UTF_8);
            try {
                Files.move(tmp, file, java.nio.file.StandardCopyOption.ATOMIC_MOVE,
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            } catch (AtomicMoveNotSupportedException e) {
                Files.move(tmp, file, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
        } catch (Throwable t) {
            adviceError("json writer " + file.getFileName(), t);
        } finally {
            popSuppress();
        }
    }

    // ------------------------------------------------------------------ payload / body helpers

    public static Map<String, Object> sanitizeHeaders(Map<String, String> raw) {
        Map<String, Object> out = new TreeMap<>();
        if (raw == null) {
            return out;
        }
        Set<String> redacted = config == null ? Collections.emptySet() : config.redactHeaders;
        for (Map.Entry<String, String> e : raw.entrySet()) {
            if (e.getKey() == null) {
                continue;
            }
            String key = e.getKey().toLowerCase(Locale.ROOT);
            String value = e.getValue() == null ? "" : e.getValue();
            out.put(key, redacted.contains(key) ? "<redacted>" : value);
        }
        return out;
    }

    /**
     * Encodes a payload. Inline keys: body, bodyEncoding, bodySize, bodySha256, bodyTruncated, bodyRef.
     * Payloads larger than maxInlineBytes are stored under blobs/ and referenced through bodyRef.
     */
    private static Map<String, Object> bodyFields(byte[] bytes, String contentType) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (bytes == null) {
            out.put("body", null);
            out.put("bodyEncoding", null);
            out.put("bodySize", null);
            out.put("bodySha256", null);
            out.put("bodyTruncated", false);
            out.put("bodyRef", null);
            return out;
        }
        boolean text = looksLikeText(bytes, contentType);
        String sha = sha256(bytes);
        int max = config == null ? 262144 : config.maxInlineBytes;
        out.put("bodyEncoding", text ? "text" : "base64");
        out.put("bodySize", bytes.length);
        out.put("bodySha256", sha);
        if (bytes.length > max) {
            out.put("body", null);
            out.put("bodyTruncated", true);
            out.put("bodyRef", writeBlob(bytes, sha));
        } else {
            out.put("body", text ? new String(bytes, StandardCharsets.UTF_8)
                    : Base64.getEncoder().encodeToString(bytes));
            out.put("bodyTruncated", false);
            out.put("bodyRef", null);
        }
        return out;
    }

    private static String writeBlob(byte[] bytes, String sha) {
        pushSuppress();
        try {
            Path dir = runDir.resolve("blobs");
            Files.createDirectories(dir);
            Path target = dir.resolve(sha + ".bin");
            if (!Files.exists(target)) {
                Files.write(target, bytes, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE);
            }
            return "blobs/" + sha + ".bin";
        } catch (Throwable t) {
            adviceError("blob write", t);
            return null;
        } finally {
            popSuppress();
        }
    }

    private static boolean looksLikeText(byte[] bytes, String contentType) {
        if (bytes.length == 0) {
            return true;
        }
        String ct = contentType == null ? "" : contentType.toLowerCase(Locale.ROOT).trim();
        if (ct.startsWith("image/") || ct.startsWith("audio/") || ct.startsWith("video/")
                || ct.startsWith("font/") || ct.contains("octet-stream") || ct.contains("pdf")
                || ct.contains("zip") || ct.contains("gzip") || ct.contains("protobuf")
                || ct.contains("ms-excel") || ct.contains("msword")) {
            return false;
        }
        CharsetDecoder decoder = StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT);
        try {
            decoder.decode(ByteBuffer.wrap(bytes));
        } catch (CharacterCodingException e) {
            return false;
        }
        for (byte b : bytes) {
            int v = b & 0xFF;
            if (v == 0) {
                return false;
            }
            if (v < 0x20 && v != '\t' && v != '\n' && v != '\r') {
                return false;
            }
            if (v == 0x7F) {
                return false;
            }
        }
        return true;
    }

    static String sha256(byte[] bytes) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return hex(md.digest(bytes));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    static String hex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            sb.append(Character.forDigit((b >> 4) & 0xF, 16));
            sb.append(Character.forDigit(b & 0xF, 16));
        }
        return sb.toString();
    }

    // ------------------------------------------------------------------ HTTP server

    public static void recordHttpServer(String traceId, long startNanos, String method, String path, String query,
                                        Map<String, String> requestHeaders, byte[] requestBody, String requestContentType,
                                        int status, Map<String, String> responseHeaders, byte[] responseBody,
                                        String responseContentType, Throwable error) {
        if (!started || closing) {
            return;
        }
        pushSuppress();
        try {
            Map<String, Object> request = new LinkedHashMap<>();
            request.put("method", method);
            request.put("path", path);
            request.put("query", query);
            request.put("headers", sanitizeHeaders(requestHeaders));
            request.putAll(bodyFields(requestBody, requestContentType));

            Map<String, Object> response = new LinkedHashMap<>();
            response.put("status", status);
            response.put("headers", sanitizeHeaders(responseHeaders));
            response.putAll(bodyFields(responseBody, responseContentType));
            response.put("error", errorText(error));

            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("durationMs", elapsedMillis(startNanos));
            fields.put("request", request);
            fields.put("response", response);
            recordEvent("http-server", traceId, fields);
        } catch (Throwable t) {
            adviceError("recordHttpServer", t);
        } finally {
            popSuppress();
        }
    }

    // ------------------------------------------------------------------ HTTP client

    public static void recordHttpClient(String traceId, long startNanos, String method, String url,
                                        Map<String, String> requestHeaders, byte[] requestBody,
                                        int status, Map<String, String> responseHeaders, byte[] responseBody,
                                        String error) {
        if (!started || closing) {
            return;
        }
        pushSuppress();
        try {
            Map<String, Object> request = new LinkedHashMap<>();
            request.put("method", method);
            request.put("url", url);
            request.put("headers", sanitizeHeaders(requestHeaders));
            request.putAll(bodyFields(requestBody, null));

            Map<String, Object> response = new LinkedHashMap<>();
            response.put("status", status);
            response.put("headers", sanitizeHeaders(responseHeaders));
            response.putAll(bodyFields(responseBody, null));
            response.put("error", error);

            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("durationMs", elapsedMillis(startNanos));
            fields.put("request", request);
            fields.put("response", response);
            recordEvent("http-client", traceId, fields);
        } catch (Throwable t) {
            adviceError("recordHttpClient", t);
        } finally {
            popSuppress();
        }
    }

    private static long elapsedMillis(long startNanos) {
        if (startNanos <= 0) {
            return 0L;
        }
        return Math.max(0L, (System.nanoTime() - startNanos) / 1_000_000L);
    }

    private static String errorText(Throwable t) {
        if (t == null) {
            return null;
        }
        String msg = t.getMessage();
        return t.getClass().getName() + (msg == null || msg.isEmpty() ? "" : ": " + msg);
    }

    // ------------------------------------------------------------------ SQL

    public static void recordSql(String traceId, long startNanos, String operation, String sql, List<Object> params,
                                 List<Map<String, Object>> rows, Integer updateCount, Boolean rowsTruncated,
                                 String error) {
        if (!started || closing) {
            return;
        }
        try {
            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("durationMs", elapsedMillis(startNanos));
            fields.put("operation", operation);
            fields.put("sql", sql);
            fields.put("params", params == null ? new ArrayList<>() : params);
            fields.put("rows", rows);
            fields.put("rowCount", rows == null ? null : rows.size());
            fields.put("rowsTruncated", Boolean.TRUE.equals(rowsTruncated));
            fields.put("updateCount", updateCount);
            fields.put("error", error);
            recordEvent("sql", traceId, fields);
        } catch (Throwable t) {
            adviceError("recordSql", t);
        }
    }

    // ------------------------------------------------------------------ message / event

    /**
     * Records a message/event send or publish: Kafka records, RabbitMQ messages, Spring application events,
     * JMS/MQ calls captured by custom integrations, etc. {@code payload} is encoded like HTTP/body content.
     */
    public static void recordMessage(String traceId, long startNanos, String channel, String operation,
                                     String target, Map<String, String> headers, String contentType,
                                     byte[] payload, String error) {
        if (!started || closing) {
            return;
        }
        try {
            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("durationMs", elapsedMillis(startNanos));
            fields.put("channel", channel);
            fields.put("operation", operation);
            fields.put("target", target);
            fields.put("headers", sanitizeHeaders(headers));
            Map<String, Object> body = bodyFields(payload, contentType);
            for (Map.Entry<String, Object> e : body.entrySet()) {
                String key = e.getKey();
                fields.put(key.equals("body") ? "payload" : "payload" + key.substring(4), e.getValue());
            }
            fields.put("error", error);
            recordEvent("message", traceId, fields);
        } catch (Throwable t) {
            adviceError("recordMessage", t);
        }
    }

    // ------------------------------------------------------------------ file I/O

    /** FileInputStream(File) opened: snapshot the file as it exists at open time. */
    public static void recordFileRead(String path) {
        if (!isFileEnabled() || isSuppressed() || path == null) {
            return;
        }
        pushSuppress();
        try {
            Path abs = Paths.get(path).toAbsolutePath().normalize();
            String logical = logicalPath(abs);
            if (logical == null) {
                return;
            }
            Map<String, Object> content = snapshotPath(abs);
            if (content == null) {
                return;
            }
            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("operation", "read");
            fields.put("path", logical);
            fields.putAll(content);
            recordEvent("file", currentTraceId(), fields);
        } catch (Throwable t) {
            adviceError("recordFileRead", t);
        } finally {
            popSuppress();
        }
    }

    /** Files.readAllBytes(Path) returned: record the bytes that were actually read. */
    public static void recordFileReadContent(String path, byte[] content) {
        if (!isFileEnabled() || isSuppressed() || path == null || content == null) {
            return;
        }
        pushSuppress();
        try {
            String logical = logicalPath(Paths.get(path).toAbsolutePath().normalize());
            if (logical == null) {
                return;
            }
            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("operation", "read");
            fields.put("path", logical);
            fields.putAll(contentFields(content));
            recordEvent("file", currentTraceId(), fields);
        } catch (Throwable t) {
            adviceError("recordFileReadContent", t);
        } finally {
            popSuppress();
        }
    }

    /** Files.write(Path, byte[], ...) completed: record the bytes that were written. */
    public static void recordFileWriteContent(String path, byte[] content) {
        if (!isFileEnabled() || isSuppressed() || path == null || content == null) {
            return;
        }
        pushSuppress();
        try {
            String logical = logicalPath(Paths.get(path).toAbsolutePath().normalize());
            if (logical == null) {
                return;
            }
            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("operation", "write");
            fields.put("path", logical);
            fields.putAll(contentFields(content));
            recordEvent("file", currentTraceId(), fields);
        } catch (Throwable t) {
            adviceError("recordFileWriteContent", t);
        } finally {
            popSuppress();
        }
    }

    /** FileOutputStream(File, boolean) constructed. */
    public static void onOutputStreamOpen(Object stream, String path) {
        if (!isFileEnabled() || isSuppressed() || stream == null || path == null) {
            return;
        }
        try {
            Path abs = Paths.get(path).toAbsolutePath().normalize();
            if (logicalPath(abs) == null) {
                return;
            }
            OPEN_STREAMS.put(stream, abs.toString());
        } catch (Throwable t) {
            adviceError("onOutputStreamOpen", t);
        }
    }

    /** FileOutputStream.close(): snapshot the final file content. */
    public static void onOutputStreamClose(Object stream) {
        if (!isFileEnabled() || isSuppressed() || stream == null) {
            return;
        }
        String openPath;
        try {
            openPath = OPEN_STREAMS.remove(stream);
        } catch (Throwable t) {
            return;
        }
        if (openPath == null) {
            return;
        }
        recordFileWriteSnapshot(openPath);
    }

    private static void recordFileWriteSnapshot(String absPath) {
        pushSuppress();
        try {
            Path abs = Paths.get(absPath).toAbsolutePath().normalize();
            String logical = logicalPath(abs);
            if (logical == null) {
                return;
            }
            Map<String, Object> content = snapshotPath(abs);
            if (content == null) {
                return;
            }
            Map<String, Object> fields = new LinkedHashMap<>();
            fields.put("operation", "write");
            fields.put("path", logical);
            fields.putAll(content);
            recordEvent("file", currentTraceId(), fields);
        } catch (Throwable t) {
            adviceError("recordFileWriteSnapshot", t);
        } finally {
            popSuppress();
        }
    }

    /**
     * Returns the path stored in events: relative to fileRoot when configured, otherwise absolute.
     * Returns null when the file is outside fileRoot or belongs to the tape run directory itself.
     */
    private static String logicalPath(Path abs) {
        TapeConfig c = config;
        if (c == null) {
            return null;
        }
        if (runDir != null && abs.startsWith(runDir)) {
            return null;
        }
        if (c.fileRoot != null) {
            if (!abs.startsWith(c.fileRoot)) {
                return null;
            }
            return c.fileRoot.relativize(abs).toString().replace('\\', '/');
        }
        return abs.toString().replace('\\', '/');
    }

    /** Content fields for bytes that are fully in memory. */
    private static Map<String, Object> contentFields(byte[] bytes) {
        Map<String, Object> out = new LinkedHashMap<>();
        int max = config == null ? 262144 : config.maxInlineBytes;
        boolean truncated = bytes.length > max;
        boolean text = looksLikeText(bytes, null);
        out.put("content", truncated ? null : (text ? new String(bytes, StandardCharsets.UTF_8)
                : Base64.getEncoder().encodeToString(bytes)));
        out.put("contentEncoding", truncated ? null : (text ? "text" : "base64"));
        out.put("contentSize", (long) bytes.length);
        out.put("contentSha256", sha256(bytes));
        out.put("contentTruncated", truncated);
        out.put("contentRef", null);
        return out;
    }

    /** Snapshot a regular file. Returns null for directories / special files / unreadable files. */
    private static Map<String, Object> snapshotPath(Path abs) {
        try {
            BasicFileAttributes attrs = Files.readAttributes(abs, BasicFileAttributes.class);
            if (!attrs.isRegularFile()) {
                return null;
            }
        } catch (Throwable t) {
            return null;
        }
        int max = config == null ? 262144 : config.maxInlineBytes;
        try (InputStream in = Files.newInputStream(abs)) {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            ByteArrayOutputStream head = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            long total = 0L;
            int n;
            while ((n = in.read(buf)) > 0) {
                md.update(buf, 0, n);
                if (head.size() < max) {
                    int take = Math.min(n, max - head.size());
                    head.write(buf, 0, take);
                }
                total += n;
            }
            boolean truncated = total > max;
            byte[] headBytes = head.toByteArray();
            Map<String, Object> out = new LinkedHashMap<>();
            boolean text = looksLikeText(headBytes, null);
            out.put("content", truncated ? null : (text ? new String(headBytes, StandardCharsets.UTF_8)
                    : Base64.getEncoder().encodeToString(headBytes)));
            out.put("contentEncoding", truncated ? null : (text ? "text" : "base64"));
            out.put("contentSize", total);
            out.put("contentSha256", hex(md.digest()));
            out.put("contentTruncated", truncated);
            out.put("contentRef", null);
            return out;
        } catch (Throwable t) {
            return null;
        }
    }

    private static final class TraceFrame {
        final String traceId;
        final long startNanos;

        TraceFrame(String traceId, long startNanos) {
            this.traceId = traceId;
            this.startNanos = startNanos;
        }
    }
}
