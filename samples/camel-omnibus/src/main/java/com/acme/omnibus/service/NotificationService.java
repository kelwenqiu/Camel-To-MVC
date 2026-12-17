package com.acme.omnibus.service;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.Payment;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

/**
 * Notification outbound. In real projects this is email / SMS / IM; here it only logs, for easy test assertions.
 */
@Service
public class NotificationService {

    private static final Logger log = LoggerFactory.getLogger(NotificationService.class);

    public void sendCreated(Order order) {
        log.info("notify created: {} to {}", order.getId(), order.getCustomerId());
    }

    public void sendRejected(Order order) {
        log.warn("notify rejected: {} reason={}", order.getId(), order.getNote());
    }

    public void sendDeclined(Payment payment) {
        log.warn("notify declined: {} amount={}", payment.getId(), payment.getAmount());
    }

    public void sendShipped(Order order) {
        log.info("notify shipped: {}", order.getId());
    }
}
