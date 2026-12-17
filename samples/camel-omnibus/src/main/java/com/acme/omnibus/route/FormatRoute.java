package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import org.apache.camel.Exchange;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * JAXB / gzip / base64 data format chain.
 *
 * <p>These three are the easiest to "casually delete" during conversion: replacing JAXB with Jackson loses XML namespaces,
 * replacing gzip+base64 with "store the string directly" changes storage size and compatibility.
 */
@Component
public class FormatRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("direct:exportOrderXml").routeId("format-xml-export")
                .marshal().jaxb("com.acme.omnibus.model")
                .to("direct:compressPayload");

        from("direct:compressPayload").routeId("format-gzip")
                .marshal().gzipDeflater()
                .marshal().base64()
                .to("direct:archivePayload");

        from("direct:archivePayload").routeId("format-archive")
                .setHeader(Exchange.FILE_NAME, simple("order-${header.id}.b64"))
                .to("file:{{omnibus.outbox.dir}}");

        // Reverse: decompress → deserialize to verify round-trip equality
        from("direct:readArchivedOrder").routeId("format-read")
                .unmarshal().base64()
                .unmarshal().gzipDeflater()
                .unmarshal().jaxb("com.acme.omnibus.model")
                .to("direct:orderAsJson");

        // Plain string conversion: for channels that only care about text
        from("direct:toPlainText").routeId("format-string")
                .convertBodyTo(String.class);
    }
}
