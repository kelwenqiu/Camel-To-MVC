package com.acme.omnibus.model;

import java.math.BigDecimal;

public class Payment {

    private String id;
    private String orderId;
    private BigDecimal amount = BigDecimal.ZERO;
    private String status = "PENDING";
    private String method;

    public Payment() {
    }

    public Payment(String id, String orderId, BigDecimal amount, String method) {
        this.id = id;
        this.orderId = orderId;
        this.amount = amount;
        this.method = method;
    }

    public String getId() {
        return id;
    }

    public void setId(String id) {
        this.id = id;
    }

    public String getOrderId() {
        return orderId;
    }

    public void setOrderId(String orderId) {
        this.orderId = orderId;
    }

    public BigDecimal getAmount() {
        return amount;
    }

    public void setAmount(BigDecimal amount) {
        this.amount = amount;
    }

    public String getStatus() {
        return status;
    }

    public void setStatus(String status) {
        this.status = status;
    }

    public String getMethod() {
        return method;
    }

    public void setMethod(String method) {
        this.method = method;
    }
}
