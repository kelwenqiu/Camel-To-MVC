package io.tape.agent;

import io.tape.runtime.TapeRuntime;

import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Framework-agnostic support for DispatcherServletAdvice. Uses reflection only, so the class can be loaded
 * by the agent class loader while ContentCachingRequestWrapper / HttpServletRequest live in the application
 * (or Spring Boot LaunchedURLClassLoader) class loader.
 */
public final class TapeHttpServerSupport {

    private static final String TRACE_HEADER = "X-Tape-Trace-Id";

    private TapeHttpServerSupport() {
    }

    /** Returns {wrappedRequest, wrappedResponse, context} or null when the request must not be wrapped. */
    public static Object[] enter(Object request, Object response) throws Throwable {
        if (request == null || response == null) {
            return null;
        }
        if (!TapeRuntime.isHttpServerEnabled()) {
            return null;
        }

        try {
            Object dispatcherType = TapeReflect.call(request, "getDispatcherType");
            if (dispatcherType != null && !"REQUEST".equals(String.valueOf(dispatcherType))) {
                return null; // ignore ERROR / FORWARD / ASYNC dispatches
            }
        } catch (NoSuchMethodException ignored) {
            // Servlet 3+ always has it; continue for custom request wrappers
        }

        String uri = (String) TapeReflect.call(request, "getRequestURI");
        if (!TapeRuntime.shouldRecordServer(uri)) {
            return null;
        }

        ClassLoader loader = request.getClass().getClassLoader();
        Class<?> reqWrapperClass = TapeReflect.loadClass(
                "org.springframework.web.util.ContentCachingRequestWrapper", loader);
        Class<?> respWrapperClass = TapeReflect.loadClass(
                "org.springframework.web.util.ContentCachingResponseWrapper", loader);
        Object wrappedRequest = TapeReflect.constructSingleArg(reqWrapperClass, request);
        Object wrappedResponse = TapeReflect.constructSingleArg(respWrapperClass, response);

        Object incomingTrace = null;
        try {
            incomingTrace = TapeReflect.call(wrappedRequest, "getHeader", TRACE_HEADER);
        } catch (Throwable ignored) {
            // generate a fresh trace id below
        }
        String traceId = TapeRuntime.resolveTraceId(incomingTrace == null ? null : String.valueOf(incomingTrace));
        Context ctx = new Context(wrappedRequest, wrappedResponse, response, traceId, System.nanoTime());

        TapeRuntime.pushTrace(traceId);
        return new Object[]{wrappedRequest, wrappedResponse, ctx};
    }

    public static void exit(Object contextObject, Throwable thrown) {
        if (!(contextObject instanceof Context)) {
            return;
        }
        Context ctx = (Context) contextObject;
        try {
            Object req = ctx.request;
            Object resp = ctx.response;
            Object originalResp = ctx.originalResponse;
            String method = string(TapeReflect.call(req, "getMethod"));
            String path = string(TapeReflect.call(req, "getRequestURI"));
            String query = (String) TapeReflect.call(req, "getQueryString");
            Map<String, String> requestHeaders = headers(req, "getHeaderNames");
            byte[] requestBody = (byte[]) TapeReflect.call(req, "getContentAsByteArray");
            String requestContentType = (String) TapeReflect.call(req, "getContentType");

            // Headers / status / content type are read from the original response: Spring's response wrapper
            // forwards setHeader/setContentType to it, while its own getHeaderNames() only lists cached headers.
            Object statusObject = TapeReflect.call(originalResp, "getStatus");
            int status = statusObject instanceof Number ? ((Number) statusObject).intValue() : -1;
            Map<String, String> responseHeaders = headers(originalResp, "getHeaderNames");
            byte[] responseBody = (byte[]) TapeReflect.call(resp, "getContentAsByteArray");
            String responseContentType = (String) TapeReflect.call(originalResp, "getContentType");
            if (responseContentType != null) {
                // Servlet containers keep the content type separately from getHeaderNames(); add it explicitly so
                // record Content-Type explicitly so downstream consumers see the same shape as other HTTP events.
                boolean hasContentType = false;
                for (String name : responseHeaders.keySet()) {
                    if ("content-type".equalsIgnoreCase(name)) {
                        hasContentType = true;
                        break;
                    }
                }
                if (!hasContentType) {
                    responseHeaders.put("Content-Type", responseContentType);
                }
            }

            TapeRuntime.recordHttpServer(ctx.traceId, ctx.startNanos, method, path, query,
                    requestHeaders, requestBody, requestContentType,
                    status, responseHeaders, responseBody, responseContentType, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("http-server exit", unwrap(t));
        } finally {
            try {
                // ContentCachingResponseWrapper buffers everything; nothing reaches the client until this call.
                TapeReflect.call(ctx.response, "copyBodyToResponse");
            } catch (Throwable t) {
                TapeRuntime.adviceError("copyBodyToResponse", unwrap(t));
            }
            TapeRuntime.popTrace();
        }
    }

    private static Map<String, String> headers(Object message, String namesMethod) throws Throwable {
        Map<String, String> out = new LinkedHashMap<>();
        Object namesObject = TapeReflect.call(message, namesMethod);
        if (!(namesObject instanceof Enumeration<?>)) {
            return out;
        }
        Enumeration<?> names = (Enumeration<?>) namesObject;
        while (names.hasMoreElements()) {
            Object n = names.nextElement();
            if (n == null) {
                continue;
            }
            String name = String.valueOf(n);
            Object valuesObject = TapeReflect.call(message, "getHeaders", name);
            String joined = "";
            if (valuesObject instanceof Enumeration<?>) {
                StringBuilder sb = new StringBuilder();
                Enumeration<?> values = (Enumeration<?>) valuesObject;
                while (values.hasMoreElements()) {
                    if (sb.length() > 0) {
                        sb.append(", ");
                    }
                    sb.append(String.valueOf(values.nextElement()));
                }
                joined = sb.toString();
            } else if (valuesObject != null) {
                joined = String.valueOf(valuesObject);
            }
            out.put(name, joined);
        }
        return out;
    }

    private static String string(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    private static Throwable unwrap(Throwable t) {
        return t;
    }

    private static final class Context {
        final Object request;
        final Object response;
        final Object originalResponse;
        final String traceId;
        final long startNanos;

        Context(Object request, Object response, Object originalResponse, String traceId, long startNanos) {
            this.request = request;
            this.response = response;
            this.originalResponse = originalResponse;
            this.traceId = traceId;
            this.startNanos = startNanos;
        }
    }
}
