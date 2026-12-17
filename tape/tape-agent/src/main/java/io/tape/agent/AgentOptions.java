package io.tape.agent;

import java.io.IOException;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Properties;

/** Parses agent options: "key=value,key=value", "@/path/to/tape.properties", plus tape.* system properties. */
final class AgentOptions {

    private static final String[] KEYS = {
            "dir", "run", "enabled", "httpServer", "httpClient", "jdbc", "file",
            "message", "maxInlineBytes", "maxSqlRows", "fileRoot", "redactHeaders", "excludePaths", "debug"
    };

    private AgentOptions() {
    }

    static Map<String, String> parse(String args) throws IOException {
        Map<String, String> options = new LinkedHashMap<>();
        if (args != null && !args.trim().isEmpty()) {
            String trimmed = args.trim();
            if (trimmed.startsWith("@")) {
                Path file = Paths.get(trimmed.substring(1).trim());
                Properties props = new Properties();
                try (Reader reader = Files.newBufferedReader(file, StandardCharsets.UTF_8)) {
                    props.load(reader);
                }
                for (String name : props.stringPropertyNames()) {
                    options.put(name.trim(), props.getProperty(name).trim());
                }
            } else {
                for (String token : trimmed.split(",")) {
                    String t = token.trim();
                    if (t.isEmpty()) {
                        continue;
                    }
                    int eq = t.indexOf('=');
                    if (eq > 0) {
                        options.put(t.substring(0, eq).trim(), t.substring(eq + 1).trim());
                    } else {
                        options.put(t, "true");
                    }
                }
            }
        }
        for (String key : KEYS) {
            String override = System.getProperty("tape." + key);
            if (override != null) {
                options.put(key, override.trim());
            }
        }
        return options;
    }
}
