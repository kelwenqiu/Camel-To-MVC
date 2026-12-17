package com.acme.mvc.model;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;

/**
 * Same field names and order as the Camel version of Order — field order does not affect semantic comparison but improves readability.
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
