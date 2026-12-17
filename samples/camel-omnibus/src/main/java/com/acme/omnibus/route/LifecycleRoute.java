package com.acme.omnibus.route;

import org.apache.camel.builder.RouteBuilder;
import org.springframework.stereotype.Component;

/**
 * Lifecycle: autoStartup / startupOrder / routeGroup / manual start-stop via controlbus.
 *
 * <p>After conversion this usually becomes @ConditionalOnProperty + Actuator endpoints, with no corresponding Controller.
 */
@Component
public class LifecycleRoute extends RouteBuilder {

    @Override
    public void configure() {

        from("seda:lifecycle?concurrentConsumers=1").routeId("lifecycle-route")
                .autoStartup(false)
                .startupOrder(100)
                .routeGroup("maintenance")
                .routeDescription("Manually started maintenance task")
                .log("lifecycle tick at ${date:now:HH:mm:ss}");

        from("direct:startLifecycle").routeId("control-start")
                .to("controlbus:route?routeId=lifecycle-route&action=start");

        from("direct:stopLifecycle").routeId("control-stop")
                .to("controlbus:route?routeId=lifecycle-route&action=stop");
    }
}
