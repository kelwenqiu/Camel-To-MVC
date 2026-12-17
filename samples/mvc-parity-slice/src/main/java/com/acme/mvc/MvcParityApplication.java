package com.acme.mvc;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * MVC counterpart slice of RestOrderRoute.
 *
 * <p>Does one thing only: rewrite the 5 endpoints of Camel rest("/orders") with @RestController
 * while keeping external behavior (status codes, error bodies, fields) identical to the baseline. Demonstrates the
 * camel_parity.py "record → replay → diff" loop; it is not a complete migration output.
 */
@SpringBootApplication
public class MvcParityApplication {

    public static void main(String[] args) {
        SpringApplication.run(MvcParityApplication.class, args);
    }
}
