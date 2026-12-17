package com.acme.omnibus.service;

import com.acme.omnibus.model.Order;
import com.acme.omnibus.model.StatusUpdate;
import org.springframework.stereotype.Repository;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * In-memory repository. The sample does not introduce real database schemas; H2 + SQL component cover data-access EIPs.
 */
@Repository
public class OrderRepository {

    private final Map<String, Order> store = new ConcurrentHashMap<>();
    private final AtomicInteger sequence = new AtomicInteger(1000);

    public Order findById(String id) {
        return store.get(id);
    }

    public List<Order> list() {
        List<Order> all = new ArrayList<>(store.values());
        all.sort(Comparator.comparing(Order::getId));
        return all;
    }

    public List<Order> listByStatus(String status) {
        List<Order> all = new ArrayList<>();
        for (Order order : store.values()) {
            if (status == null || status.equalsIgnoreCase(order.getStatus())) {
                all.add(order);
            }
        }
        all.sort(Comparator.comparing(Order::getId));
        return all;
    }

    public Order save(Order order) {
        if (order.getId() == null || order.getId().isEmpty()) {
            order.setId("ORD-" + sequence.incrementAndGet());
        }
        store.put(order.getId(), order);
        return order;
    }

    /**
     * Single-parameter version for direct binding from Camel bean endpoints (no multi-parameter resolution).
     * The method name starts with set so callers outside Camel immediately recognize a write operation.
     */
    public Order setStatus(StatusUpdate update) {
        Order order = store.get(update.getId());
        if (order == null) {
            return null;
        }
        order.setStatus(update.getStatus());
        if (update.getNote() != null) {
            order.setNote(update.getNote());
        }
        return order;
    }

    public boolean delete(String id) {
        return store.remove(id) != null;
    }

    public int count() {
        return store.size();
    }
}
