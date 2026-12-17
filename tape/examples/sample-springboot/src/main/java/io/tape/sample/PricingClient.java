package io.tape.sample;

import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestTemplate;

import java.util.Map;

/** Calls the separate "third-party" pricing service over HTTP; the agent records these as http-client calls. */
@Component
public class PricingClient {

    private final RestTemplate restTemplate;
    private final ExternalPricingServer pricingServer;

    public PricingClient(RestTemplate restTemplate, ExternalPricingServer pricingServer) {
        this.restTemplate = restTemplate;
        this.pricingServer = pricingServer;
    }

    public Dtos.PricingQuote quote(String sku, int qty) {
        String url = pricingServer.baseUrl() + "/quote?sku={sku}&qty={qty}";
        return restTemplate.getForObject(url, Dtos.PricingQuote.class, sku, qty);
    }

    /** Same third-party service, called through Spring 6 RestClient (covered by the generic client-http hook). */
    public String echo(String message) {
        RestClient client = RestClient.create();
        return client.post()
                .uri(pricingServer.baseUrl() + "/echo")
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("message", message))
                .retrieve()
                .body(String.class);
    }
}
