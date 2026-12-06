package com.acme.omnibus.processor;

import com.acme.omnibus.model.OrderLine;
import org.apache.camel.Exchange;
import org.apache.camel.Processor;

import java.math.BigDecimal;
import java.util.List;

/**
 * CSV 行转 OrderLine。CSV 头行由 route 的 filter 过滤掉。
 */
public class CsvLineProcessor implements Processor {

    @Override
    @SuppressWarnings("unchecked")
    public void process(Exchange exchange) {
        List<String> row = exchange.getIn().getBody(List.class);
        if (row == null || row.size() < 3) {
            throw new IllegalArgumentException("bad csv row: " + row);
        }
        OrderLine line = new OrderLine(row.get(0), Integer.parseInt(row.get(1)), new BigDecimal(row.get(2)));
        exchange.getIn().setBody(line);
        exchange.getIn().setHeader("orderId", "CSV-" + exchange.getIn().getHeader("CamelFileName"));
    }
}
