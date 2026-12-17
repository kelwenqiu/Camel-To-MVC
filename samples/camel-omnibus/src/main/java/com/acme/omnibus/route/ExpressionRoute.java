package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.language.spel.SpelExpression;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

import static org.apache.camel.language.xpath.XPathBuilder.xpath;

/**
 * Typical usage of four expressions: xpath / jsonpath / spel / method.
 *
 * <p>The conversion challenge is not syntax but the "business rules hidden in expressions":
 * `/order/total > 10000` is a threshold rule that must become an explicit constant or config in Spring,
 * not stay buried in a string.
 */
@Component
public class ExpressionRoute extends RouteBuilder {

    @Override
    public void configure() {

        // XML entrypoint: body is an XML string
        from("direct:xmlOrderImport").routeId("expr-xml-import")
                .unmarshal().jaxb("com.acme.omnibus.model")
                .choice()
                    .when(xpath("/order/total > 10000"))
                        .to("direct:manualReview")
                    .otherwise()
                        .to("direct:persistOrder")
                .end();

        // JSON entrypoint: check with jsonpath first, then deserialize
        from("direct:jsonOrderImport").routeId("expr-json-import")
                .setHeader("needsReview", jsonpath("$.total > 100"))
                .filter(header("needsReview").isEqualTo(true))
                    .to("direct:manualReview")
                .end()
                .unmarshal().json(JsonLibrary.Jackson, Order.class);

        // method expression: call a Spring bean method
        from("direct:resolveCustomer").routeId("expr-method")
                .setBody(header("customerId"))
                .setHeader("customer", method("customerService", "findById"))
                .log("customer resolved: ${header.customer.name} (${header.customer.tier})");

        // SpEL: simple arithmetic; real projects mostly use it for rule computation
        from("direct:evaluateSpel").routeId("expr-spel")
                .setHeader("discounted", spel("100 * 0.95"))
                .log("spel result: ${header.discounted}");
    }

    private static SpelExpression spel(String expression) {
        return SpelExpression.spel(expression);
    }
}
