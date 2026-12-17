package com.acme.omnibus;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * Full-feature Camel sample project.
 *
 * <p>This project exists not as a business system but to spread Camel's entrypoints, EIPs, data formats,
 * expressions, and configuration across compilable, testable code as an input sample for Camel → Spring Boot MVC conversion.
 * Every route has a stable routeId so it can be matched one-to-one after conversion.
 */
@SpringBootApplication
@EnableScheduling
public class OmnibusApplication {

    public static void main(String[] args) {
        SpringApplication.run(OmnibusApplication.class, args);
    }
}
