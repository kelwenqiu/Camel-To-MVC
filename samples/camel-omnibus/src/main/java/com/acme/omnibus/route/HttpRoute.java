package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * 出站 HTTP。转换后是 RestClient / WebClient。
 *
 * <p>toD 是「运行时才确定 URI」，转换时最容易漏掉的一点：它不是常量 URL，
 * 而是一个模板，必须保留动态拼接的语义。
 */
@Component
public class HttpRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("direct:fetchRates").routeId("http-rates")
                .toD("http://{{omnibus.rates.host}}/rates?bridgeEndpoint=true&connectTimeout=2000&httpMethod=GET")
                .unmarshal().json(JsonLibrary.Jackson)
                .to("direct:applyRates");

        from("direct:healthProbe").routeId("http-health")
                .to("http://{{omnibus.rates.host}}/health?bridgeEndpoint=true&connectTimeout=1000")
                .convertBodyTo(String.class);
    }
}
