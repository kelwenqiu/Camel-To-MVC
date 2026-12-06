package com.acme.omnibus.service;

import com.acme.omnibus.model.Customer;
import org.springframework.stereotype.Service;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

@Service
public class CustomerService {

    private final Map<String, Customer> customers = new ConcurrentHashMap<>();

    public CustomerService() {
        customers.put("C-1", new Customer("C-1", "Ada", "GOLD", "ada@example.com"));
        customers.put("C-2", new Customer("C-2", "Linus", "SILVER", "linus@example.com"));
        customers.put("VIP-1", new Customer("VIP-1", "Grace", "PLATINUM", "grace@example.com"));
    }

    public Customer findById(String id) {
        return customers.get(id);
    }
}
