package io.tape.sample;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.jdbc.support.KeyHolder;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.sql.PreparedStatement;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.List;

@Repository
public class OrderRepository {

    private final JdbcTemplate jdbc;

    public OrderRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public ProductRow findProduct(String sku) {
        List<ProductRow> rows = jdbc.query(
                "select sku, name, unit_price from products where sku = ?",
                (rs, rowNum) -> new ProductRow(rs.getString("sku"), rs.getString("name"), rs.getBigDecimal("unit_price")),
                sku);
        return rows.isEmpty() ? null : rows.get(0);
    }

    public long insertOrder(String customer, String sku, int qty, BigDecimal unitPrice, BigDecimal total,
                            String status, LocalDateTime createdAt) {
        KeyHolder keyHolder = new GeneratedKeyHolder();
        jdbc.update(connection -> {
            PreparedStatement ps = connection.prepareStatement(
                    "insert into orders (customer, sku, qty, unit_price, total, status, created_at) values (?, ?, ?, ?, ?, ?, ?)",
                    Statement.RETURN_GENERATED_KEYS);
            ps.setString(1, customer);
            ps.setString(2, sku);
            ps.setInt(3, qty);
            ps.setBigDecimal(4, unitPrice);
            ps.setBigDecimal(5, total);
            ps.setString(6, status);
            ps.setTimestamp(7, Timestamp.valueOf(createdAt));
            return ps;
        }, keyHolder);
        Number key = keyHolder.getKey();
        if (key == null) {
            throw new IllegalStateException("no generated key returned for inserted order");
        }
        return key.longValue();
    }

    public OrderRow findOrder(long id) {
        List<OrderRow> rows = jdbc.query(
                "select id, customer, sku, qty, unit_price, total, status, created_at from orders where id = ?",
                (rs, rowNum) -> new OrderRow(
                        rs.getLong("id"),
                        rs.getString("customer"),
                        rs.getString("sku"),
                        rs.getInt("qty"),
                        rs.getBigDecimal("unit_price"),
                        rs.getBigDecimal("total"),
                        rs.getString("status"),
                        rs.getTimestamp("created_at").toLocalDateTime()),
                id);
        return rows.isEmpty() ? null : rows.get(0);
    }

    public record ProductRow(String sku, String name, BigDecimal unitPrice) {
    }

    public record OrderRow(long id, String customer, String sku, int qty, BigDecimal unitPrice, BigDecimal total,
                           String status, LocalDateTime createdAt) {
    }
}
