package io.tape.agent;

import io.tape.runtime.TapeRuntime;

import java.io.ByteArrayOutputStream;
import java.io.FilterInputStream;
import java.io.FilterOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.WeakHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Generic outbound HTTP capture for Spring's ClientHttpRequest implementations (RestClient, RestTemplate, ...).
 *
 * <p>Hooks live on AbstractClientHttpRequest#getBody/execute and AbstractStreamingClientHttpRequest#setBody,
 * so all Spring ClientHttpRequestFactory based clients are covered without compile-time Spring dependencies.
 * RestTemplate has its own richer capture, so this generic hook steps aside while a RestTemplate capture is
 * active on the same thread.</p>
 */
public final class TapeClientHttpSupport {

    private static final Map<Object, Capture> CAPTURES =
            Collections.synchronizedMap(new WeakHashMap<>());

    private TapeClientHttpSupport() {
    }

    /** AbstractClientHttpRequest#getBody(): tee the request OutputStream that the caller writes into. */
    public static Object wrapBodyStream(Object request, Object stream) {
        if (!TapeRuntime.isHttpClientEnabled() || TapeRuntime.isSuppressed() || request == null
                || !(stream instanceof OutputStream) || TapeRestTemplateSupport.isCapturing()) {
            return stream;
        }
        try {
            Capture capture = captureFor(request);
            return new TeeOutputStream((OutputStream) stream, capture.requestBody);
        } catch (Throwable t) {
            TapeRuntime.adviceError("wrap ClientHttpRequest body stream", t);
            return stream;
        }
    }

    /** AbstractStreamingClientHttpRequest#setBody(Body): tee the StreamingHttpOutputMessage.Body callback. */
    public static Object wrapBody(Object request, Object body) {
        if (!TapeRuntime.isHttpClientEnabled() || TapeRuntime.isSuppressed() || request == null
                || body == null || TapeRestTemplateSupport.isCapturing()) {
            return body;
        }
        try {
            Class<?> bodyIface = findInterface(body.getClass(),
                    "org.springframework.http.StreamingHttpOutputMessage$Body");
            if (bodyIface == null) {
                return body;
            }
            Capture capture = captureFor(request);
            InvocationHandler handler = (proxy, method, args) -> {
                if (method.getDeclaringClass() == Object.class) {
                    return objectMethod(proxy, method, args, body);
                }
                if ("writeTo".equals(method.getName()) && args != null && args.length == 1
                        && args[0] instanceof OutputStream) {
                    OutputStream tee = new TeeOutputStream((OutputStream) args[0], capture.requestBody);
                    return invoke(body, method, new Object[]{tee});
                }
                return invoke(body, method, args);
            };
            return Proxy.newProxyInstance(bodyIface.getClassLoader(), new Class<?>[]{bodyIface}, handler);
        } catch (Throwable t) {
            TapeRuntime.adviceError("wrap ClientHttpRequest body", t);
            return body;
        }
    }

    /** AbstractClientHttpRequest#execute() enter: snapshot request metadata and start timing. */
    public static Object beginExecute(Object request) {
        if (!TapeRuntime.isHttpClientEnabled() || TapeRuntime.isSuppressed() || request == null
                || TapeRestTemplateSupport.isCapturing()) {
            return null;
        }
        try {
            Capture capture = captureFor(request);
            capture.startNanos = System.nanoTime();
            capture.traceId = TapeRuntime.currentTraceId();
            capture.method = str(call(request, "getMethod"));
            Object uri = call(request, "getURI");
            capture.url = uri == null ? null : String.valueOf(uri);
            capture.requestHeaders = headerMap(call(request, "getHeaders"));
            return capture;
        } catch (Throwable t) {
            TapeRuntime.adviceError("begin ClientHttpRequest execute", t);
            return null;
        }
    }

    /** AbstractClientHttpRequest#execute() exit: wrap the response so its body is tee'd before recording. */
    public static Object endExecute(Object captureObject, Object response, Throwable thrown) {
        if (!(captureObject instanceof Capture)) {
            return response;
        }
        Capture capture = (Capture) captureObject;
        if (thrown != null || response == null) {
            capture.finishImmediate(thrown == null ? "empty response" : errorText(thrown), 0, null, null, response);
            return response;
        }
        try {
            capture.status = statusCode(response);
            capture.responseHeaders = headerMap(call(response, "getHeaders"));
            return capture.wrapResponse(response);
        } catch (Throwable t) {
            TapeRuntime.adviceError("wrap ClientHttpResponse", t);
            capture.finishImmediate(null, capture.status, capture.responseHeaders, null, response);
            return response;
        }
    }

