package io.tape.agent;

import io.tape.runtime.TapeRuntime;

import java.io.ByteArrayOutputStream;
import java.io.FilterInputStream;
import java.io.FilterOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Array;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Proxy;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Outbound HTTP capture for Spring's RestTemplate.doExecute(URI, HttpMethod, RequestCallback, ResponseExtractor).
 *
 * <p>Both the RequestCallback and the ResponseExtractor are replaced with java.lang.reflect.Proxy instances.
 * The request proxy tees the bytes written to ClientHttpRequest#getBody(); the response proxy tees the bytes
 * read from ClientHttpResponse#getBody(). The real Spring classes are never referenced at compile time, so
 * this support class can be loaded by the agent class loader and still work with Spring Boot fat jars.</p>
 */
public final class TapeRestTemplateSupport {

    private TapeRestTemplateSupport() {
    }

    private static final ConcurrentHashMap<Class<?>, Boolean> FIVE_ARG_OVERLOAD = new ConcurrentHashMap<>();
    /** Depth of active RestTemplate captures on this thread; prevents the generic ClientHttpRequest hook from double-recording. */
    private static final ThreadLocal<Integer> ACTIVE_DEPTH = ThreadLocal.withInitial(() -> 0);

    static boolean isCapturing() {
        return ACTIVE_DEPTH.get() > 0;
    }

    /**
     * Spring 6.1 added a 5-arg doExecute(URI, String, HttpMethod, RequestCallback, ResponseExtractor) and the
     * 4-arg overload simply delegates to it. To avoid recording twice, the 4-arg advice only records when the
     * 5-arg overload does not exist (Spring 5.x).
     */
    public static Object[] begin4(Object self, Object url, Object method, Object callback, Object extractor) {
        if (self != null) {
            boolean hasFive = FIVE_ARG_OVERLOAD.computeIfAbsent(self.getClass(), TapeRestTemplateSupport::declaresFiveArg);
            if (hasFive) {
                return null;
            }
        }
        return beginInternal(url, null, method, callback, extractor);
    }

    /** Advice entry for the 5-arg doExecute overload (Spring 6.1+). */
    public static Object[] begin5(Object url, Object uriTemplate, Object method, Object callback, Object extractor) {
        return beginInternal(url, uriTemplate, method, callback, extractor);
    }

    private static boolean declaresFiveArg(Class<?> type) {
        for (Class<?> c = type; c != null && c != Object.class; c = c.getSuperclass()) {
            for (java.lang.reflect.Method m : c.getDeclaredMethods()) {
                if ("doExecute".equals(m.getName()) && m.getParameterCount() == 5) {
                    return true;
                }
            }
        }
        return false;
    }

    /** Returns {wrappedCallback, wrappedExtractor, capture} or null when the call is not recorded. */
    private static Object[] beginInternal(Object urlObject, Object uriTemplateObject, Object methodObject,
                                          Object callback, Object extractor) {
        if (callback == null || !TapeRuntime.isHttpClientEnabled()) {
            return null;
        }
        String url = urlObject != null ? String.valueOf(urlObject)
                : (uriTemplateObject != null ? String.valueOf(uriTemplateObject) : "");
        String method = methodObject == null ? "" : String.valueOf(methodObject);
        ACTIVE_DEPTH.set(ACTIVE_DEPTH.get() + 1);
        Capture capture = new Capture(url, method, TapeRuntime.currentTraceId());
        Object wrappedCallback;
        try {
            wrappedCallback = capture.wrapCallback(callback);
        } catch (Throwable t) {
            ACTIVE_DEPTH.set(Math.max(0, ACTIVE_DEPTH.get() - 1));
            TapeRuntime.adviceError("wrap RestTemplate RequestCallback", t);
            return null;
        }
        Object wrappedExtractor = extractor;
        if (extractor != null) {
            try {
                wrappedExtractor = capture.wrapExtractor(extractor);
            } catch (Throwable t) {
                capture.error = "tape failed to wrap ResponseExtractor: " + errorText(t);
                TapeRuntime.adviceError("wrap RestTemplate ResponseExtractor", t);
            }
        }
        return new Object[]{wrappedCallback, wrappedExtractor, capture};
    }

