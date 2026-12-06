package com.acme.omnibus.model;

public class Customer {

    private String id;
    private String name;
    private String tier;
    private String email;

    public Customer() {
    }

    public Customer(String id, String name, String tier, String email) {
        this.id = id;
        this.name = name;
        this.tier = tier;
        this.email = email;
    }

    public String getId() {
        return id;
    }

    public void setId(String id) {
        this.id = id;
    }

    public String getName() {
        return name;
    }

    public void setName(String name) {
        this.name = name;
    }

    public String getTier() {
        return tier;
    }

    public void setTier(String tier) {
        this.tier = tier;
    }

    public String getEmail() {
        return email;
    }

    public void setEmail(String email) {
        this.email = email;
    }
}
