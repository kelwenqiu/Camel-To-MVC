package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import org.apache.camel.ExchangePattern;
import org.apache.camel.LoggingLevel;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * Messaging entrypoints / outbound. Corresponds to @JmsListener / @KafkaListener + KafkaTemplate / JmsTemplate in Spring.
 *
 * <p>JMS uses an embedded broker (vm://) and runs out of the box; the Kafka route has autoStartup(false)
 * because the sample bundles no Kafka broker — this must be explicitly documented as "disabled by default" during conversion.
 */
@Component
public class MessagingRoute extends RouteBuilder {

    @Override
    public void configure() {

        // ---- JMS ----
        from("jms:queue:ORDER_IN?concurrentConsumers=2").routeId("jms-order-in")
                .unmarshal().json(JsonLibrary.Jackson, Order.class)
                .to("direct:validateOrder");

        from("direct:emitOrderEvent").routeId("order-event-jms")
                .marshal().json(JsonLibrary.Jackson)
                .setExchangePattern(ExchangePattern.InOnly)
                .to("jms:queue:ORDER_EVENTS");

        from("jms:queue:PAYMENT_DLQ").routeId("jms-dlq-monitor")
                .log(LoggingLevel.ERROR, "dead letter received: ${body}");

        // ---- Kafka ----
        from("kafka:{{omnibus.kafka.topic.orders}}?brokers={{omnibus.kafka.brokers}}&groupId=omnibus&autoOffsetReset=earliest")
                .routeId("kafka-order-in")
                .autoStartup(false)
                .unmarshal().json(JsonLibrary.Jackson, Order.class)
                .to("direct:validateOrder");

        from("direct:publishOrderEvent").routeId("kafka-order-out")
                .autoStartup(false)
                .marshal().json(JsonLibrary.Jackson)
                .to("kafka:{{omnibus.kafka.topic.audit}}?brokers={{omnibus.kafka.brokers}}");

        // ---- SEDA: thread boundary, corresponds to Spring @Async + thread pool ----
        from("seda:orderLines?concurrentConsumers=2").routeId("seda-line-queue")
                .to("direct:lineAggregate");
    }
}