    public static void finish(Object captureObject, Throwable thrown) {
        try {
            if (captureObject instanceof Capture) {
                ((Capture) captureObject).finish(thrown);
            }
        } finally {
            int next = ACTIVE_DEPTH.get() - 1;
            if (next <= 0) {
                ACTIVE_DEPTH.remove();
            } else {
                ACTIVE_DEPTH.set(next);
            }
        }
    }

    static final class Capture {
        private final String url;
        private final String method;
        private final String traceId;
        private final long startNanos = System.nanoTime();

        private volatile Map<String, String> requestHeaders;
        private volatile byte[] requestBody;
        private volatile int responseStatus = -1;
        private volatile Map<String, String> responseHeaders;
        private volatile byte[] responseBody;
        private volatile boolean responseCaptured;
        private volatile String error;
        private boolean finished;

        Capture(String url, String method, String traceId) {
            this.url = url;
            this.method = method;
            this.traceId = traceId;
        }

        Object wrapCallback(Object callback) throws Exception {
            Class<?> iface = TapeReflect.loadClass(
                    "org.springframework.web.client.RequestCallback", callback.getClass().getClassLoader());
            InvocationHandler handler = (proxy, method, args) -> {
                if (method.getDeclaringClass() == Object.class) {
                    return proxyObjectMethod(proxy, method, args, callback);
                }
                if ("doWithRequest".equals(method.getName()) && args != null && args.length == 1 && args[0] != null) {
                    RequestTee tee;
                    try {
                        tee = new RequestTee(args[0]);
                    } catch (Throwable t) {
                        TapeRuntime.adviceError("wrap ClientHttpRequest", t);
                        return TapeReflect.call(callback, method.getName(), args);
                    }
                    try {
                        Object result = TapeReflect.call(callback, method.getName(), tee.proxy);
                        try {
                            captureRequest(tee);
                        } catch (Throwable t) {
                            TapeRuntime.adviceError("capture RestTemplate request", t);
                        }
                        return result;
                    } catch (Throwable t) {
                        try {
                            captureRequest(tee);
                        } catch (Throwable ignored) {
                            // best effort
                        }
                        throw t;
                    }
                }
                return TapeReflect.call(callback, method.getName(), args == null ? new Object[0] : args);
            };
            return Proxy.newProxyInstance(iface.getClassLoader(), new Class<?>[]{iface}, handler);
        }

        Object wrapExtractor(Object extractor) throws Exception {
            Class<?> iface = TapeReflect.loadClass(
                    "org.springframework.web.client.ResponseExtractor", extractor.getClass().getClassLoader());
            InvocationHandler handler = (proxy, method, args) -> {
                if (method.getDeclaringClass() == Object.class) {
                    return proxyObjectMethod(proxy, method, args, extractor);
                }
                if ("extractData".equals(method.getName()) && args != null && args.length == 1 && args[0] != null) {
                    ResponseTee tee;
                    try {
                        tee = new ResponseTee(args[0]);
                    } catch (Throwable t) {
                        TapeRuntime.adviceError("wrap ClientHttpResponse", t);
                        return TapeReflect.call(extractor, method.getName(), args);
                    }
                    captureResponseHead(tee.proxy);
                    try {
                        Object result = TapeReflect.call(extractor, method.getName(), tee.proxy);
                        captureResponseBody(tee, true);
                        return result;
                    } catch (Throwable t) {
                        try {
                            captureResponseBody(tee, false);
                        } catch (Throwable ignored) {
                            // best effort
                        }
                        error = errorText(t);
                        throw t;
                    }
                }
                return TapeReflect.call(extractor, method.getName(), args == null ? new Object[0] : args);
            };
            return Proxy.newProxyInstance(iface.getClassLoader(), new Class<?>[]{iface}, handler);
        }

        private void captureRequest(RequestTee tee) throws Throwable {
            try {
                requestHeaders = headersToMap(TapeReflect.call(tee.original, "getHeaders"));
            } catch (Throwable t) {
                TapeRuntime.adviceError("capture outbound request headers", t);
            }
            requestBody = tee.buffer.toByteArray();
        }

