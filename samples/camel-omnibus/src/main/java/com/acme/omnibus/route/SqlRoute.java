package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.springframework.stereotype.Component;

/**
 * SQL outbound: scheduled aggregation → split rows → write snapshot table.
 * After conversion this becomes two methods using @Scheduled + JdbcTemplate.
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
