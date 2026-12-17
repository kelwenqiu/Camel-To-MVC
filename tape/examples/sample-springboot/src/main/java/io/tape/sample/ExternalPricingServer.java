package io.tape.sample;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.OutputStream;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * A tiny "third-party" pricing API started inside the sample process on a separate port. It is NOT a Spring
 * controller, so calls made through RestTemplate show up as outbound HTTP client events, not as inbound APIs.
 */
@Component
public class ExternalPricingServer {

    private static final Map<String, BigDecimal> PRICES = Map.of(
            "SKU-001", new BigDecimal("19.99"),
            "SKU-002", new BigDecimal("49.50"),
            "SKU-003", new BigDecimal("120.00"));

    private HttpServer server;
    private ExecutorService executor;
    private int port;

    @PostConstruct
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/quote", this::handleQuote);
        server.createContext("/echo", this::handleEcho);
        executor = Executors.newSingleThreadExecutor(r -> {
            Thread t = new Thread(r, "pricing-stub");
            t.setDaemon(true);
            return t;
        });
        server.setExecutor(executor);
        server.start();
        port = server.getAddress().getPort();
    }

    @PreDestroy
    void stop() {
        if (server != null) {
            server.stop(0);
        }
        if (executor != null) {
            executor.shutdownNow();
        }
    }

    public String baseUrl() {
        return "http://127.0.0.1:" + port;
    }

    private void handleQuote(HttpExchange exchange) throws IOException {
        Map<String, String> query = parseQuery(exchange.getRequestURI().getRawQuery());
        String sku = query.getOrDefault("sku", "");
        int qty;
        try {
            qty = Integer.parseInt(query.getOrDefault("qty", "0"));
        } catch (NumberFormatException e) {
            qty = 0;
        }
        BigDecimal unitPrice = PRICES.get(sku);
        if (unitPrice == null || qty <= 0) {
            send(exchange, 404, "{\"error\":\"unknown sku or invalid qty\"}");
            return;
        }
        BigDecimal total = unitPrice.multiply(BigDecimal.valueOf(qty)).setScale(2, RoundingMode.HALF_UP);
        String body = "{\"sku\":\"" + sku + "\",\"qty\":" + qty
                + ",\"unitPrice\":" + unitPrice.toPlainString()
                + ",\"total\":" + total.toPlainString()
                + ",\"quoteId\":\"Q-" + sku + "-" + qty + "\"}";
        send(exchange, 200, body);
    }

    private void handleEcho(HttpExchange exchange) throws IOException {
        String requestBody = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String json = "{\"echo\":\"" + requestBody.replace("\\", "\\\\").replace("\"", "\\\"") + "\"}";
        send(exchange, 200, json);
    }

    private static void send(HttpExchange exchange, int status, String json) throws IOException {
        byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }

    private static Map<String, String> parseQuery(String raw) {
        Map<String, String> out = new HashMap<>();
        if (raw == null || raw.isEmpty()) {
            return out;
        }
        for (String pair : raw.split("&")) {
            int eq = pair.indexOf('=');
            if (eq > 0) {
                out.put(URLDecoder.decode(pair.substring(0, eq), StandardCharsets.UTF_8),
                        URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8));
            }
        }
        return out;
    }
}
