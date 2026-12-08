package com.apigateway.billing;

import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class BillingServerTest {
    private BillingServer server;
    private FakeLedger ledger;
    private final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

    @BeforeEach
    void start() throws Exception {
        ledger = new FakeLedger();
        server = new BillingServer(new InetSocketAddress("127.0.0.1", 0), ledger);
        server.start();
    }

    @AfterEach
    void stop() { if (server != null) server.close(); }

    private HttpResponse<String> request(String method, String path, String body, String contentType) throws Exception {
        var builder = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + server.port() + path)).timeout(Duration.ofSeconds(5));
        if (contentType != null) builder.header("Content-Type", contentType);
        return client.send(builder.method(method, HttpRequest.BodyPublishers.ofString(body)).build(), HttpResponse.BodyHandlers.ofString());
    }

    @Test
    void healthChecksLedgerAvailability() throws Exception {
        assertEquals(200, request("GET", "/health", "", null).statusCode());
        ledger.available = false;
        assertEquals(503, request("GET", "/health", "", null).statusCode());
    }

    @Test
    void chargeAndInvoicesUseCamelCaseContract() throws Exception {
        var response = request("POST", "/charge", "{\"userId\":7,\"amountInr\":500.25}", "application/json; charset=utf-8");
        assertEquals(201, response.statusCode());
        assertEquals("no-store", response.headers().firstValue("Cache-Control").orElseThrow());
        var invoice = Json.MAPPER.readTree(response.body());
        assertNotNull(UUID.fromString(invoice.get("transactionId").asText()));
        assertEquals(7L, invoice.get("userId").asLong());
        var history = request("GET", "/invoices/7", "", null);
        assertEquals(200, history.statusCode());
        assertEquals(invoice, Json.MAPPER.readTree(history.body()).get(0));
        assertEquals("[]", request("GET", "/invoices/8", "", null).body());
    }

    @Test
    void badJsonOrSnakeCaseNeverReachesLedger() throws Exception {
        for (String body : List.of("{", "{\"user_id\":7,\"amount_inr\":500}", "{\"userId\":7,\"amountInr\":1.001}")) {
            assertEquals(400, request("POST", "/charge", body, "application/json").statusCode());
        }
        assertTrue(ledger.rows.isEmpty());
    }

    @Test
    void rejectsWrongMethodsContentTypesAndOversizedBodies() throws Exception {
        var wrongMethod = request("GET", "/charge", "", null);
        assertEquals(405, wrongMethod.statusCode());
        assertEquals("POST", wrongMethod.headers().firstValue("Allow").orElseThrow());
        assertEquals(415, request("POST", "/charge", "{}", "text/plain").statusCode());
        assertEquals(413, request("POST", "/charge", "x".repeat(BillingServer.MAX_BODY_BYTES + 1), "application/json").statusCode());
        assertEquals(404, request("POST", "/charge-extra", "{}", "application/json").statusCode());
        assertEquals(404, request("GET", "/health-extra", "", null).statusCode());
        assertTrue(ledger.rows.isEmpty());
    }

    @Test
    void validatesInvoicePathsAndPagination() throws Exception {
        for (String path : List.of("/invoices/0", "/invoices/abc", "/invoices/9223372036854775808",
                "/invoices/1?limit=0", "/invoices/1?limit=1001", "/invoices/1?offset=-1",
                "/invoices/1?limit=1&limit=2", "/invoices/1?unknown=1")) {
            assertEquals(400, request("GET", path, "", null).statusCode(), path);
        }
        for (int i = 0; i < 3; i++) request("POST", "/charge", "{\"userId\":7,\"amountInr\":5}", "application/json");
        var page = Json.MAPPER.readTree(request("GET", "/invoices/7?limit=1&offset=1", "", null).body());
        assertEquals(1, page.size());
        assertEquals(ledger.rows.get(1).transactionId().toString(), page.get(0).get("transactionId").asText());
    }

    @Test
    void databaseErrorsReturn503WithoutLeakingDetails() throws Exception {
        ledger.fail = true;
        var response = request("POST", "/charge", "{\"userId\":7,\"amountInr\":500}", "application/json");
        assertEquals(503, response.statusCode());
        assertEquals("1", response.headers().firstValue("Retry-After").orElseThrow());
        assertFalse(response.body().contains("private-db-detail"));
        assertTrue(ledger.rows.isEmpty());
    }

    private static final class FakeLedger implements LedgerStore {
        final List<Invoice> rows = new CopyOnWriteArrayList<>();
        volatile boolean available = true;
        volatile boolean fail;

        public Invoice charge(ChargeRequest request) throws SQLException {
            if (fail) throw new SQLException("private-db-detail", "08006");
            var row = new Invoice(UUID.randomUUID(), request.userId(), request.amountInr(), Instant.now().toString());
            rows.add(row);
            return row;
        }

        public List<Invoice> invoices(long userId, int limit, int offset) {
            return rows.stream().filter(row -> row.userId() == userId).skip(offset).limit(limit).toList();
        }

        public boolean healthy() { return available; }
    }
}
