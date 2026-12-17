package com.acme.omnibus.processor;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.OrderLine;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;

import java.math.BigDecimal;

/**
 * Order validation: non-empty line items, positive quantities, order total at most 100,000.
 *
 * <p>Validation results are passed via headers (invalid / reason / orderTotal),
 * and the route's choice decides accept vs reject — the most common Camel pattern:
 * "Processor computes the result, the route handles branching".
 */
public class OrderValidator implements Processor {

    private static final BigDecimal LIMIT = new BigDecimal("100000");

    @Override
    public void process(Exchange exchange) {
        Order order = exchange.getIn().getBody(Order.class);
        boolean invalid = false;
        String reason = null;
        BigDecimal total = BigDecimal.ZERO;

        if (order == null) {
            invalid = true;
            reason = "order body is empty";
        } else if (order.getLines() == null || order.getLines().isEmpty()) {
            invalid = true;
            reason = "empty order";
        } else {
            for (OrderLine line : order.getLines()) {
                if (line.getQty() <= 0) {
                    invalid = true;
                    reason = "qty must be positive: " + line.getSku();
                    break;
                }
                BigDecimal lineTotal = line.getUnitPrice().multiply(BigDecimal.valueOf(line.getQty()));
                total = total.add(lineTotal);
                if (total.compareTo(LIMIT) > 0) {
                    invalid = true;
                    reason = "order amount exceeds limit";
                    break;
                }
            }
            exchange.getIn().setHeader("orderTotal", total);
            if (order != null) {
                order.setTotal(total);
            }
        }

        exchange.getIn().setHeader("invalid", invalid);
        if (reason != null) {
            exchange.getIn().setHeader("reason", reason);
        }
    }
}
