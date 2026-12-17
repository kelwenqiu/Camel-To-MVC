package com.acme.omnibus.model;

import jakarta.xml.bind.annotation.XmlRegistry;

/**
 * JAXB entry point. When camel-jaxb looks up the package via contextPath, it needs ObjectFactory or jaxb.index.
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
