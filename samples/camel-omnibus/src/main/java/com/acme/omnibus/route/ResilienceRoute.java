package com.acme.omnibus.route;

import org.apache.camel.LoggingLevel;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.processor.idempotent.jdbc.JdbcMessageIdRepository;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;

/**
 * Reliability: transactions / idempotency / retries / dead letter / load balancing / doTry-doCatch-doFinally.
 *
 * <p>This group is the part most likely to "compile but change semantics" during conversion:
 * when transacted() maps to @Transactional, exception type determines rollback;
 * onException maximumRedeliveries has no direct Spring equivalent and must be implemented explicitly.
 */
@Component
public class ResilienceRoute extends RouteBuilder {

    private final DataSource dataSource;

    public ResilienceRoute(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    @Override
    public void configure() {

        // Global dead-letter channel: enter ORDER_DLQ after 2 retries
        errorHandler(deadLetterChannel("jms:queue:ORDER_DLQ")
                .maximumRedeliveries(2)
                .redeliveryDelay(500)
                .useExponentialBackOff()
                .backOffMultiplier(2));

        // Payment failure retries 3 times, starting with 200ms backoff
        onException(IllegalStateException.class)
                .maximumRedeliveries(3)
                .redeliveryDelay(200)
                .useExponentialBackOff()
                .backOffMultiplier(2);

        // Idempotency: process each paymentId once; JDBC repository survives restarts
        from("direct:paymentSweep").routeId("payment-sweep")
                .idempotentConsumer(header("paymentId"), new JdbcMessageIdRepository(dataSource, "paymentSweep"))
                    .to("direct:processPayment")
                .end();

        from("direct:processPayment").routeId("payment-process")
                .transacted()
                .setProperty("payment", body())
                .to("bean:paymentGateway?method=capture")
                .choice()
                    .when(body().isEqualTo("DECLINED"))
                        .setBody(exchangeProperty("payment"))
                        .to("bean:notificationService?method=sendDeclined")
                        .throwException(new IllegalStateException("payment declined"))
                    .otherwise()
                        .setBody(exchangeProperty("payment"))
                        .to("bean:auditService?method=record")
                .end()
                .setBody(exchangeProperty("payment"));

        // doTry/doCatch/doFinally: failures go to retry queue; finally must always record the audit entry
        from("direct:paymentFallback").routeId("payment-fallback")
                .doTry()
                    .to("direct:processPayment")
                .doCatch(IllegalStateException.class)
                    .log(LoggingLevel.WARN, "payment failed, queue for retry: ${exception.message}")
                    .to("jms:queue:PAYMENT_RETRY")
                .doFinally()
                    .to("direct:paymentAudit")
                .end();

        from("direct:paymentAudit").routeId("payment-audit")
                .log("payment attempt finished for ${header.paymentId}");

        // Round-robin across two acquirer routes
        from("direct:captureBalanced").routeId("capture-balanced")
                .loadBalance().roundRobin()
                    .to("direct:acquirerA")
                    .to("direct:acquirerB")
                .end();

        from("direct:acquirerA").routeId("acquirer-a")
                .setHeader("acquirer", constant("A"))
                .to("direct:acquirerSink");

        from("direct:acquirerB").routeId("acquirer-b")
                .setHeader("acquirer", constant("B"))
                .to("direct:acquirerSink");

        from("direct:acquirerSink").routeId("acquirer-sink")
                .log("captured by acquirer ${header.acquirer}");
    }
}