        private void captureResponseHead(Object response) {
            int status = -1;
            try {
                status = statusCode(TapeReflect.call(response, "getStatusCode"));
            } catch (Throwable t) {
                try {
                    Object raw = TapeReflect.call(response, "getRawStatusCode");
                    if (raw instanceof Number) {
                        status = ((Number) raw).intValue();
                    }
                } catch (Throwable ignored) {
                    // leave -1
                }
            }
            responseStatus = status;
            try {
                responseHeaders = headersToMap(TapeReflect.call(response, "getHeaders"));
            } catch (Throwable t) {
                TapeRuntime.adviceError("capture outbound response headers", t);
            }
        }

        private void captureResponseBody(ResponseTee tee, boolean complete) {
            responseBody = tee.buffer.toByteArray();
            if (complete) {
                responseCaptured = true;
            }
        }

        void finish(Throwable thrown) {
            synchronized (this) {
                if (finished) {
                    return;
                }
                finished = true;
            }
            String err = error;
            if (thrown != null) {
                err = errorText(thrown);
            }
            if (!responseCaptured && err == null) {
                err = "response was not captured (no ResponseExtractor or response body was not extracted)";
            }
            try {
                TapeRuntime.recordHttpClient(traceId, startNanos, method, url, requestHeaders, requestBody,
                        responseStatus, responseHeaders, responseCaptured ? responseBody : null, err);
            } catch (Throwable t) {
                TapeRuntime.adviceError("record RestTemplate call", t);
            }
        }
    }

    /** Wraps a ClientHttpRequest so getBody() returns a tee stream. */
    private static final class RequestTee {
        final Object original;
        final ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        final Object proxy;
        private OutputStream teeBody;

        RequestTee(Object original) throws Exception {
            this.original = original;
            Class<?> iface = TapeReflect.loadClass(
                    "org.springframework.http.client.ClientHttpRequest", original.getClass().getClassLoader());
            InvocationHandler handler = (proxy, method, args) -> {
                if (method.getDeclaringClass() == Object.class) {
                    return proxyObjectMethod(proxy, method, args, original);
                }
                if ("getBody".equals(method.getName()) && (args == null || args.length == 0)) {
                    return teeBody();
                }
                return TapeReflect.call(original, method.getName(), args == null ? new Object[0] : args);
            };
            this.proxy = Proxy.newProxyInstance(iface.getClassLoader(), new Class<?>[]{iface}, handler);
        }

        private synchronized OutputStream teeBody() throws Throwable {
            if (teeBody == null) {
                Object real = TapeReflect.call(original, "getBody");
                teeBody = real instanceof OutputStream ? new TeeOutputStream((OutputStream) real, buffer) : null;
            }
            return teeBody;
        }
    }

    /** Wraps a ClientHttpResponse so getBody() returns a tee stream. */
    private static final class ResponseTee {
        final Object original;
        final ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        final Object proxy;
        private InputStream teeBody;

        ResponseTee(Object original) throws Exception {
            this.original = original;
            Class<?> iface = TapeReflect.loadClass(
                    "org.springframework.http.client.ClientHttpResponse", original.getClass().getClassLoader());
            InvocationHandler handler = (proxy, method, args) -> {
                if (method.getDeclaringClass() == Object.class) {
                    return proxyObjectMethod(proxy, method, args, original);
                }
                if ("getBody".equals(method.getName()) && (args == null || args.length == 0)) {
                    return teeBody();
                }
                return TapeReflect.call(original, method.getName(), args == null ? new Object[0] : args);
            };
            this.proxy = Proxy.newProxyInstance(iface.getClassLoader(), new Class<?>[]{iface}, handler);
        }

        private synchronized InputStream teeBody() throws Throwable {
            if (teeBody == null) {
                Object real = TapeReflect.call(original, "getBody");
                teeBody = real instanceof InputStream ? new TeeInputStream((InputStream) real, buffer) : null;
            }
            return teeBody;
        }
    }

