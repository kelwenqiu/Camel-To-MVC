package com.acme.omnibus.strategy;

import org.apache.camel.Exchange;
import org.apache.camel.AggregationStrategy;

import java.math.BigDecimal;

/**
 * enrich 的聚合策略：不改主链路 body，只把定价结果写进 header。
 */
public class PriceAggregationStrategy implements AggregationStrategy {

    @Override
    public Exchange aggregate(Exchange oldExchange, Exchange newExchange) {
        BigDecimal quote = newExchange.getIn().getBody(BigDecimal.class);
        oldExchange.getIn().setHeader("orderTotal", quote);
        return oldExchange;
    }
}
