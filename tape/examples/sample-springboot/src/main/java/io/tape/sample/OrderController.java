package io.tape.sample;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api")
public class OrderController {

    private final OrderService orderService;
    private final PricingClient pricingClient;

    public OrderController(OrderService orderService, PricingClient pricingClient) {
        this.orderService = orderService;
        this.pricingClient = pricingClient;
    }

    @PostMapping("/orders")
    public ResponseEntity<Dtos.OrderResponse> createOrder(@RequestBody Dtos.CreateOrderRequest request) {
        return ResponseEntity.status(HttpStatus.CREATED).body(orderService.createOrder(request));
    }

    @GetMapping("/orders/{id}")
    public Dtos.OrderResponse getOrder(@PathVariable long id) {
        return orderService.getOrder(id);
    }

    @GetMapping(value = "/orders/{id}/confirmation", produces = MediaType.TEXT_PLAIN_VALUE)
    public String getConfirmation(@PathVariable long id) {
        return orderService.getConfirmation(id);
    }

    @PostMapping(value = "/echo", produces = MediaType.APPLICATION_JSON_VALUE)
    public String echo(@RequestBody String message) {
        return pricingClient.echo(message);
    }

    @GetMapping("/products/{sku}")
    public Dtos.ProductView getProduct(@PathVariable String sku) {
        return orderService.getProduct(sku);
    }
}
