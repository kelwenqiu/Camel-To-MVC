package com.acme.xmlapp.processor;

import com.acme.xmlapp.model.Order;
import com.acme.xmlapp.model.OrderLine;
import com.acme.xmlapp.support.ValidationException;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;
import org.springframework.stereotype.Component;

@Component("validateProcessor")
public class ValidateProcessor implements Processor {

    @Override
    public void process(Exchange exchange) {
        Order order = exchange.getIn().getBody(Order.class);
        if (order == null) {
            throw new ValidationException("order body is required");
        }
        if (order.getCustomerId() == null || order.getCustomerId().isBlank()) {
            throw new ValidationException("customerId is required");
        }
        if (order.getLines() == null || order.getLines().isEmpty()) {
            throw new ValidationException("lines must not be empty");
        }
        for (OrderLine line : order.getLines()) {
            if (line.getQty() <= 0) {
                throw new ValidationException("qty must be positive: " + line.getSku());
            }
        }
        exchange.getIn().setHeader("operation", "CREATE-ORDER");
    }
}
