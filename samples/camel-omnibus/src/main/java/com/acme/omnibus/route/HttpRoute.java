package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * Outbound HTTP. Becomes RestClient / WebClient after conversion.
 *
 * <p>toD determines the URI at runtime — the easiest thing to miss during conversion: it is not a constant URL
 * but a template, and dynamic interpolation semantics must be preserved.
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
