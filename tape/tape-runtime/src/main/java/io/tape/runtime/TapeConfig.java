package io.tape.runtime;

import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.regex.PatternSyntaxException;

/** Immutable runtime configuration parsed from agent options and tape.* system properties. */
public final class TapeConfig {

    public static final String VERSION = "0.1.0";
    private static final String DEFAULT_REDACT = "authorization,cookie,set-cookie,proxy-authorization";

    public final String outputDir;
    public final String runId;
    public final boolean enabled;
    public final boolean httpServer;
    public final boolean httpClient;
    public final boolean jdbc;
    public final boolean file;
    public final boolean message;
    public final int maxInlineBytes;
    public final int maxSqlRows;
    public final Path fileRoot;
    public final Set<String> redactHeaders;
    public final List<String> excludePaths;
    public final List<Pattern> excludePatterns;
    public final boolean debug;

    public TapeConfig(Map<String, String> options) {
        this.outputDir = str(options, "dir", "./tape-runs");
        String run = options.get("run");
        this.runId = (run == null || run.trim().isEmpty()) ? null : run.trim();
        this.enabled = bool(options, "enabled", true);
        this.httpServer = bool(options, "httpServer", true);
        this.httpClient = bool(options, "httpClient", true);
        this.jdbc = bool(options, "jdbc", true);
        this.file = bool(options, "file", true);
        this.message = bool(options, "message", true);
        this.maxInlineBytes = Math.max(0, intVal(options, "maxInlineBytes", 262144));
        this.maxSqlRows = Math.max(1, intVal(options, "maxSqlRows", 10000));
        String root = options.get("fileRoot");
        this.fileRoot = (root == null || root.trim().isEmpty()) ? null
                : Paths.get(root.trim()).toAbsolutePath().normalize();
        String redact = options.containsKey("redactHeaders") ? options.get("redactHeaders") : DEFAULT_REDACT;
        Set<String> redacted = new LinkedHashSet<>();
        if (redact != null) {
            for (String h : redact.split(",")) {
                if (!h.trim().isEmpty()) {
                    redacted.add(h.trim().toLowerCase(Locale.ROOT));
                }
            }
        }
        this.redactHeaders = redacted;
        String exclude = options.getOrDefault("excludePaths", "");
        List<String> excludes = new ArrayList<>();
        List<Pattern> patterns = new ArrayList<>();
        if (!exclude.trim().isEmpty()) {
            for (String regex : exclude.split(",")) {
                String r = regex.trim();
                if (!r.isEmpty()) {
                    excludes.add(r);
                    try {
                        patterns.add(Pattern.compile(r));
                    } catch (PatternSyntaxException e) {
                        System.err.println("[tape] ignoring invalid excludePaths regex: " + r);
                    }
                }
            }
        }
        this.excludePaths = excludes;
        this.excludePatterns = patterns;
        this.debug = bool(options, "debug", false);
    }

    public Map<String, Object> toManifestMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("outputDir", outputDir);
        m.put("requestedRunId", runId);
        m.put("enabled", enabled);
        m.put("httpServer", httpServer);
        m.put("httpClient", httpClient);
        m.put("jdbc", jdbc);
        m.put("file", file);
        m.put("message", message);
        m.put("maxInlineBytes", maxInlineBytes);
        m.put("maxSqlRows", maxSqlRows);
        m.put("fileRoot", fileRoot == null ? null : fileRoot.toString());
        m.put("redactHeaders", new ArrayList<>(redactHeaders));
        m.put("excludePaths", new ArrayList<>(excludePaths));
        return m;
    }

    private static String str(Map<String, String> map, String key, String def) {
        String v = map.get(key);
        return (v == null || v.trim().isEmpty()) ? def : v.trim();
    }

    private static boolean bool(Map<String, String> map, String key, boolean def) {
        String v = map.get(key);
        if (v == null || v.trim().isEmpty()) {
            return def;
        }
        return Arrays.asList("true", "1", "yes", "on").contains(v.trim().toLowerCase(Locale.ROOT));
    }

    private static int intVal(Map<String, String> map, String key, int def) {
        String v = map.get(key);
        if (v == null || v.trim().isEmpty()) {
            return def;
        }
        try {
            return Integer.parseInt(v.trim());
        } catch (NumberFormatException e) {
            return def;
        }
    }
}
