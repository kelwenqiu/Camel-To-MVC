package com.acme.omnibus.processor;

import com.acme.omnibus.model.StatusUpdate;
import com.acme.omnibus.support.ValidationException;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;

/**
 * 把 path 里的 id 塞进 body，让 bean 方法保持单参数。
 */
public class StatusIdBinder implements Processor {

    @Override
    public void process(Exchange exchange) {
        StatusUpdate update = exchange.getIn().getBody(StatusUpdate.class);
        if (update == null || update.getStatus() == null) {
            throw new ValidationException("status is required");
        }
        update.setId(exchange.getIn().getHeader("id", String.class));
        exchange.getIn().setBody(update);
    }
}
