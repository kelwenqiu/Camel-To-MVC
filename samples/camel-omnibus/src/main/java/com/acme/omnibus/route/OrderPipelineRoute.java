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
 * 订单主链路。对应 Spring MVC 的 Controller → Service 拆分：
 * route 是编排，bean 是业务，两者在转换时一比一落到 Controller / Service。
 *
 * <p>覆盖点：choice / split / filter / multicast / recipientList / wireTap /
 * enrich / setProperty / convertBodyTo / removeHeaders / throttle / loop / delay。
 */
@Component
public class OrderPipelineRoute extends RouteBuilder {

    @Override
    public void configure() {

        // 校验 → 分支
        from("direct:validateOrder").routeId("order-validate")
                .streamCaching()
                .process(new OrderValidator())
                .choice()
                    .when(header("invalid").isEqualTo(Boolean.TRUE))
                        .to("direct:rejectOrder")
                    .otherwise()
                        .to("direct:acceptOrder")
                .end();

        // 受理：定价 → 渠道 → 落库 → 审计 → 事件 → 通知 → 并行后处理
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

        // 注意：onCompletion 与主链路共用 Exchange，这里绝不能改 body，
        // 否则响应体会被替换成审计文本 —— 这是迁移时最常见的一类事故。
        from("direct:completionLog").routeId("order-completion-log")
                .log("completed route=${header.CamelRouteId} order=${header.id}")
                .to("bean:auditService?method=record");

        // 各渠道的差异化处理：转换后就是 @Service 里的策略分支
        from("direct:channel-WEB").routeId("channel-web")
                .setHeader("customerTier", constant("STANDARD"));
        from("direct:channel-APP").routeId("channel-app")
                .setHeader("customerTier", constant("MOBILE"));
        from("direct:channel-VIP").routeId("channel-vip")
                .setHeader("customerTier", constant("PLATINUM"));

        // 并行后处理：库存预留 + 运单创建。PreserveOriginalStrategy 保证响应体不变。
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

        // 拒单：日志 → 通知 → 直接给出 400。
        // 这里刻意不用抛异常：校验失败是「预期内分支」，用异常表达会让
        // 消息入口（JMS/Kafka）把它当成系统故障而重投。转换后对应
        // Controller 里 return ResponseEntity.badRequest() 的分支。
        from("direct:rejectOrder").routeId("order-reject")
                .log(LoggingLevel.WARN, "order rejected: ${header.reason}")
                .to("bean:notificationService?method=sendRejected")
                .setHeader(Exchange.HTTP_RESPONSE_CODE, constant(400))
                .setHeader(Exchange.CONTENT_TYPE, constant("application/json"))
                .setBody(simple("{\"error\":\"${header.reason}\"}"));

        // 非 HTTP 入口：演示 转换 / 限流 / 循环 / 延迟 的组合
        from("direct:batchReplay").routeId("batch-replay")
                .convertBodyTo(String.class)
                .threads(4).maxPoolSize(8)
                .throttle(5).timePeriodMillis(1000)
                .loop(3)
                    .delay(50)
                    .to("direct:traceLog")
                .end()
                .log("replay done: ${body}");

        // 支付：transacted + 幂等 + 重试 + 死信，放下一个类里
        from("direct:settle").routeId("order-settle")
                .setBody(simple("settlement at ${header.acceptedAt}"))
                .to("bean:auditService?method=record");

        // 供 REST 与 JMS/Kafka 复用的 JSON 出口
        from("direct:orderAsJson").routeId("order-as-json")
                .marshal().json(JsonLibrary.Jackson);
    }
}
