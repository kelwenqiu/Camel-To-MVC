package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.StatusUpdate;
import com.acme.omnibus.processor.MissingOrderProcessor;
import com.acme.omnibus.processor.StatusIdBinder;
import com.acme.omnibus.support.OrderNotFoundException;
import com.acme.omnibus.support.ValidationException;
import org.apache.camel.Exchange;
import org.apache.camel.LoggingLevel;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.rest.RestBindingMode;
import org.springframework.stereotype.Component;

/**
 * REST 入口。对应 Spring MVC 里的 @RestController —— 一个 rest() 块 = 一个 Controller。
 *
 * <p>覆盖点：GET/POST/PUT/DELETE、路径参数、query 参数、请求/响应类型绑定、
 * 全局 onException 到 HTTP 状态码的映射。
 */
@Component
public class RestOrderRoute extends RouteBuilder {

    @Override
    public void configure() {

        // 所有 REST 入口统一留痕，等价于 Spring 的 HandlerInterceptor
        interceptFrom("servlet:*").to("direct:traceLog");

        restConfiguration()
                .component("servlet")
                .bindingMode(RestBindingMode.json)
                .dataFormatProperty("prettyPrint", "true")
                .enableCORS(true);

        // 校验失败 → 400，对应 Spring 的 @ExceptionHandler(ValidationException)
        onException(ValidationException.class)
                .handled(true)
                .log(LoggingLevel.WARN, "bad request: ${exception.message}")
                .setHeader(Exchange.HTTP_RESPONSE_CODE, constant(400))
                .setHeader(Exchange.CONTENT_TYPE, constant("application/json"))
                .setBody(simple("{\"error\":\"${exception.message}\"}"));

        // 订单不存在 → 404
        onException(OrderNotFoundException.class)
                .handled(true)
                .log(LoggingLevel.WARN, "not found: ${exception.message}")
                .setHeader(Exchange.HTTP_RESPONSE_CODE, constant(404))
                .setHeader(Exchange.CONTENT_TYPE, constant("application/json"))
                .setBody(simple("{\"error\":\"${exception.message}\"}"));

        rest("/orders")
                .get("/{id}").routeId("rest-order-get")
                    .to("direct:loadOrder")
                .get().routeId("rest-order-list")
                    .to("direct:listOrders")
                .post().routeId("rest-order-create")
                    .type(Order.class)
                    .to("direct:validateOrder")
                .put("/{id}/status").routeId("rest-order-status")
                    .type(StatusUpdate.class)
                    .to("direct:updateStatus")
                .delete("/{id}").routeId("rest-order-delete")
                    .to("direct:deleteOrder");

        // ---- 读路径 ----
        from("direct:loadOrder").routeId("order-load")
                .setBody(header("id"))
                .to("bean:orderRepository?method=findById")
                .filter(body().isNull()).process(new MissingOrderProcessor())
                .end();

        from("direct:listOrders").routeId("order-list")
                .choice()
                    .when(header("status").isNotNull())
                        .setBody(header("status"))
                        .to("bean:orderRepository?method=listByStatus")
                    .otherwise()
                        .to("bean:orderRepository?method=list")
                .end();

        // ---- 写路径 ----
        from("direct:updateStatus").routeId("order-status")
                .process(new StatusIdBinder())
                .to("bean:orderRepository?method=setStatus")
                .filter(body().isNull()).process(new MissingOrderProcessor())
                .end();

        from("direct:deleteOrder").routeId("order-delete")
                .setBody(header("id"))
                .to("bean:orderRepository?method=delete")
                .choice()
                    .when(body().isEqualTo(false))
                        .process(new MissingOrderProcessor())
                .end()
                .setBody(constant(null));
    }
}
