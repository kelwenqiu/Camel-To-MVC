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
 * 内存仓储。XML 里通过 bean:orderStore?method=... 调用，方法签名要保持单参数，
 * 否则 Camel 的 bean 绑定会去做多参数解析，迁移时容易踩到。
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
