package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.springframework.stereotype.Component;

/**
 * SQL 出口：定时汇总 → 拆行 → 写快照表。
 * 转换后就是 @Scheduled + JdbcTemplate 的两个方法。
 */
@Component
public class SqlRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("timer:orderStats?period=60000&delay=40000").routeId("sql-order-stats")
                .to("sql:{{omnibus.sql.stats}}?dataSource=#dataSource")
                .split(body()).streaming()
                    .to("direct:statRow")
                .end()
                .log("order stats refreshed");

        from("direct:statRow").routeId("sql-stat-row")
                .to("sql:{{omnibus.sql.insertStat}}?dataSource=#dataSource");
    }
}
