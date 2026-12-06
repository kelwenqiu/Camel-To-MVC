package com.acme.omnibus.route;

import org.apache.camel.LoggingLevel;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.processor.idempotent.jdbc.JdbcMessageIdRepository;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;

/**
 * 可靠性：事务 / 幂等 / 重试 / 死信 / 负载均衡 / doTry-doCatch-doFinally。
 *
 * <p>这一组是转换中最容易「编译通过但语义变了」的部分：
 * transacted() 落到 @Transactional 时，异常类型决定回滚与否；
 * onException 的 maximumRedeliveries 在 Spring 里没有直接等价物，必须显式实现。
 */
@Component
public class ResilienceRoute extends RouteBuilder {

    private final DataSource dataSource;

    public ResilienceRoute(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    @Override
    public void configure() {

        // 全局死信通道：重试 2 次后进 ORDER_DLQ
        errorHandler(deadLetterChannel("jms:queue:ORDER_DLQ")
                .maximumRedeliveries(2)
                .redeliveryDelay(500)
                .useExponentialBackOff()
                .backOffMultiplier(2));

        // 支付失败重试 3 次，退避 200ms 起
        onException(IllegalStateException.class)
                .maximumRedeliveries(3)
                .redeliveryDelay(200)
                .useExponentialBackOff()
                .backOffMultiplier(2);

        // 幂等：同一个 paymentId 只处理一次，JDBC 仓储保证重启后仍生效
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

        // doTry/doCatch/doFinally：失败进重试队列，finally 一定要记账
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

        // 双收单行轮询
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
