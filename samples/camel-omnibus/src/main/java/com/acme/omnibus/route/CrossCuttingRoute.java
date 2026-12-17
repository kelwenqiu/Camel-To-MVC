package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.springframework.stereotype.Component;

/**
 * Cross-cutting concerns: intercept / onCompletion / wireTap targets / audit sinks.
 *
 * <p>These routes have no one-to-one Controller after conversion;
 * they typically become HandlerInterceptor, @ControllerAdvice, or ApplicationEvent listeners.
 */
@Component
public class CrossCuttingRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("direct:traceLog").routeId("trace-log")
                .log("trace route=${header.CamelRouteId} body=${body}");

        from("direct:auditOrder").routeId("order-audit")
                .setBody(simple("order ${body.id} accepted at ${header.acceptedAt}"))
                .to("bean:auditService?method=record");

        from("direct:manualReview").routeId("manual-review")
                .setHeader("manualReview", constant(true))
                .log("manual review required: ${body.id}")
                .to("direct:auditOrder");

        // Fallback: all unmatched JMS dead letters go to audit
        from("jms:queue:ORDER_DLQ").routeId("order-dlq")
                .log("order dead letter: ${body}")
                .to("bean:auditService?method=record");
    }
}