    private static Capture captureFor(Object request) {
        Capture capture = CAPTURES.get(request);
        if (capture == null) {
            capture = new Capture();
            capture.requestKey = request;
            CAPTURES.put(request, capture);
        }
        return capture;
    }

    private static int statusCode(Object response) {
        try {
            Object code = call(response, "getStatusCode");
            if (code != null) {
                Object value = call(code, "value");
                if (value instanceof Number) {
                    return ((Number) value).intValue();
                }
                String s = String.valueOf(value == null ? code : value).trim();
                int sp = s.indexOf(' ');
                if (sp > 0) {
                    s = s.substring(0, sp);
                }
                try {
                    return Integer.parseInt(s);
                } catch (NumberFormatException ignored) {
                    // fall through
                }
            }
        } catch (Throwable ignored) {
            // best effort
        }
        return 0;
    }

    @SuppressWarnings("unchecked")
    private static Map<String, String> headerMap(Object headers) {
        Map<String, String> out = new LinkedHashMap<>();
        if (headers instanceof Map) {
            for (Map.Entry<?, ?> e : ((Map<?, ?>) headers).entrySet()) {
                if (e.getKey() == null) {
                    continue;
                }
                Object v = e.getValue();
                String value;
                if (v instanceof List) {
                    List<?> list = (List<?>) v;
                    List<String> parts = new ArrayList<>();
                    for (Object item : list) {
                        if (item != null) {
                            parts.add(String.valueOf(item));
                        }
                    }
                    value = String.join(", ", parts);
                } else {
                    value = v == null ? "" : String.valueOf(v);
                }
                out.put(String.valueOf(e.getKey()), value);
            }
        }
        return out;
    }

    static final class Capture {
        volatile Object requestKey;
        volatile long startNanos;
        volatile String traceId;
        volatile String method;
        volatile String url;
        volatile Map<String, String> requestHeaders = new LinkedHashMap<>();
        final ByteArrayOutputStream requestBody = new ByteArrayOutputStream();
        volatile int status;
        volatile Map<String, String> responseHeaders = new LinkedHashMap<>();
        final ByteArrayOutputStream responseBody = new ByteArrayOutputStream();
        final AtomicBoolean recorded = new AtomicBoolean(false);

        Object wrapResponse(Object response) throws Exception {
            Class<?> iface = findInterface(response.getClass(), "org.springframework.http.client.ClientHttpResponse");
            if (iface == null) {
                finishImmediate(null, status, responseHeaders, null, response);
                return response;
            }
            Set<Class<?>> interfaces = new LinkedHashSet<>();
            collectInterfaces(response.getClass(), interfaces);
            interfaces.add(iface);
            AtomicReference<InputStream> teeRef = new AtomicReference<>();
            InvocationHandler handler = (proxy, method, args) -> {
                if (method.getDeclaringClass() == Object.class) {
                    return objectMethod(proxy, method, args, response);
                }
                if ("getBody".equals(method.getName()) && method.getParameterCount() == 0) {
                    InputStream existing = teeRef.get();
                    if (existing != null) {
                        return existing;
                    }
                    Object raw = invoke(response, method, args);
                    if (raw == null) {
                        finish(null);
                        return null;
                    }
                    InputStream tee = new TeeInputStream((InputStream) raw, responseBody, () -> finish(null));
                    teeRef.set(tee);
                    return tee;
                }
                if ("close".equals(method.getName()) && method.getParameterCount() == 0) {
                    Object result;
                    try {
                        result = invoke(response, method, args);
                    } finally {
                        finish(null);
                    }
                    return result;
                }
                return invoke(response, method, args);
            };
            ClassLoader cl = response.getClass().getClassLoader();
            if (cl == null) {
                cl = iface.getClassLoader();
            }
            return Proxy.newProxyInstance(cl, interfaces.toArray(new Class<?>[0]), handler);
        }

