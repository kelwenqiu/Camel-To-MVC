package io.tape.sample;

import java.math.BigDecimal;

/** In-process domain event published after an order is created (recorded by the "message" category). */
public record OrderCreatedEvent(long orderId, String customer, String sku, int qty, BigDecimal total, String status) {

    @Override
    public String toString() {
        return "OrderCreatedEvent{orderId=" + orderId + ", customer='" + customer + "', sku='" + sku
                + "', qty=" + qty + ", total=" + total.toPlainString() + ", status='" + status + "'}";
    }
}
