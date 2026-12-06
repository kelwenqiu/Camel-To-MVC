package com.acme.omnibus.processor;

import com.acme.omnibus.support.OrderNotFoundException;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;

public class MissingOrderProcessor implements Processor {

    @Override
    public void process(Exchange exchange) {
        String id = exchange.getIn().getHeader("id", String.class);
        throw new OrderNotFoundException(id);
    }
}
