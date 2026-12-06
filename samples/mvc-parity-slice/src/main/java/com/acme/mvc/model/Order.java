package com.acme.mvc.model;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;

/**
 * 与 Camel 版 Order 字段同名同序 —— 字段顺序不影响语义比较，但影响可读性。
 */
public class Order {

    public String id;
    public String customerId;
    public String channel;
    public String status = "NEW";
    public String note;
    public BigDecimal total = BigDecimal.ZERO;
    public List<OrderLine> lines = new ArrayList<>();
}
