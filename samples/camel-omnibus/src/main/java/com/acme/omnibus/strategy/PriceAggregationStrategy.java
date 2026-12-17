package com.acme.omnibus.strategy;

import org.apache.camel.Exchange;
import org.apache.camel.AggregationStrategy;

import java.math.BigDecimal;

/**
 * Aggregation strategy for enrich: do not modify the main-path body; only write the pricing result into a header.
 */
public class PriceAggregationStrategy implements AggregationStrategy {

    @Override
    public Exchange aggregate(Exchange oldExchange, Exchange newExchange) {
        BigDecimal quote = newExchange.getIn().getBody(BigDecimal.class);
        oldExchange.getIn().setHeader("orderTotal", quote);
        return oldExchange;
    }
}
