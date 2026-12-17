package com.acme.omnibus.service;

import com.acme.omnibus.model.Order;
import org.springframework.stereotype.Service;

import java.util.concurrent.atomic.AtomicInteger;

/**
 * Shipment creation. Returns a tracking number for multicast / enrich branch assertions.
 */
@Service
public class ShippingService {

    private final AtomicInteger sequence = new AtomicInteger(1);

    public String createShipment(Order order) {
        return "SHIP-" + sequence.getAndIncrement() + "-" + order.getId();
    }
}
