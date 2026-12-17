package io.tape.sample;

import java.math.BigDecimal;

/** DTOs are Java records; Jackson (Spring Boot 3) serialises and deserialises them directly. */
public final class Dtos {

    private Dtos() {
    }

    public record CreateOrderRequest(String customer, String sku, Integer qty) {
    }

    public record OrderResponse(long id, String customer, String sku, int qty, BigDecimal unitPrice, BigDecimal total,
                                String status, String createdAt) {
    }

    public record ProductView(String sku, String name, BigDecimal unitPrice) {
    }

    public record PricingQuote(String sku, int qty, BigDecimal unitPrice, BigDecimal total, String quoteId) {
    }
}
