package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.springframework.stereotype.Component;

/**
 * 生命周期：autoStartup / startupOrder / routeGroup / controlbus 手工启停。
 *
 * <p>转换后通常落到 @ConditionalOnProperty + Actuator 端点，不会有对应的 Controller。
 */
@Component
public class LifecycleRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("seda:lifecycle?concurrentConsumers=1").routeId("lifecycle-route")
                .autoStartup(false)
                .startupOrder(100)
                .routeGroup("maintenance")
                .routeDescription("手工启停的维护任务")
                .log("lifecycle tick at ${date:now:HH:mm:ss}");

        from("direct:startLifecycle").routeId("control-start")
                .to("controlbus:route?routeId=lifecycle-route&action=start");

        from("direct:stopLifecycle").routeId("control-stop")
                .to("controlbus:route?routeId=lifecycle-route&action=stop");
    }
}
