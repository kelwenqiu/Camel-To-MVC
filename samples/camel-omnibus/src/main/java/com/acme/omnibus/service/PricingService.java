package com.acme.omnibus.service;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.OrderLine;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;

/**
 * Pricing: sum line amounts; 5% off at 1000+, VIP customers get another 3% off.
 */
@Service
public class PricingService {

    private static final BigDecimal THRESHOLD = new BigDecimal("1000");
    private static final BigDecimal BULK_RATE = new BigDecimal("0.95");
    private static final BigDecimal VIP_RATE = new BigDecimal("0.97");

    public BigDecimal quote(Order order) {
        BigDecimal total = BigDecimal.ZERO;
        for (OrderLine line : order.getLines()) {
            BigDecimal lineTotal = line.getUnitPrice().multiply(BigDecimal.valueOf(line.getQty()));
            total = total.add(lineTotal);
        }
        if (total.compareTo(THRESHOLD) > 0) {
            total = total.multiply(BULK_RATE);
        }
        if ("VIP".equalsIgnoreCase(order.getChannel())) {
            total = total.multiply(VIP_RATE);
        }
        return total.setScale(2, RoundingMode.HALF_UP);
    }
}
