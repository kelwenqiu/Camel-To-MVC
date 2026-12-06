package com.acme.omnibus.model;

import jakarta.xml.bind.annotation.XmlRegistry;

/**
 * JAXB 入口。camel-jaxb 用 contextPath 找包时，需要 ObjectFactory 或 jaxb.index。
 */
@XmlRegistry
public class ObjectFactory {

    public Order createOrder() {
        return new Order();
    }

    public OrderLine createOrderLine() {
        return new OrderLine();
    }
}
