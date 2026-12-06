package com.acme.xmlapp.processor;

import com.acme.xmlapp.model.StatusUpdate;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;
import org.springframework.stereotype.Component;

/**
 * REST 的 {id} 路径变量会进 header，而 PUT 的 body 里没有 id。
 * XML DSL 里没有便捷的 setter 组合，所以用一个 processor 把两者拼起来。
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
