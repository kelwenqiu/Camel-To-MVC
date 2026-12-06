package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.dataformat.JsonLibrary;
import org.springframework.stereotype.Component;

/**
 * 调度入口：timer / quartz(cron) / pollEnrich / resequence。
 *
 * <p>timer 与 quartz 在转换后的落点都是 @Scheduled，但触发语义不同：
 * timer 的 period 是「上一次结束后再等」，fixedRate 是「固定频率」——报告里会作为差异项。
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

        // 乱序事件重排：batch + timeout，转换后对应「按 seq 排序后分批处理」
        from("direct:resequenceEvents").routeId("event-resequence")
                .resequence(header("seq")).batch().size(10).timeout(1000)
                .to("direct:traceLog");
    }
}
