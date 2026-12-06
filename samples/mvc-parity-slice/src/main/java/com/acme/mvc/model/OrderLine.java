package com.acme.mvc.model;

import java.math.BigDecimal;

public class OrderLine {

    public String sku;
    public int qty;
    public BigDecimal unitPrice = BigDecimal.ZERO;
}
