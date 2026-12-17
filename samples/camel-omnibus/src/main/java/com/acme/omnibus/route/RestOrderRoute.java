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
 * REST entrypoint. Corresponds to @RestController in Spring MVC — one rest() block = one Controller.
 *
 * <p>Coverage: GET/POST/PUT/DELETE, path params, query params, request/response type binding,
 * global onException to HTTP status mapping.
 */
@Component
public class RestOrderRoute extends RouteBuilder {

    @Override
    public void configure() {

        // All REST entrypoints leave a trace uniformly, equivalent to Spring's HandlerInterceptor
        interceptFrom("servlet:*").to("direct:traceLog");

        restConfiguration()
                .component("servlet")
                .bindingMode(RestBindingMode.json)
                .dataFormatProperty("prettyPrint", "true")
                .enableCORS(true);

        // Validation failure → 400, corresponding to Spring's @ExceptionHandler(ValidationException)
        onException(ValidationException.class)
                .handled(true)
                .log(LoggingLevel.WARN, "bad request: ${exception.message}")
                .setHeader(Exchange.HTTP_RESPONSE_CODE, constant(400))
                .setHeader(Exchange.CONTENT_TYPE, constant("application/json"))
                .setBody(simple("{\"error\":\"${exception.message}\"}"));

        // Order not found → 404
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

        // ---- read paths ----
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

        // ---- write paths ----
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
