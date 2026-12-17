package com.acme.mvc.web;

import com.acme.mvc.model.Order;
import com.acme.mvc.model.OrderLine;
import com.acme.mvc.model.StatusUpdate;
import com.acme.mvc.repo.OrderRepository;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.List;

/**
 * Equivalent implementation of Camel rest("/orders").
 *
 * <p>Mapping: each method corresponds to one Camel rest verb + routeId; the 400 validation branch corresponds to
 * choice → direct:rejectOrder in Camel rather than throwing — this difference shows up in the 400
 * response body ({"error": reason} instead of Spring's default ProblemDetail).
 */
@RestController
@RequestMapping("/orders")
public class OrderController {

    private static final BigDecimal LIMIT = new BigDecimal("100000");
    private static final BigDecimal THRESHOLD = new BigDecimal("1000");

    private final OrderRepository repository;

    public OrderController(OrderRepository repository) {
        this.repository = repository;
    }

    @GetMapping("/{id}")
    public Order get(@PathVariable String id) {
        Order order = repository.findById(id);
        if (order == null) {
            throw new OrderNotFoundException(id);
        }
        return order;
    }

    @GetMapping
    public List<Order> list(@RequestParam(name = "status", required = false) String status) {
        return status == null ? repository.list() : repository.listByStatus(status);
    }

    @PostMapping
    public ResponseEntity<?> create(@RequestBody Order order) {
        String reason = validate(order);
        if (reason != null) {
            return ResponseEntity.badRequest().body(new ErrorBody(reason));
        }
        order.total = quote(order);
        repository.save(order);
        return ResponseEntity.status(201).body(order);
    }

    @PutMapping("/{id}/status")
    public Order updateStatus(@PathVariable String id, @RequestBody StatusUpdate update) {
        update.id = id;
        Order order = repository.setStatus(update);
        if (order == null) {
            throw new OrderNotFoundException(id);
        }
        return order;
    }

    @DeleteMapping("/{id}")
    public ResponseEntity<Void> delete(@PathVariable String id) {
        if (!repository.delete(id)) {
            throw new OrderNotFoundException(id);
        }
        return ResponseEntity.noContent().build();
    }

    /** Same order and wording as Camel OrderValidator so 400 error messages match character for character. */
    private String validate(Order order) {
        if (order == null) {
            return "order body is empty";
        }
        if (order.lines == null || order.lines.isEmpty()) {
            return "empty order";
        }
        BigDecimal total = BigDecimal.ZERO;
        for (OrderLine line : order.lines) {
            if (line.qty <= 0) {
                return "qty must be positive: " + line.sku;
            }
            total = total.add(line.unitPrice.multiply(BigDecimal.valueOf(line.qty)));
            if (total.compareTo(LIMIT) > 0) {
                return "order amount exceeds limit";
            }
        }
        return null;
    }

    /** Consistent with Camel PricingService: 5% off at 1000+, another 3% off for VIP, two decimal places. */
    private BigDecimal quote(Order order) {
        BigDecimal total = BigDecimal.ZERO;
        for (OrderLine line : order.lines) {
            total = total.add(line.unitPrice.multiply(BigDecimal.valueOf(line.qty)));
        }
        if (total.compareTo(THRESHOLD) > 0) {
            total = total.multiply(new BigDecimal("0.95"));
        }
        if ("VIP".equalsIgnoreCase(order.channel)) {
            total = total.multiply(new BigDecimal("0.97"));
        }
        return total.setScale(2, RoundingMode.HALF_UP);
    }

    // ---- Error mapping: corresponds to Camel's onException(ValidationException/OrderNotFoundException) ----

    static class ErrorBody {
        public String error;

        ErrorBody(String error) {
            this.error = error;
        }
    }

    public static class OrderNotFoundException extends RuntimeException {
        public OrderNotFoundException(String id) {
            super("order not found: " + id);
        }
    }

    @RestControllerAdvice
    static class ApiErrors {

        @ExceptionHandler(OrderNotFoundException.class)
        public ResponseEntity<ErrorBody> notFound(OrderNotFoundException ex) {
            return ResponseEntity.status(404).body(new ErrorBody(ex.getMessage()));
        }
    }
}
