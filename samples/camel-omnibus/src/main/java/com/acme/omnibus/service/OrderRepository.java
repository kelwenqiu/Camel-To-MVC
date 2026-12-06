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
 * 内存仓储。示例工程不引入真实数据库表结构，只用 H2 + SQL 组件覆盖数据访问类 EIP。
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
     * 单参数版本，方便 Camel bean 端点直接绑定（不需要多参数解析）。
     * 方法名以 set 开头，Camel 之外的调用方也能一眼看出是写操作。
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
