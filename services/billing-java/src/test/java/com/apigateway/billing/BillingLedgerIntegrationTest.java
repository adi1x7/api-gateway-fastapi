package com.apigateway.billing;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import java.math.BigDecimal;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Properties;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import static org.junit.jupiter.api.Assertions.*;

/** Opt-in real PostgreSQL tests. No database drops, shared-table truncation or H2 substitution. */
@EnabledIfSystemProperty(named = "billing.integration", matches = "true")
class BillingLedgerIntegrationTest {
    private String schema;
    private String url;
    private Properties credentials;
    private HikariDataSource pool;
    private BillingLedger ledger;

    @BeforeEach
    void setup() throws Exception {
        url = System.getenv("TEST_BILLING_DB_URL");
        assertNotNull(url, "Set TEST_BILLING_DB_URL=jdbc:postgresql://127.0.0.1:5432/gateway before using -Pintegration");
        assertTrue(url.startsWith("jdbc:postgresql://"), "Use a PostgreSQL JDBC URL");
        credentials = new Properties();
        credentials.setProperty("user", System.getenv().getOrDefault("TEST_BILLING_DB_USER", "gateway"));
        credentials.setProperty("password", System.getenv().getOrDefault("TEST_BILLING_DB_PASSWORD", "gateway"));
        credentials.setProperty("connectTimeout", "5");
        credentials.setProperty("socketTimeout", "10");
        schema = "billing_test_" + UUID.randomUUID().toString().replace("-", "");
        try (Connection connection = DriverManager.getConnection(url, credentials); var statement = connection.createStatement()) {
            statement.execute("CREATE SCHEMA " + schema);
        }
        var config = new HikariConfig();
        config.setJdbcUrl(url);
        config.setDataSourceProperties(credentials);
        config.setSchema(schema);
        config.setMaximumPoolSize(4);
        config.setMinimumIdle(1);
        config.setConnectionTimeout(5000);
        config.setValidationTimeout(2000);
        pool = new HikariDataSource(config);
        ledger = new BillingLedger(pool);
        ledger.initialize();
    }

    @AfterEach
    void cleanup() throws Exception {
        if (pool != null) pool.close();
        if (schema != null) {
            // schema is a locally generated identifier, not user-controlled SQL.
            try (Connection connection = DriverManager.getConnection(url, credentials); var statement = connection.createStatement()) {
                statement.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE");
            }
        }
    }

    @Test
    void committedLedgerSurvivesRepositoryRecreationAndRepeatedInitialization() throws Exception {
        var invoice = ledger.charge(new ChargeRequest(7, new BigDecimal("500.25")));
        ledger.charge(new ChargeRequest(8, new BigDecimal("30.00")));
        var reopened = new BillingLedger(pool);
        reopened.initialize();
        assertEquals(1, reopened.invoices(7, 100, 0).size());
        assertEquals(invoice, reopened.invoices(7, 100, 0).get(0));
        assertEquals(new BigDecimal("500.25"), reopened.invoices(7, 100, 0).get(0).amountInr());
        assertTrue(reopened.invoices(9999, 100, 0).isEmpty());
        assertTrue(reopened.healthy());
    }

    @Test
    void failedTransactionLeavesNoLedgerRowAndConnectionRemainsUsable() throws Exception {
        try (var connection = pool.getConnection(); var statement = connection.createStatement()) {
            statement.execute("""
                CREATE FUNCTION reject_charge() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'forced test failure'; END $$
                """);
            // Deferred until COMMIT: the INSERT and RETURNING succeed before this error.
            statement.execute("""
                CREATE CONSTRAINT TRIGGER reject_charge_trigger AFTER INSERT ON billing_ledger
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reject_charge()
                """);
        }
        assertThrows(SQLException.class, () -> ledger.charge(new ChargeRequest(7, new BigDecimal("500.00"))));
        assertTrue(ledger.invoices(7, 100, 0).isEmpty());
        try (var connection = pool.getConnection(); var statement = connection.createStatement()) {
            statement.execute("DROP TRIGGER reject_charge_trigger ON billing_ledger");
        }
        ledger.charge(new ChargeRequest(7, new BigDecimal("25.00")));
        assertEquals(1, ledger.invoices(7, 100, 0).size());
    }

    @Test
    void concurrentChargesAreIndividuallyCommittedWithUniqueIds() throws Exception {
        var executor = Executors.newFixedThreadPool(4);
        try {
            var results = new ArrayList<Future<Invoice>>();
            for (int i = 0; i < 12; i++) {
                results.add(executor.submit(() -> ledger.charge(new ChargeRequest(7, new BigDecimal("0.10")))));
            }
            var ids = new java.util.HashSet<UUID>();
            for (var result : results) ids.add(result.get(10, TimeUnit.SECONDS).transactionId());
            assertEquals(12, ids.size());
            var invoices = ledger.invoices(7, 100, 0);
            assertEquals(12, invoices.size());
            assertEquals(new BigDecimal("1.20"), invoices.stream().map(Invoice::amountInr).reduce(BigDecimal.ZERO, BigDecimal::add));
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void httpChargePersistsToRealPostgresAndCanBeReadAsInvoice() throws Exception {
        try (var server = new BillingServer(new InetSocketAddress("127.0.0.1", 0), ledger)) {
            server.start();
            var client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
            String base = "http://127.0.0.1:" + server.port();
            var request = HttpRequest.newBuilder(URI.create(base + "/charge")).timeout(Duration.ofSeconds(10))
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"userId\":7,\"amountInr\":500.25}")).build();
            var response = client.send(request, HttpResponse.BodyHandlers.ofString());
            assertEquals(201, response.statusCode());
            var invoice = Json.MAPPER.readTree(response.body());
            assertEquals(invoice.get("transactionId").asText(), ledger.invoices(7, 100, 0).get(0).transactionId().toString());
            var history = client.send(HttpRequest.newBuilder(URI.create(base + "/invoices/7"))
                    .timeout(Duration.ofSeconds(10)).GET().build(), HttpResponse.BodyHandlers.ofString());
            assertEquals(200, history.statusCode());
            assertEquals(invoice, Json.MAPPER.readTree(history.body()).get(0));
        }
    }
}