    private static Object proxyObjectMethod(Object proxy, java.lang.reflect.Method method, Object[] args, Object target) {
        switch (method.getName()) {
            case "equals":
                return proxy == (args == null || args.length == 0 ? null : args[0]);
            case "hashCode":
                return System.identityHashCode(proxy);
            default:
                return "TapeProxy[" + target + "]";
        }
    }

    private static int statusCode(Object status) {
        if (status == null) {
            return -1;
        }
        if (status instanceof Number) {
            return ((Number) status).intValue();
        }
        try {
            Object value = TapeReflect.call(status, "value");
            if (value instanceof Number) {
                return ((Number) value).intValue();
            }
        } catch (Throwable ignored) {
            // fall through to string parsing
        }
        String s = String.valueOf(status).trim();
        int i = 0;
        while (i < s.length() && Character.isDigit(s.charAt(i))) {
            i++;
        }
        if (i > 0) {
            try {
                return Integer.parseInt(s.substring(0, i));
            } catch (NumberFormatException ignored) {
                // fall through
            }
        }
        return -1;
    }

    private static Map<String, String> headersToMap(Object headers) {
        Map<String, String> out = new LinkedHashMap<>();
        if (!(headers instanceof Map<?, ?>)) {
            return out;
        }
        for (Map.Entry<?, ?> e : ((Map<?, ?>) headers).entrySet()) {
            if (e.getKey() == null) {
                continue;
            }
            String key = String.valueOf(e.getKey());
            Object value = e.getValue();
            String joined;
            if (value instanceof Iterable<?>) {
                StringBuilder sb = new StringBuilder();
                for (Object item : (Iterable<?>) value) {
                    if (sb.length() > 0) {
                        sb.append(", ");
                    }
                    sb.append(String.valueOf(item));
                }
                joined = sb.toString();
            } else if (value != null && value.getClass().isArray()) {
                StringBuilder sb = new StringBuilder();
                int len = Array.getLength(value);
                for (int i = 0; i < len; i++) {
                    if (i > 0) {
                        sb.append(", ");
                    }
                    sb.append(String.valueOf(Array.get(value, i)));
                }
                joined = sb.toString();
            } else {
                joined = String.valueOf(value);
            }
            out.put(key, joined);
        }
        return out;
    }

    private static String errorText(Throwable t) {
        String msg = t.getMessage();
        return t.getClass().getName() + (msg == null || msg.isEmpty() ? "" : ": " + msg);
    }

    private static final class TeeOutputStream extends FilterOutputStream {
        private final ByteArrayOutputStream buffer;

        TeeOutputStream(OutputStream out, ByteArrayOutputStream buffer) {
            super(out);
            this.buffer = buffer;
        }

        @Override
        public void write(int b) throws IOException {
            buffer.write(b);
            out.write(b);
        }

        @Override
        public void write(byte[] b) throws IOException {
            buffer.write(b, 0, b.length);
            out.write(b, 0, b.length);
        }

        @Override
        public void write(byte[] b, int off, int len) throws IOException {
            buffer.write(b, off, len);
            out.write(b, off, len);
        }

        @Override
        public void flush() throws IOException {
            out.flush();
        }

        @Override
        public void close() throws IOException {
            out.close();
        }
    }

    private static final class TeeInputStream extends FilterInputStream {
        private final ByteArrayOutputStream buffer;

        TeeInputStream(InputStream in, ByteArrayOutputStream buffer) {
            super(in);
            this.buffer = buffer;
        }

        @Override
        public int read() throws IOException {
            int b = in.read();
            if (b >= 0) {
                buffer.write(b);
            }
            return b;
        }

        @Override
        public int read(byte[] b) throws IOException {
            int n = in.read(b);
            if (n > 0) {
                buffer.write(b, 0, n);
            }
            return n;
        }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            int n = in.read(b, off, len);
            if (n > 0) {
                buffer.write(b, off, n);
            }
            return n;
        }

        @Override
        public long skip(long n) throws IOException {
            return in.skip(n);
        }
    }
}
