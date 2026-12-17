package com.acme.omnibus.route;

import com.acme.omnibus.processor.CsvLineProcessor;
import org.apache.camel.Exchange;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.apache.camel.processor.aggregate.GroupedBodyAggregationStrategy;
import org.springframework.stereotype.Component;

/**
 * File ingestion: CSV → line objects → aggregation → JSON output on disk.
 * Corresponds to @Scheduled directory polling + batch processing in Spring, or Spring Integration's file adapter.
 *
 * <p>Coverage: file consumer move/moveFailed/readLock/include, CSV deserialization,
 * split + streaming, aggregate completionSize / completionTimeout.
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
