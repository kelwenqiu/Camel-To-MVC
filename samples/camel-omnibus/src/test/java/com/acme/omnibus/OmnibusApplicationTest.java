package com.acme.omnibus;

import org.apache.camel.CamelContext;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 上下文冒烟测试：所有 route 能装配起来，说明示例工程本身是自洽的。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class OmnibusApplicationTest {

    @Autowired
    private CamelContext camelContext;

    @Test
    void allRoutesAreLoaded() {
        assertThat(camelContext.getRoute("order-validate")).isNotNull();
        assertThat(camelContext.getRoute("order-accept")).isNotNull();
        assertThat(camelContext.getRoute("file-ingest")).isNotNull();
        assertThat(camelContext.getRoute("jms-order-in")).isNotNull();
        assertThat(camelContext.getRoute("quartz-settlement")).isNotNull();
        assertThat(camelContext.getRoute("xml-legacy-import")).isNotNull();
    }
}
