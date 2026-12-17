package io.tape.sample;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.LocalDateTime;
import java.time.temporal.ChronoUnit;

@Service
public class OrderService {

    private final OrderRepository repository;
    private final PricingClient pricingClient;
    private final ApplicationEventPublisher eventPublisher;
    private final Path filesDir;
    private final boolean changedVariant;

    public OrderService(OrderRepository repository, PricingClient pricingClient,
                        ApplicationEventPublisher eventPublisher,
                        @Value("${tape.sample.files-dir:target/sample-files}") String filesDir,
                        @Value("${tape.demo.variant:same}") String variant) {
        this.repository = repository;
        this.pricingClient = pricingClient;
        this.eventPublisher = eventPublisher;
        this.filesDir = Paths.get(filesDir).toAbsolutePath().normalize();
        this.changedVariant = "changed".equalsIgnoreCase(variant);
    }

    @Transactional
    public Dtos.OrderResponse createOrder(Dtos.CreateOrderRequest request) {
        if (request == null || request.customer() == null || request.customer().isBlank()
                || request.sku() == null || request.sku().isBlank()
                || request.qty() == null || request.qty() <= 0) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "customer, sku and a positive qty are required");
        }
        OrderRepository.ProductRow product = repository.findProduct(request.sku());
        if (product == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "product not found: " + request.sku());
        }

        // Outbound HTTP call to the separate pricing service.
        Dtos.PricingQuote quote = pricingClient.quote(request.sku(), request.qty());
        BigDecimal unitPrice = quote.unitPrice() == null ? product.unitPrice() : quote.unitPrice();
        BigDecimal total = quote.total() == null
                ? unitPrice.multiply(BigDecimal.valueOf(request.qty())).setScale(2, RoundingMode.HALF_UP)
                : quote.total();

        // The "changed" variant simulates a behaviour regression introduced by a refactor or dependency upgrade.
        String status = changedVariant ? "CONFIRMED" : "CREATED";
        LocalDateTime createdAt = LocalDateTime.now().truncatedTo(ChronoUnit.SECONDS);

        long id = repository.insertOrder(request.customer(), request.sku(), request.qty(), unitPrice, total, status, createdAt);
        Dtos.OrderResponse response = new Dtos.OrderResponse(id, request.customer(), request.sku(), request.qty(),
                unitPrice, total, status, createdAt.toString());
        writeConfirmation(response);
        // In-process message/event emitted when an order is created.
        eventPublisher.publishEvent(new OrderCreatedEvent(id, request.customer(), request.sku(), request.qty(),
                total, status));
        return response;
    }

    @Transactional(readOnly = true)
    public Dtos.OrderResponse getOrder(long id) {
        OrderRepository.OrderRow row = repository.findOrder(id);
        if (row == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "order not found: " + id);
        }
        return new Dtos.OrderResponse(row.id(), row.customer(), row.sku(), row.qty(), row.unitPrice(), row.total(),
                row.status(), row.createdAt().toString());
    }

    public Dtos.ProductView getProduct(String sku) {
        OrderRepository.ProductRow product = repository.findProduct(sku);
        if (product == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "product not found: " + sku);
        }
        return new Dtos.ProductView(product.sku(), product.name(), product.unitPrice());
    }

    public String getConfirmation(long id) {
        Path file = confirmationFile(id);
        try {
            return Files.readString(file, StandardCharsets.UTF_8);
        } catch (IOException e) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "confirmation not found for order " + id);
        }
    }

    private void writeConfirmation(Dtos.OrderResponse order) {
        Path file = confirmationFile(order.id());
        String text = "Order " + order.id() + " | customer=" + order.customer() + " | sku=" + order.sku()
                + " | qty=" + order.qty() + " | total=" + order.total().toPlainString()
                + " | status=" + order.status() + "\n";
        try {
            Files.createDirectories(file.getParent());
            Files.writeString(file, text, StandardCharsets.UTF_8);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private Path confirmationFile(long id) {
        return filesDir.resolve("out").resolve("order-" + id + ".txt");
    }
}
