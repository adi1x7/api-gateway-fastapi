package com.apigateway.billing;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

/** JRE-only container probe; the service's /health also checks PostgreSQL. */
public final class HealthCheck {
    private HealthCheck() {}

    public static void main(String[] args) {
        try {
            int port = Integer.parseInt(System.getenv().getOrDefault("BILLING_PORT", "8080"));
            var timeout = Duration.ofSeconds(2);
            var client = HttpClient.newBuilder().connectTimeout(timeout).build();
            var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/health"))
                    .timeout(timeout).GET().build();
            var response = client.send(request, HttpResponse.BodyHandlers.discarding());
            if (response.statusCode() != 200) System.exit(1);
        } catch (Exception e) {
            System.err.println("Billing readiness check failed");
            System.exit(1);
        }
    }
}
