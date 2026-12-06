package com.acme.mvc.repo;

import com.acme.mvc.model.Order;
import com.acme.mvc.model.StatusUpdate;
import org.springframework.stereotype.Repository;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * 内存仓储。ID 生成规则、排序、状态更新语义都与 Camel 侧 OrderRepository 保持一致 ——
 * 这些看似「实现细节」的东西会直接决定基线能否对齐：ORD-1001 必须从 1001 开始。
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
        all.sort(Comparator.comparing(o -> o.id));
        return all;
    }

    public List<Order> listByStatus(String status) {
        List<Order> all = new ArrayList<>();
        for (Order order : store.values()) {
            if (status == null || status.equalsIgnoreCase(order.status)) {
                all.add(order);
            }
        }
        all.sort(Comparator.comparing(o -> o.id));
        return all;
    }

    public Order save(Order order) {
        if (order.id == null || order.id.isEmpty()) {
            order.id = "ORD-" + sequence.incrementAndGet();
        }
        store.put(order.id, order);
        return order;
    }

    public Order setStatus(StatusUpdate update) {
        Order order = store.get(update.id);
        if (order == null) {
            return null;
        }
        order.status = update.status;
        if (update.note != null) {
            order.note = update.note;
        }
        return order;
    }

    public boolean delete(String id) {
        return store.remove(id) != null;
    }
}
