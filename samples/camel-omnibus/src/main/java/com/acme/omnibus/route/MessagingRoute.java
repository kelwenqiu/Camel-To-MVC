package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import org.apache.camel.ExchangePattern;
import org.apache.camel.LoggingLevel;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * 消息入口 / 出口。对应 Spring 里的 @JmsListener / @KafkaListener + KafkaTemplate / JmsTemplate。
 *
 * <p>JMS 使用内嵌 broker（vm://），开箱可跑；Kafka 路由 autoStartup(false)，
 * 因为示例工程不内置 Kafka broker —— 这一条在转换时要显式说明「默认不启动」。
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

        // ---- SEDA：线程边界，对应 Spring 的 @Async + 线程池 ----
        from("seda:orderLines?concurrentConsumers=2").routeId("seda-line-queue")
                .to("direct:lineAggregate");
    }
}
