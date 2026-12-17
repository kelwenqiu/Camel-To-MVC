package io.tape.agent;

import io.tape.runtime.TapeConfig;
import io.tape.runtime.TapeRuntime;

import java.lang.reflect.Array;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.net.URI;
import java.net.URL;
import java.sql.CallableStatement;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.Statement;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.GregorianCalendar;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * JDBC recorder implemented with dynamic proxies. TapeAgent wraps the Connection returned by any
 * java.sql.Driver#connect; every Statement / PreparedStatement / CallableStatement / ResultSet created from
 * that Connection is wrapped as well. Only java.sql / java.lang.reflect types are referenced so this class
 * can live on the bootstrap class path.
 */
public final class TapeJdbc {

    private TapeJdbc() {
    }

    public static Connection wrap(Connection connection) {
        if (connection == null || !TapeRuntime.isJdbcEnabled()) {
            return connection;
        }
        try {
            if (Proxy.isProxyClass(connection.getClass())) {
                InvocationHandler existing = Proxy.getInvocationHandler(connection);
                if (existing instanceof JdbcConnectionHandler) {
                    return connection;
                }
            }
            return (Connection) Proxy.newProxyInstance(Connection.class.getClassLoader(),
                    new Class<?>[]{Connection.class}, new JdbcConnectionHandler(connection));
        } catch (Throwable t) {
            TapeRuntime.adviceError("wrap JDBC connection", t);
            return connection;
        }
    }

    /** Converts JDBC values into stable JSON-friendly values for events and diffing. */
    static Object normalizeSqlValue(Object value) {
        if (value == null || value instanceof String || value instanceof Boolean) {
            return value;
        }
        if (value instanceof BigDecimal || value instanceof BigInteger || value instanceof Integer
                || value instanceof Long || value instanceof Short || value instanceof Byte) {
            return value;
        }
        if (value instanceof Double) {
            double d = (Double) value;
            return (Double.isNaN(d) || Double.isInfinite(d)) ? String.valueOf(d) : value;
        }
        if (value instanceof Float) {
            float f = (Float) value;
            return (Float.isNaN(f) || Float.isInfinite(f)) ? String.valueOf(f) : value;
        }
        if (value instanceof byte[]) {
            return Base64.getEncoder().encodeToString((byte[]) value);
        }
        if (value instanceof java.sql.Timestamp || value instanceof java.sql.Date || value instanceof java.sql.Time) {
            return value.toString();
        }
        if (value instanceof java.util.Date) {
            return new java.sql.Timestamp(((java.util.Date) value).getTime()).toString();
        }
        if (value instanceof GregorianCalendar) {
            return new java.sql.Timestamp(((GregorianCalendar) value).getTimeInMillis()).toString();
        }
        if (value instanceof Character) {
            return String.valueOf(value);
        }
        if (value instanceof Number) {
            return value;
        }
        if (value instanceof URI || value instanceof URL || value instanceof UUID
                || value instanceof Instant || value instanceof java.time.temporal.TemporalAccessor) {
            return value.toString();
        }
        if (value instanceof java.sql.Clob) {
            return "<clob>";
        }
        if (value instanceof java.sql.Blob) {
            return "<blob>";
        }
        if (value instanceof java.sql.Array) {
            try {
                Object arr = ((java.sql.Array) value).getArray();
                if (arr instanceof Object[]) {
                    List<Object> list = new ArrayList<>();
                    for (Object o : (Object[]) arr) {
                        list.add(normalizeSqlValue(o));
                    }
                    return list;
                }
                if (arr != null && arr.getClass().isArray()) {
                    int len = Array.getLength(arr);
                    List<Object> list = new ArrayList<>(len);
                    for (int i = 0; i < len; i++) {
                        list.add(normalizeSqlValue(Array.get(arr, i)));
                    }
                    return list;
                }
                return arr == null ? null : String.valueOf(arr);
            } catch (Throwable t) {
                return "<array>";
            }
        }
        return String.valueOf(value);
    }

    static Object objectMethod(Object proxy, Method method, Object[] args, Object target) {
        String name = method.getName();
        if ("equals".equals(name)) {
            return proxy == (args == null || args.length == 0 ? null : args[0]);
        }
        if ("hashCode".equals(name)) {
            return System.identityHashCode(proxy);
        }
        if ("toString".equals(name)) {
            return "TapeProxy[" + target + "]";
        }
        return null;
    }

