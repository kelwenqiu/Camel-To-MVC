package io.tape.runtime;

import java.lang.reflect.Array;
import java.math.BigDecimal;
import java.util.Map;

/** Tiny dependency-free JSON writer. The runtime is loaded by the bootstrap class loader. */
public final class TapeJson {

    private TapeJson() {
    }

    public static String stringify(Object value, boolean pretty) {
        StringBuilder sb = new StringBuilder(256);
        write(sb, value, pretty, 0);
        return sb.toString();
    }

    private static void write(StringBuilder sb, Object value, boolean pretty, int depth) {
        if (value == null) {
            sb.append("null");
        } else if (value instanceof String || value instanceof Character || value instanceof Enum<?>) {
            quote(sb, String.valueOf(value));
        } else if (value instanceof Boolean) {
            sb.append(value);
        } else if (value instanceof Number) {
            Number n = (Number) value;
            if ((n instanceof Double && (((Double) n).isNaN() || ((Double) n).isInfinite()))
                    || (n instanceof Float && (((Float) n).isNaN() || ((Float) n).isInfinite()))) {
                quote(sb, String.valueOf(n));
            } else if (n instanceof BigDecimal) {
                sb.append(((BigDecimal) n).toPlainString());
            } else {
                sb.append(n);
            }
        } else if (value instanceof Map<?, ?>) {
            Map<?, ?> map = (Map<?, ?>) value;
            sb.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> e : map.entrySet()) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                if (pretty) {
                    sb.append('\n');
                    indent(sb, depth + 1);
                }
                quote(sb, String.valueOf(e.getKey()));
                sb.append(pretty ? ": " : ":");
                write(sb, e.getValue(), pretty, depth + 1);
            }
            if (pretty && !map.isEmpty()) {
                sb.append('\n');
                indent(sb, depth);
            }
            sb.append('}');
        } else if (value instanceof Iterable<?>) {
            sb.append('[');
            boolean first = true;
            for (Object item : (Iterable<?>) value) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                if (pretty) {
                    sb.append('\n');
                    indent(sb, depth + 1);
                }
                write(sb, item, pretty, depth + 1);
            }
            if (pretty && !first) {
                sb.append('\n');
                indent(sb, depth);
            }
            sb.append(']');
        } else if (value.getClass().isArray()) {
            sb.append('[');
            int len = Array.getLength(value);
            for (int i = 0; i < len; i++) {
                if (i > 0) {
                    sb.append(',');
                }
                if (pretty) {
                    sb.append('\n');
                    indent(sb, depth + 1);
                }
                write(sb, Array.get(value, i), pretty, depth + 1);
            }
            if (pretty && len > 0) {
                sb.append('\n');
                indent(sb, depth);
            }
            sb.append(']');
        } else {
            quote(sb, String.valueOf(value));
        }
    }

    private static void indent(StringBuilder sb, int depth) {
        for (int i = 0; i < depth; i++) {
            sb.append("  ");
        }
    }

    public static void quote(StringBuilder sb, String s) {
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"':
                    sb.append("\\\"");
                    break;
                case '\\':
                    sb.append("\\\\");
                    break;
                case '\n':
                    sb.append("\\n");
                    break;
                case '\r':
                    sb.append("\\r");
                    break;
                case '\t':
                    sb.append("\\t");
                    break;
                case '\b':
                    sb.append("\\b");
                    break;
                case '\f':
                    sb.append("\\f");
                    break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        sb.append('"');
    }
}
