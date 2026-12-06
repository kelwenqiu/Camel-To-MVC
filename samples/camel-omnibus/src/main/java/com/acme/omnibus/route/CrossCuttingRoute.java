package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.springframework.stereotype.Component;

/**
 * 横切关注点：intercept / onCompletion / wireTap 目标 / 审计落点。
 *
 * <p>这些 route 在转换后没有一一对应的 Controller，
 * 通常会落到 HandlerInterceptor、@ControllerAdvice、ApplicationEvent 监听器。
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

        // 兜底：所有未匹配的 JMS 死信统一落审计
        from("jms:queue:ORDER_DLQ").routeId("order-dlq")
                .log("order dead letter: ${body}")
                .to("bean:auditService?method=record");
    }
}
