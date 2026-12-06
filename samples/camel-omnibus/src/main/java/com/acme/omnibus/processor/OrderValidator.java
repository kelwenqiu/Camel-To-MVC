package com.acme.omnibus.processor;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.OrderLine;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;

import java.math.BigDecimal;

/**
 * 下单校验：行项目非空、数量为正、单笔金额不超过 10 万。
 *
 * <p>校验结果通过 header 传出（invalid / reason / orderTotal），
 * 由 route 里的 choice 决定走 accept 还是 reject —— 这是 Camel 里最常见的
 * 「Processor 只算结果，路由负责分支」写法。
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
