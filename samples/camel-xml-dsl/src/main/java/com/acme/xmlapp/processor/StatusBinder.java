package com.acme.xmlapp.processor;

import com.acme.xmlapp.model.StatusUpdate;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;
import org.springframework.stereotype.Component;

/**
 * REST's {id} path variable goes into the header, while PUT's body contains no id.
 * XML DSL has no convenient setter composition, so a processor combines the two.
 */
@Component("statusBinder")
public class StatusBinder implements Processor {

    @Override
    public void process(Exchange exchange) {
        StatusUpdate update = exchange.getIn().getBody(StatusUpdate.class);
        if (update == null) {
            update = new StatusUpdate();
        }
        Object id = exchange.getIn().getHeader("id");
        update.setId(id == null ? null : id.toString());
        exchange.getIn().setBody(update);
    }
}