        void finishImmediate(String error, int statusCode, Map<String, String> headers, Object response, Object original) {
            if (recorded.compareAndSet(false, true)) {
                TapeRuntime.recordHttpClient(traceId, startNanos, method, url, requestHeaders,
                        requestBody.toByteArray(), statusCode, headers == null ? responseHeaders : headers,
                        responseBody.toByteArray(), error);
                if (requestKey != null) {
                    CAPTURES.remove(requestKey);
                }
            }
        }

        void finish(String error) {
            if (recorded.compareAndSet(false, true)) {
                TapeRuntime.recordHttpClient(traceId, startNanos, method, url, requestHeaders,
                        requestBody.toByteArray(), status, responseHeaders, responseBody.toByteArray(), error);
                if (requestKey != null) {
                    CAPTURES.remove(requestKey);
                }
            }
        }
    }

    private static Class<?> findInterface(Class<?> type, String name) {
        Set<Class<?>> all = new LinkedHashSet<>();
        collectInterfaces(type, all);
        for (Class<?> c : all) {
            if (c.getName().equals(name)) {
                return c;
            }
        }
        return null;
    }

    private static void collectInterfaces(Class<?> type, Set<Class<?>> out) {
        for (Class<?> c = type; c != null; c = c.getSuperclass()) {
            for (Class<?> i : c.getInterfaces()) {
                if (out.add(i)) {
                    collectInterfaces(i, out);
                }
            }
        }
    }

    private static Object call(Object target, String name, Object... args) {
        try {
            return TapeReflect.call(target, name, args);
        } catch (Throwable t) {
            return null;
        }
    }

    private static Object invoke(Object target, Method method, Object[] args) throws Throwable {
        try {
            if (!method.canAccess(target)) {
                method.trySetAccessible();
            }
            return method.invoke(target, args);
        } catch (InvocationTargetException e) {
            throw e.getCause() == null ? e : e.getCause();
        }
    }

    private static Object objectMethod(Object proxy, Method method, Object[] args, Object target) throws Throwable {
        String name = method.getName();
        if ("equals".equals(name) && args != null && args.length == 1) {
            return proxy == args[0];
        }
        if ("hashCode".equals(name)) {
            return System.identityHashCode(proxy);
        }
        if ("toString".equals(name)) {
            return "TapeProxy(" + target + ")";
        }
        return invoke(target, method, args);
    }

    private static String str(Object value) {
        return value == null ? null : String.valueOf(value);
    }

    private static String errorText(Throwable t) {
        if (t == null) {
            return null;
        }
        String msg = t.getMessage();
        return t.getClass().getName() + (msg == null || msg.isEmpty() ? "" : ": " + msg);
    }

    /** Tee request body writes into a capture buffer while passing them through. */
    static final class TeeOutputStream extends FilterOutputStream {
        private final ByteArrayOutputStream sink;

        TeeOutputStream(OutputStream delegate, ByteArrayOutputStream sink) {
            super(delegate);
            this.sink = sink;
        }

        @Override
        public synchronized void write(int b) throws IOException {
            sink.write(b);
            out.write(b);
        }

        @Override
        public synchronized void write(byte[] b, int off, int len) throws IOException {
            if (len > 0) {
                sink.write(b, off, len);
            }
            out.write(b, off, len);
        }
    }

    /** Tee response body reads into a capture buffer and triggers the callback on EOF/close. */
    static final class TeeInputStream extends FilterInputStream {
        private final ByteArrayOutputStream sink;
        private final Runnable onComplete;
        private boolean completed;

        TeeInputStream(InputStream delegate, ByteArrayOutputStream sink, Runnable onComplete) {
            super(delegate);
            this.sink = sink;
            this.onComplete = onComplete;
        }

        private void complete() {
            if (!completed) {
                completed = true;
                try {
                    onComplete.run();
                } catch (Throwable ignored) {
                    // best effort
                }
            }
        }

        @Override
        public int read() throws IOException {
            int b = super.read();
            if (b < 0) {
                complete();
            } else {
                sink.write(b);
            }
            return b;
        }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            int n = super.read(b, off, len);
            if (n < 0) {
                complete();
            } else if (n > 0) {
                sink.write(b, off, n);
            }
            return n;
        }

        @Override
        public void close() throws IOException {
            try {
                super.close();
            } finally {
                complete();
            }
        }
    }
}
