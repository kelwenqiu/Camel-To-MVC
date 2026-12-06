package com.acme.omnibus.service;

import com.acme.omnibus.model.Order;
import org.springframework.stereotype.Service;

import java.util.concurrent.atomic.AtomicInteger;

/**
 * 运单创建。返回运单号，供 multicast / enrich 分支断言。
 */
@Service
public class ShippingService {

    private final AtomicInteger sequence = new AtomicInteger(1);

    public String createShipment(Order order) {
        return "SHIP-" + sequence.getAndIncrement() + "-" + order.getId();
    }
}
