package com.acme.omnibus.route;

import com.acme.omnibus.model.Order;
import org.apache.camel.Exchange;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * JAXB / gzip / base64 数据格式链。
 *
 * <p>转换时这三个是最容易被「顺手删掉」的：JAXB 换成 Jackson 会丢 XML 命名空间，
 * gzip+base64 换成「直接存字符串」会改变存储体积与兼容性。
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

        // 反向：解压 → 反序列化，验证往返一致
        from("direct:readArchivedOrder").routeId("format-read")
                .unmarshal().base64()
                .unmarshal().gzipDeflater()
                .unmarshal().jaxb("com.acme.omnibus.model")
                .to("direct:orderAsJson");

        // 纯字符串转换：用于「只关心文本」的通道
        from("direct:toPlainText").routeId("format-string")
                .convertBodyTo(String.class);
    }
}