    static Object invoke(Object target, Method method, Object[] args) throws Throwable {
        try {
            return method.invoke(target, args);
        } catch (InvocationTargetException e) {
            throw e.getCause() == null ? e : e.getCause();
        }
    }

    static String errorText(Throwable t) {
        if (t == null) {
            return null;
        }
        String msg = t.getMessage();
        return t.getClass().getName() + (msg == null || msg.isEmpty() ? "" : ": " + msg);
    }

    static Statement wrapStatement(Statement statement, Class<?> iface, String sql, boolean prepared) {
        if (statement == null) {
            return null;
        }
        return (Statement) Proxy.newProxyInstance(Statement.class.getClassLoader(), new Class<?>[]{iface},
                new JdbcStatementHandler(statement, sql, prepared));
    }

    static ResultSet wrapResultSet(ResultSet resultSet, JdbcExecution execution) {
        if (resultSet == null) {
            return null;
        }
        return (ResultSet) Proxy.newProxyInstance(ResultSet.class.getClassLoader(), new Class<?>[]{ResultSet.class},
                new JdbcResultSetHandler(resultSet, execution));
    }
}

final class JdbcConnectionHandler implements InvocationHandler {
    private final Connection delegate;

    JdbcConnectionHandler(Connection delegate) {
        this.delegate = delegate;
    }

    @Override
    public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
        if (method.getDeclaringClass() == Object.class) {
            return TapeJdbc.objectMethod(proxy, method, args, delegate);
        }
        String name = method.getName();
        if ("prepareStatement".equals(name) && args != null && args.length > 0 && args[0] instanceof String) {
            PreparedStatement ps = (PreparedStatement) TapeJdbc.invoke(delegate, method, args);
            return TapeJdbc.wrapStatement(ps, PreparedStatement.class, (String) args[0], true);
        }
        if ("prepareCall".equals(name) && args != null && args.length > 0 && args[0] instanceof String) {
            CallableStatement cs = (CallableStatement) TapeJdbc.invoke(delegate, method, args);
            return TapeJdbc.wrapStatement(cs, CallableStatement.class, (String) args[0], true);
        }
        if ("createStatement".equals(name)) {
            Statement st = (Statement) TapeJdbc.invoke(delegate, method, args);
            return TapeJdbc.wrapStatement(st, Statement.class, null, false);
        }
        if ("unwrap".equals(name) && args != null && args.length == 1 && args[0] instanceof Class<?>) {
            if (((Class<?>) args[0]).isInstance(proxy)) {
                return proxy;
            }
        }
        if ("isWrapperFor".equals(name) && args != null && args.length == 1 && args[0] instanceof Class<?>) {
            if (((Class<?>) args[0]).isInstance(proxy)) {
                return true;
            }
        }
        return TapeJdbc.invoke(delegate, method, args);
    }
}

final class JdbcExecution {
    final String sql;
    final List<Object> params;
    final long startNanos;
    final List<Map<String, Object>> rows = new ArrayList<>();
    boolean truncated;
    boolean flushed;

    JdbcExecution(String sql, List<Object> params, long startNanos) {
        this.sql = sql;
        this.params = params;
        this.startNanos = startNanos;
    }
}

final class JdbcStatementHandler implements InvocationHandler {
    private static final Set<String> STREAM_TYPES = new HashSet<>(Arrays.asList(
            "setBinaryStream", "setAsciiStream", "setUnicodeStream", "setCharacterStream",
            "setBlob", "setClob", "setNClob", "setSQLXML", "setRef"));

    private final Statement delegate;
    private final String preparedSql;
    private final boolean prepared;
    private final LinkedHashMap<Integer, Object> params = new LinkedHashMap<>();
    private final List<Map<Integer, Object>> batchParams = new ArrayList<>();
    private final List<String> batchSqls = new ArrayList<>();

    JdbcStatementHandler(Statement delegate, String sql, boolean prepared) {
        this.delegate = delegate;
        this.preparedSql = sql;
        this.prepared = prepared;
    }

    private List<Object> paramList() {
        List<Object> out = new ArrayList<>(params.size());
        for (Map.Entry<Integer, Object> e : params.entrySet()) {
            out.add(e.getValue());
        }
        return out;
    }

