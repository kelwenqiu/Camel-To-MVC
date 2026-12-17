package io.tape.agent;

import io.tape.runtime.TapeRuntime;

import java.lang.reflect.Array;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Framework-agnostic message/event capture support. Uses reflection so the agent layer does not depend on
 * Spring Kafka / Spring AMQP at compile time and works with the fat-jar class loader.
 */
public final class TapeMessageSupport {

    private TapeMessageSupport() {
    }

    /** Spring {@code ApplicationEventPublisher.publishEvent(Object, ResolvableType)} (in-process events). */
    public static void springEvent(long startNanos, Object event, Object eventType, Throwable thrown) {
        if (!TapeRuntime.isMessageEnabled() || TapeRuntime.isSuppressed()) {
            return;
        }
        try {
            Map<String, String> headers = new LinkedHashMap<>();
            if (event != null) {
                headers.put("event-class", event.getClass().getName());
            }
            if (eventType != null) {
                headers.put("event-type", safeString(eventType));
            }
            String payload = event == null ? null : safeString(event);
            TapeRuntime.recordMessage(TapeRuntime.currentTraceId(), startNanos, "spring-event", "publish",
                    event == null ? null : event.getClass().getName(), headers, "text/plain",
                    payload == null ? null : payload.getBytes(StandardCharsets.UTF_8), errorText(thrown));
        } catch (Throwable t) {
            TapeRuntime.adviceError("message.spring-event", t);
        }
    }

    /** Spring Kafka {@code KafkaTemplate.doSend(ProducerRecord)}. */
    public static void kafkaSent(long startNanos, Object producerRecord, Throwable thrown) {
        if (!TapeRuntime.isMessageEnabled() || TapeRuntime.isSuppressed()) {
            return;
        }
        try {
            String topic = null;
            String partition = null;
            Object key = null;
            Object value = null;
            Map<String, String> headers = new LinkedHashMap<>();
            if (producerRecord != null) {
                topic = safeString(call(producerRecord, "topic"));
                Object p = call(producerRecord, "partition");
                if (p instanceof Number && ((Number) p).intValue() >= 0) {
                    partition = String.valueOf(p);
                }
                key = call(producerRecord, "key");
                value = call(producerRecord, "value");
                Object recordHeaders = call(producerRecord, "headers");
                if (recordHeaders != null) {
                    Object array = call(recordHeaders, "toArray");
                    if (array != null && array.getClass().isArray()) {
                        int len = Array.getLength(array);
                        for (int i = 0; i < len; i++) {
                            Object h = Array.get(array, i);
                            if (h == null) {
                                continue;
                            }
                            String name = safeString(call(h, "key"));
                            String val = safeString(call(h, "value"));
                            if (name != null) {
                                headers.put(name, val == null ? "" : val);
                            }
                        }
                    }
                }
            }
            if (partition != null) {
                headers.put("kafka-partition", partition);
            }
            if (key != null) {
                headers.put("kafka-key", safeString(key));
            }
            byte[] payload = bytesOf(value);
            TapeRuntime.recordMessage(TapeRuntime.currentTraceId(), startNanos, "kafka", "send",
                    topic, headers, null, payload, errorText(thrown));
        } catch (Throwable t) {
            TapeRuntime.adviceError("message.kafka", t);
        }
    }

    /** Spring AMQP {@code RabbitTemplate.doSend(String exchange, String routingKey, Message message, CorrelationData)}. */
    public static void rabbitSent(long startNanos, Object exchange, Object routingKey, Object message, Throwable thrown) {
        if (!TapeRuntime.isMessageEnabled() || TapeRuntime.isSuppressed()) {
            return;
        }
        try {
            byte[] body = null;
            String contentType = null;
            Map<String, String> headers = new LinkedHashMap<>();
            if (message != null) {
                Object b = call(message, "getBody");
                if (b instanceof byte[]) {
                    body = (byte[]) b;
                }
                Object props = call(message, "getMessageProperties");
                if (props != null) {
                    Object ct = call(props, "getContentType");
                    contentType = ct == null ? null : safeString(ct);
                    Object raw = call(props, "getHeaders");
                    if (raw instanceof Map) {
                        for (Map.Entry<?, ?> e : ((Map<?, ?>) raw).entrySet()) {
                            if (e.getKey() == null) {
                                continue;
                            }
                            Object v = e.getValue();
                            String s;
                            if (v == null) {
                                s = "";
                            } else if (v instanceof byte[]) {
                                s = new String((byte[]) v, StandardCharsets.UTF_8);
                            } else {
                                s = safeString(v);
                            }
                            headers.put(String.valueOf(e.getKey()), s == null ? "" : s);
                        }
                    }
                }
            }
            String ex = exchange == null || exchange.toString().isEmpty() ? "(default)" : exchange.toString();
            String rk = routingKey == null ? "" : routingKey.toString();
            TapeRuntime.recordMessage(TapeRuntime.currentTraceId(), startNanos, "rabbitmq", "send",
                    ex + " -> " + rk, headers, contentType, body, errorText(thrown));
        } catch (Throwable t) {
            TapeRuntime.adviceError("message.rabbitmq", t);
        }
    }

    private static Object call(Object target, String name, Object... args) {
        if (target == null) {
            return null;
        }
        try {
            return TapeReflect.call(target, name, args);
        } catch (Throwable t) {
            return null;
        }
    }

    private static String safeString(Object value) {
        if (value == null) {
            return null;
        }
        try {
            if (value instanceof byte[]) {
                return new String((byte[]) value, StandardCharsets.UTF_8);
            }
            return String.valueOf(value);
        } catch (Throwable t) {
            return "<unprintable: " + value.getClass().getName() + ">";
        }
    }

    private static byte[] bytesOf(Object value) {
        if (value == null) {
            return null;
        }
        if (value instanceof byte[]) {
            return (byte[]) value;
        }
        String s = safeString(value);
        return s == null ? null : s.getBytes(StandardCharsets.UTF_8);
    }

    private static String errorText(Throwable thrown) {
        if (thrown == null) {
            return null;
        }
        String msg = thrown.getMessage();
        return thrown.getClass().getName() + (msg == null || msg.isEmpty() ? "" : ": " + msg);
    }
}
