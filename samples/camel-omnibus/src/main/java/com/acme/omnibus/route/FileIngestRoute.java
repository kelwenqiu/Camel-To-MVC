package com.acme.omnibus.route;

import com.acme.omnibus.processor.CsvLineProcessor;
import org.apache.camel.Exchange;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.apache.camel.processor.aggregate.GroupedBodyAggregationStrategy;
import org.springframework.stereotype.Component;

/**
 * 文件接入：CSV → 行对象 → 聚合 → JSON 落盘。
 * 对应 Spring 的 @Scheduled 目录轮询 + Batch 处理，或 Spring Integration 的 file adapter。
 *
 * <p>覆盖点：file consumer 的 move/moveFailed/readLock/include，csv 反序列化，
 * split + streaming，aggregate 的 completionSize / completionTimeout。
 */
@Component
public class FileIngestRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("file:{{omnibus.ingest.dir}}?move=.done&moveFailed=.error&readLock=changed"
                + "&delay=500&initialDelay=500&include=.*\\.csv")
                .routeId("file-ingest")
                .unmarshal().csv()
                .split(body()).streaming()
                    .filter(simple("${body[0]} != 'sku'"))
                    .process(new CsvLineProcessor())
                    .to("seda:orderLines")
                .end()
                .log("file ingested: ${header.CamelFileName}");

        from("direct:lineAggregate").routeId("line-aggregate")
                .aggregate(header("orderId"), new GroupedBodyAggregationStrategy())
                    .completionSize(3)
                    .completionTimeout(2000)
                    .marshal().json(JsonLibrary.Jackson)
                    .setHeader(Exchange.FILE_NAME, simple("lines-${date:now:yyyyMMddHHmmssSSS}.json"))
                    .to("file:{{omnibus.outbox.dir}}")
                .end();
    }
}
