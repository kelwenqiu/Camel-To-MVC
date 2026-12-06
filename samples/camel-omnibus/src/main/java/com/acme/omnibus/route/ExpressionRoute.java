package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.language.spel.SpelExpression;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

import static org.apache.camel.language.xpath.XPathBuilder.xpath;

/**
 * 四种表达式的典型用法：xpath / jsonpath / spel / method。
 *
 * <p>转换难点不在语法，而在「表达式里藏着的业务规则」：
 * `/order/total > 10000` 是一条阈值规则，Spring 里必须变成显式的常量或配置项，
 * 不能继续藏在字符串里。
 */
@Component
public class ExpressionRoute extends RouteBuilder {

    @Override
    public void configure() {

        // XML 入口：body 是 XML 字符串
        from("direct:xmlOrderImport").routeId("expr-xml-import")
                .unmarshal().jaxb("com.acme.omnibus.model")
                .choice()
                    .when(xpath("/order/total > 10000"))
                        .to("direct:manualReview")
                    .otherwise()
                        .to("direct:persistOrder")
                .end();

        // JSON 入口：先用 jsonpath 判断，再反序列化
        from("direct:jsonOrderImport").routeId("expr-json-import")
                .setHeader("needsReview", jsonpath("$.total > 100"))
                .filter(header("needsReview").isEqualTo(true))
                    .to("direct:manualReview")
                .end()
                .unmarshal().json(JsonLibrary.Jackson, Order.class);

        // method 表达式：调用 Spring bean 的方法
        from("direct:resolveCustomer").routeId("expr-method")
                .setBody(header("customerId"))
                .setHeader("customer", method("customerService", "findById"))
                .log("customer resolved: ${header.customer.name} (${header.customer.tier})");

        // SpEL：简单算术，真实项目里多为规则计算
        from("direct:evaluateSpel").routeId("expr-spel")
                .setHeader("discounted", spel("100 * 0.95"))
                .log("spel result: ${header.discounted}");
    }

    private static SpelExpression spel(String expression) {
        return SpelExpression.spel(expression);
    }
}
