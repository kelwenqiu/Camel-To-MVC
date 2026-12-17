package com.acme.omnibus;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.OrderLine;
import com.acme.omnibus.service.OrderRepository;
import org.apache.camel.ProducerTemplate;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;

import java.math.BigDecimal;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * Main pipeline test: bypass HTTP and hit direct endpoints directly, verifying side effects of split / multicast / wireTap.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class OrderPipelineTest {

    @Autowired
    private ProducerTemplate template;

    @Autowired
    private OrderRepository repository;

    @Test
    void validOrderIsPersistedAndPriced() {
        Order order = new Order();
        order.setCustomerId("C-2");
        order.setChannel("APP");
        order.setLines(List.of(new OrderLine("SKU-2", 3, new BigDecimal("100.00"))));

        Order result = template.requestBody("direct:validateOrder", order, Order.class);

        assertThat(result.getId()).isNotNull();
        assertThat(repository.findById(result.getId())).isNotNull();
        assertThat(result.getTotal()).isEqualByComparingTo("300.00");
        assertThat(result.getStatus()).isEqualTo("NEW");
    }

    @Test
    void emptyOrderIsRejected() {
        Order order = new Order();
        order.setCustomerId("C-2");
        order.setChannel("APP");

        org.apache.camel.Exchange result = template.request("direct:validateOrder", exchange -> {
            exchange.getIn().setBody(order);
        });

        assertThat(result.getMessage().getBody(String.class)).contains("empty order");
        assertThat(result.getMessage().getHeader("CamelHttpResponseCode")).isEqualTo(400);
    }

    @Test
    void overLimitOrderIsRejected() {
        Order order = new Order();
        order.setCustomerId("C-2");
        order.setChannel("APP");
        order.setLines(List.of(new OrderLine("SKU-3", 2, new BigDecimal("60000.00"))));

        String body = template.requestBody("direct:validateOrder", order, String.class);

        assertThat(body).contains("order amount exceeds limit");
    }
}
