package com.acme.omnibus.strategy;

import org.apache.camel.Exchange;
import org.apache.camel.AggregationStrategy;

/**
 * Aggregation strategy for multicast: keeps the original message entering multicast; branch results are side effects only.
 */
public class PreserveOriginalStrategy implements AggregationStrategy {

    @Override
    public Exchange aggregate(Exchange oldExchange, Exchange newExchange) {
        return oldExchange == null ? newExchange : oldExchange;
    }
}
