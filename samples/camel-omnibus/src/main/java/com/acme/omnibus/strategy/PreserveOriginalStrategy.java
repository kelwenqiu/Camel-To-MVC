package com.acme.omnibus.strategy;

import org.apache.camel.Exchange;
import org.apache.camel.AggregationStrategy;

/**
 * multicast 的聚合策略：保留进入 multicast 时的原始消息，分支结果只作副作用。
 */
public class PreserveOriginalStrategy implements AggregationStrategy {

    @Override
    public Exchange aggregate(Exchange oldExchange, Exchange newExchange) {
        return oldExchange == null ? newExchange : oldExchange;
    }
}
