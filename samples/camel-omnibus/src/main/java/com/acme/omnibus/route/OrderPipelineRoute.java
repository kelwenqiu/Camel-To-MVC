package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.Payment;
import com.acme.omnibus.processor.OrderValidator;
import com.acme.omnibus.strategy.PreserveOriginalStrategy;
import com.acme.omnibus.strategy.PriceAggregationStrategy;
import org.apache.camel.Exchange;
import org.apache.camel.LoggingLevel;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * Main order pipeline. Corresponds to the Controller → Service split in Spring MVC:
 * routes orchestrate, beans hold business logic; both map one-to-one to Controller / Service during conversion.
 *
 * <p>Coverage: choice / split / filter / multicast / recipientList / wireTap /
 * enrich / setProperty / convertBodyTo / removeHeaders / throttle / loop / delay.
 */
@Component
public class OrderPipelineRoute extends RouteBuilder {

    @Override
    public void configure() {

        // Validate → branch
        from("direct:validateOrder").routeId("order-validate")
                .streamCaching()
                .process(new OrderValidator())
                .choice()
                    .when(header("invalid").isEqualTo(Boolean.TRUE))
                        .to("direct:rejectOrder")
                    .otherwise()
                        .to("direct:acceptOrder")
                .end();

        // Accept: pricing → channel → persist → audit → event → notify → parallel post-processing
        from("direct:acceptOrder").routeId("order-accept")
                .setProperty("acceptedAt", simple("${date:now:yyyy-MM-dd'T'HH:mm:ss}"))
                .enrich("bean:pricingService?method=quote", new PriceAggregationStrategy())
                .recipientList(simple("direct:channel-${body.channel}")).ignoreInvalidEndpoints()
                .to("direct:persistOrder")
                .wireTap("direct:auditOrder").copy(true)
                .wireTap("direct:emitOrderEvent").copy(true)
                .to("direct:notifyCreated")
                .to("direct:fanout")
                .setHeader(Exchange.HTTP_RESPONSE_CODE, constant(201));

        from("direct:persistOrder").routeId("order-persist")
                .removeHeaders("CamelHttp*")
                .to("bean:orderRepository?method=save");

        from("direct:notifyCreated").routeId("order-notify")
                .onCompletion().modeBeforeConsumer().to("direct:completionLog").end()
                .to("bean:notificationService?method=sendCreated");

        // Note: onCompletion shares the Exchange with the main path; never modify body here,
        // otherwise the response body is replaced with audit text — a very common migration accident.
        from("direct:completionLog").routeId("order-completion-log")
                .log("completed route=${header.CamelRouteId} order=${header.id}")
                .to("bean:auditService?method=record");

        // Channel-specific handling: becomes strategy branches in a @Service after conversion
        from("direct:channel-WEB").routeId("channel-web")
                .setHeader("customerTier", constant("STANDARD"));
        from("direct:channel-APP").routeId("channel-app")
                .setHeader("customerTier", constant("MOBILE"));
        from("direct:channel-VIP").routeId("channel-vip")
                .setHeader("customerTier", constant("PLATINUM"));

        // Parallel post-processing: stock reservation + shipment creation. PreserveOriginalStrategy keeps the response body unchanged.
        from("direct:fanout").routeId("order-fanout")
                .multicast(new PreserveOriginalStrategy()).parallelProcessing()
                    .to("direct:reserveStock", "direct:createShipment")
                .end();

        from("direct:reserveStock").routeId("order-reserve")
                .split(simple("${body.lines}")).parallelProcessing().streaming()
                    .filter(simple("${body.qty} > 0"))
                    .to("bean:inventoryService?method=reserve")
                .end();

        from("direct:createShipment").routeId("order-ship")
                .to("bean:shippingService?method=createShipment");

        // Rejection: log → notify → return 400 directly.
        // Deliberately not throwing: validation failures are an "expected branch"; expressing them as exceptions makes
        // messaging entrypoints (JMS/Kafka) treat them as system failures and redeliver. The equivalent after conversion is
        // return ResponseEntity.badRequest() in the Controller.
        from("direct:rejectOrder").routeId("order-reject")
                .log(LoggingLevel.WARN, "order rejected: ${header.reason}")
                .to("bean:notificationService?method=sendRejected")
                .setHeader(Exchange.HTTP_RESPONSE_CODE, constant(400))
                .setHeader(Exchange.CONTENT_TYPE, constant("application/json"))
                .setBody(simple("{\"error\":\"${header.reason}\"}"));

        // Non-HTTP entrypoint: demonstrates conversion / throttling / loop / delay combinations
        from("direct:batchReplay").routeId("batch-replay")
                .convertBodyTo(String.class)
                .threads(4).maxPoolSize(8)
                .throttle(5).timePeriodMillis(1000)
                .loop(3)
                    .delay(50)
                    .to("direct:traceLog")
                .end()
                .log("replay done: ${body}");

        // Payment: transacted + idempotency + retries + dead letter; covered in the next class
        from("direct:settle").routeId("order-settle")
                .setBody(simple("settlement at ${header.acceptedAt}"))
                .to("bean:auditService?method=record");

        // JSON exit reused by REST and JMS/Kafka
        from("direct:orderAsJson").routeId("order-as-json")
                .marshal().json(JsonLibrary.Jackson);
    }
}
