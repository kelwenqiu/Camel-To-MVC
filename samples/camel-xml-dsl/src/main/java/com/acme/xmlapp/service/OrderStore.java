package com.acme.xmlapp.service;

import com.acme.xmlapp.model.Order;
import com.acme.xmlapp.model.StatusUpdate;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * In-memory repository. XML calls it via bean:orderStore?method=...; method signatures keep a single parameter,
 * otherwise Camel's bean binding falls back to multi-parameter resolution, a common migration pitfall.
 */
@Component("orderStore")
public class OrderStore {

    private final Map<String, Order> store = new ConcurrentHashMap<>();
    private final AtomicInteger sequence = new AtomicInteger(1000);

    public List<Order> list() {
        List<Order> all = new ArrayList<>(store.values());
        all.sort(Comparator.comparing(Order::getId));
        return all;
    }

    public Order findById(String id) {
        return id == null ? null : store.get(id);
    }

    public Order save(Order order) {
        if (order.getId() == null || order.getId().isEmpty()) {
            order.setId("ORD-" + sequence.incrementAndGet());
        }
        store.put(order.getId(), order);
        return order;
    }

    public Order setStatus(StatusUpdate update) {
        Order order = store.get(update.getId());
        if (order == null) {
            return null;
        }
        order.setStatus(update.getStatus());
        order.setNote(update.getNote());
        return order;
    }

    public boolean delete(String id) {
        return id != null && store.remove(id) != null;
    }

    public int count() {
        return store.size();
    }
}
