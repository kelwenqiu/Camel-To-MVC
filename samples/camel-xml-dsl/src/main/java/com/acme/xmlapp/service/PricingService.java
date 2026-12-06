package com.acme.xmlapp.service;

import com.acme.xmlapp.model.Order;

import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.math.RoundingMode;

@Component("pricing")
public class PricingService {

    private static final BigDecimal THRESHOLD = new BigDecimal("1000");
    private static final BigDecimal BULK_RATE = new BigDecimal("0.95");

    public BigDecimal quote(Order order) {
        BigDecimal total = BigDecimal.ZERO;
        for (var line : order.getLines()) {
            total = total.add(line.getUnitPrice().multiply(BigDecimal.valueOf(line.getQty())));
        }
        if (total.compareTo(THRESHOLD) > 0) {
            total = total.multiply(BULK_RATE);
        }
        return total.setScale(2, RoundingMode.HALF_UP);
    }

    /** 保留 body 仍是 Order，XML 里可以直接接 bean:orderStore?method=save。 */
    public Order applyTotal(Order order) {
        order.setTotal(quote(order));
        return order;
    }

    public BigDecimal lineTotal(com.acme.xmlapp.model.OrderLine line) {
        return line.getUnitPrice().multiply(BigDecimal.valueOf(line.getQty()));
    }
}
