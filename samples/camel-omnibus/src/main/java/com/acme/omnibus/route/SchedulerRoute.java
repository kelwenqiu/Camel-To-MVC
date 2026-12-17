package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * Scheduling entrypoints: timer / quartz(cron) / pollEnrich / resequence.
 *
 * <p>timer and quartz both map to @Scheduled after conversion, but trigger semantics differ:
 * timer's period waits after the previous run finishes, fixedRate is fixed frequency — the report flags this as a difference.
 */
@Component
public class SchedulerRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("timer:heartbeat?period=60000&delay=45000").routeId("timer-heartbeat")
                .log("heartbeat at ${date:now:HH:mm:ss}");

        from("quartz:nightlySettlement?cron=0+0+2+*+*+?").routeId("quartz-settlement")
                .to("direct:reloadRates")
                .to("direct:settle");

        from("direct:reloadRates").routeId("rate-reload")
                .pollEnrich("file:{{omnibus.ingest.dir}}?noop=true&fileName=rates.json", 2000)
                .choice()
                    .when(body().isNull())
                        .log("no rates file, keep previous")
                    .otherwise()
                        .unmarshal().json(JsonLibrary.Jackson)
                        .to("direct:applyRates")
                .end();

        from("direct:applyRates").routeId("rate-apply")
                .setHeader("ratesUpdatedAt", simple("${date:now:yyyy-MM-dd HH:mm:ss}"))
                .log("rates applied: ${body}");

        // Reorder out-of-order events: batch + timeout; after conversion, sort by seq and process in batches
        from("direct:resequenceEvents").routeId("event-resequence")
                .resequence(header("seq")).batch().size(10).timeout(1000)
                .to("direct:traceLog");
    }
}