    private String sqlFrom(Object[] args) {
        if (prepared) {
            return preparedSql;
        }
        if (args != null && args.length > 0 && args[0] instanceof String) {
            return (String) args[0];
        }
        return null;
    }

    @Override
    public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
        if (method.getDeclaringClass() == Object.class) {
            return TapeJdbc.objectMethod(proxy, method, args, delegate);
        }
        String name = method.getName();

        // PreparedStatement parameter setters
        if (name.startsWith("set") && args != null && args.length >= 2 && args[0] instanceof Integer) {
            int index = (Integer) args[0];
            Object value = args[1];
            if (STREAM_TYPES.contains(name) || value instanceof java.io.InputStream
                    || value instanceof java.io.Reader) {
                params.put(index, "<stream>");
            } else {
                params.put(index, TapeJdbc.normalizeSqlValue(value));
            }
            return TapeJdbc.invoke(delegate, method, args);
        }
        if ("clearParameters".equals(name)) {
            params.clear();
            return TapeJdbc.invoke(delegate, method, args);
        }
        if ("addBatch".equals(name)) {
            Object r = TapeJdbc.invoke(delegate, method, args);
            if (prepared) {
                batchParams.add(new LinkedHashMap<>(params));
            } else if (args != null && args.length > 0 && args[0] instanceof String) {
                batchSqls.add((String) args[0]);
            }
            return r;
        }

        if ("executeQuery".equals(name)) {
            String sql = sqlFrom(args);
            List<Object> p = paramList();
            long start = System.nanoTime();
            try {
                ResultSet rs = (ResultSet) TapeJdbc.invoke(delegate, method, args);
                return TapeJdbc.wrapResultSet(rs, new JdbcExecution(sql, p, start));
            } catch (Throwable t) {
                TapeRuntime.recordSql(TapeRuntime.currentTraceId(), start, "query", sql, p, null, null, false,
                        TapeJdbc.errorText(t));
                throw t;
            }
        }
        if ("executeUpdate".equals(name) || "executeLargeUpdate".equals(name)) {
            String sql = sqlFrom(args);
            List<Object> p = paramList();
            long start = System.nanoTime();
            try {
                Object result = TapeJdbc.invoke(delegate, method, args);
                int count = result instanceof Number ? ((Number) result).intValue() : 0;
                TapeRuntime.recordSql(TapeRuntime.currentTraceId(), start, "update", sql, p, null, count, false, null);
                return result;
            } catch (Throwable t) {
                TapeRuntime.recordSql(TapeRuntime.currentTraceId(), start, "update", sql, p, null, null, false,
                        TapeJdbc.errorText(t));
                throw t;
            }
        }
        if ("execute".equals(name)) {
            String sql = sqlFrom(args);
            List<Object> p = paramList();
            long start = System.nanoTime();
            try {
                Object result = TapeJdbc.invoke(delegate, method, args);
                TapeRuntime.recordSql(TapeRuntime.currentTraceId(), start, "execute", sql, p, null, null, false, null);
                return result;
            } catch (Throwable t) {
                TapeRuntime.recordSql(TapeRuntime.currentTraceId(), start, "execute", sql, p, null, null, false,
                        TapeJdbc.errorText(t));
                throw t;
            }
        }
        if ("executeBatch".equals(name) || "executeLargeBatch".equals(name)) {
            String sql = prepared ? preparedSql : String.join("; ", batchSqls);
            List<Object> p = new ArrayList<>();
            for (Map<Integer, Object> bp : batchParams) {
                p.add(new ArrayList<>(bp.values()));
            }
            long start = System.nanoTime();
            try {
                Object result = TapeJdbc.invoke(delegate, method, args);
                int total = 0;
                if (result instanceof int[]) {
                    for (int v : (int[]) result) {
                        total += v;
                    }
                } else if (result instanceof long[]) {
                    for (long v : (long[]) result) {
                        total += (int) v;
                    }
                }
                batchParams.clear();
                batchSqls.clear();
                TapeRuntime.recordSql(TapeRuntime.currentTraceId(), start, "batch", sql, p, null, total, false, null);
                return result;
            } catch (Throwable t) {
                TapeRuntime.recordSql(TapeRuntime.currentTraceId(), start, "batch", sql, p, null, null, false,
                        TapeJdbc.errorText(t));
                throw t;
            }
        }
        if ("unwrap".equals(name) && args != null && args.length == 1 && args[0] instanceof Class<?>) {
            if (((Class<?>) args[0]).isInstance(proxy)) {
                return proxy;
            }
        }
        if ("isWrapperFor".equals(name) && args != null && args.length == 1 && args[0] instanceof Class<?>) {
            if (((Class<?>) args[0]).isInstance(proxy)) {
                return true;
            }
        }
        return TapeJdbc.invoke(delegate, method, args);
    }
}

