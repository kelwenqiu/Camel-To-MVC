package com.acme.omnibus;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.OrderLine;
import com.acme.omnibus.model.StatusUpdate;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.ResponseEntity;

import java.math.BigDecimal;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * REST contract test. After conversion this test can be switched to MockMvc with unchanged assertions — part of "comparability".
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class RestOrderApiTest {

    @Autowired
    private TestRestTemplate rest;

    private Order sampleOrder() {
        Order order = new Order();
        order.setCustomerId("C-1");
        order.setChannel("WEB");
        OrderLine line = new OrderLine("SKU-1", 2, new BigDecimal("19.90"));
        order.setLines(List.of(line));
        return order;
    }

    @Test
    void createThenGet() {
        ResponseEntity<Order> created = rest.postForEntity("/api/orders", sampleOrder(), Order.class);
        assertThat(created.getStatusCode().value()).isEqualTo(201);
        assertThat(created.getBody()).isNotNull();
        String id = created.getBody().getId();
        assertThat(id).startsWith("ORD-");

        ResponseEntity<Order> fetched = rest.getForEntity("/api/orders/" + id, Order.class);
        assertThat(fetched.getStatusCode().value()).isEqualTo(200);
        assertThat(fetched.getBody().getCustomerId()).isEqualTo("C-1");
        assertThat(fetched.getBody().getTotal()).isEqualByComparingTo("39.80");
    }

    @Test
    void invalidOrderReturns400() {
        Order order = new Order();
        order.setCustomerId("C-1");
        order.setChannel("WEB");
        ResponseEntity<String> response = rest.postForEntity("/api/orders", order, String.class);
        assertThat(response.getStatusCode().value()).isEqualTo(400);
        assertThat(response.getBody()).contains("empty order");
    }

    @Test
    void unknownOrderReturns404() {
        ResponseEntity<String> response = rest.getForEntity("/api/orders/NOPE", String.class);
        assertThat(response.getStatusCode().value()).isEqualTo(404);
    }

    @Test
    void updateStatusAndDelete() {
        ResponseEntity<Order> created = rest.postForEntity("/api/orders", sampleOrder(), Order.class);
        String id = created.getBody().getId();

        StatusUpdate update = new StatusUpdate();
        update.setStatus("PAID");
        update.setNote("paid by card");
        rest.put("/api/orders/" + id + "/status", update);

        ResponseEntity<Order> fetched = rest.getForEntity("/api/orders/" + id, Order.class);
        assertThat(fetched.getBody().getStatus()).isEqualTo("PAID");

        rest.delete("/api/orders/" + id);
        assertThat(rest.getForEntity("/api/orders/" + id, String.class).getStatusCode().value()).isEqualTo(404);
    }
}