final class JdbcResultSetHandler implements InvocationHandler {
    private static final Set<String> VALUE_GETTERS = new HashSet<>(Arrays.asList(
            "getObject", "getString", "getNString", "getInt", "getLong", "getShort", "getByte", "getBoolean",
            "getFloat", "getDouble", "getBigDecimal", "getBytes", "getDate", "getTime", "getTimestamp",
            "getURL", "getArray", "getNClob", "getRowId", "getSQLXML", "getBlob", "getClob"));

    private final ResultSet delegate;
    private final JdbcExecution execution;
    private String[] labels;
    private Map<String, Object> currentRow;

    JdbcResultSetHandler(ResultSet delegate, JdbcExecution execution) {
        this.delegate = delegate;
        this.execution = execution;
    }

    private String labelFor(Object column) {
        if (column instanceof String) {
            return (String) column;
        }
        if (column instanceof Integer) {
            int idx = (Integer) column;
            if (labels == null) {
                labels = new String[0];
                try {
                    ResultSetMetaData md = delegate.getMetaData();
                    int count = md.getColumnCount();
                    labels = new String[count + 1];
                    for (int i = 1; i <= count; i++) {
                        String label = null;
                        try {
                            label = md.getColumnLabel(i);
                        } catch (Throwable ignored) {
                            // fall through
                        }
                        if (label == null || label.isEmpty()) {
                            label = md.getColumnName(i);
                        }
                        labels[i] = label == null || label.isEmpty() ? "column_" + i : label;
                    }
                } catch (Throwable t) {
                    TapeRuntime.adviceError("read ResultSetMetaData", t);
                }
            }
            if (idx >= 1 && idx < labels.length) {
                return labels[idx];
            }
            return "column_" + idx;
        }
        return "column";
    }

    /** Called when moving past a row: stores the captured current row in the execution. */
    private void finishRow() {
        if (currentRow != null) {
            execution.rows.add(currentRow);
            currentRow = null;
        }
    }

    private void flush() {
        if (execution.flushed) {
            return;
        }
        finishRow();
        execution.flushed = true;
        TapeRuntime.recordSql(TapeRuntime.currentTraceId(), execution.startNanos, "query", execution.sql,
                execution.params, execution.rows, null, execution.truncated, null);
    }

    @Override
    public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
        if (method.getDeclaringClass() == Object.class) {
            return TapeJdbc.objectMethod(proxy, method, args, delegate);
        }
        String name = method.getName();
        if ("next".equals(name)) {
            boolean more = (Boolean) TapeJdbc.invoke(delegate, method, args);
            finishRow();
            if (more) {
                TapeConfig cfg = TapeRuntime.getConfig();
                int max = cfg == null ? 10000 : cfg.maxSqlRows;
                if (execution.rows.size() < max) {
                    currentRow = new LinkedHashMap<>();
                } else {
                    currentRow = null;
                    execution.truncated = true;
                }
            } else {
                flush();
            }
            return more;
        }
        if (VALUE_GETTERS.contains(name)) {
            Object value = TapeJdbc.invoke(delegate, method, args);
            if (currentRow != null && args != null && args.length > 0) {
                String label = labelFor(args[0]);
                currentRow.put(label, TapeJdbc.normalizeSqlValue(value));
            }
            return value;
        }
        if ("close".equals(name)) {
            try {
                return TapeJdbc.invoke(delegate, method, args);
            } finally {
                flush();
            }
        }
        if ("unwrap".equals(name) && args != null && args.length == 1 && args[0] instanceof Class<?>) {
            if (((Class<?>) args[0]).isInstance(proxy)) {
                return proxy;
            }
        }
        if ("isWrapperFor".equals(name) && args != null && args.length == 1 && args[0] instanceof Class<?>) {
            if (((Class<?>) args[0]).isInstance(proxy)) {
                return true;
            }
        }
        return TapeJdbc.invoke(delegate, method, args);
    }
}
