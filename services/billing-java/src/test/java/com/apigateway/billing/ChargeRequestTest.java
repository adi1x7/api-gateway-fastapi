package com.apigateway.billing;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.*;

class ChargeRequestTest {
    private ChargeRequest parse(String json) {
        return ChargeRequest.parse(json.getBytes(StandardCharsets.UTF_8));
    }

    @Test
    void acceptsCamelCaseAndPreservesPaiseExactly() {
        var request = parse("{\"userId\":1,\"amountInr\":500.25}");
        assertEquals(1L, request.userId());
        assertEquals(new BigDecimal("500.25"), request.amountInr());
        assertEquals(new BigDecimal("500.00"), parse("{\"userId\":1,\"amountInr\":500}").amountInr());
        assertEquals(new BigDecimal("0.01"), parse("{\"userId\":1,\"amountInr\":0.01}").amountInr());
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "", "null", "[]", "{}", "{", "{\"user_id\":1,\"amount_inr\":500}",
        "{\"userId\":1}", "{\"userId\":1,\"amountInr\":null}",
        "{\"userId\":\"1\",\"amountInr\":500}", "{\"userId\":true,\"amountInr\":500}",
        "{\"userId\":1.1,\"amountInr\":500}", "{\"userId\":-1,\"amountInr\":500}",
        "{\"userId\":0,\"amountInr\":500}", "{\"userId\":9223372036854775808,\"amountInr\":500}",
        "{\"userId\":1,\"amountInr\":\"500\"}", "{\"userId\":1,\"amountInr\":0}",
        "{\"userId\":1,\"amountInr\":-5}", "{\"userId\":1,\"amountInr\":1.001}",
        "{\"userId\":1,\"amountInr\":1000000000000}",
        "{\"userId\":1,\"amountInr\":500,\"admin\":true}",
        "{\"userId\":1,\"userId\":2,\"amountInr\":500}",
        "{\"userId\":1,\"amountInr\":500} {}"
    })
    void rejectsInvalidOrAmbiguousJson(String json) {
        assertThrows(IllegalArgumentException.class, () -> parse(json));
    }

    @Test
    void serializesInvoiceWithCamelCaseNumericAmountAndTransactionId() throws Exception {
        var id = UUID.randomUUID();
        var invoice = new Invoice(id, 3, new BigDecimal("500.25"), "2026-01-01T00:00:00Z");
        var json = Json.MAPPER.readTree(Json.MAPPER.writeValueAsBytes(invoice));
        assertEquals(id.toString(), json.get("transactionId").asText());
        assertEquals(3, json.get("userId").asLong());
        assertTrue(json.get("amountInr").isNumber());
        assertEquals(new BigDecimal("500.25"), json.get("amountInr").decimalValue());
        assertFalse(json.has("user_id"));
    }

    @Test
    void configUsesIpv4AndRedactsDatabaseCredentials() {
        var config = BillingConfig.fromEnvironment(Map.of("BILLING_DB_PASSWORD", "secret-value"));
        assertEquals("127.0.0.1", config.host());
        assertEquals(8080, config.port());
        assertTrue(config.databaseUrl().contains("127.0.0.1"));
        assertFalse(config.toString().contains("secret-value"));
        assertThrows(IllegalArgumentException.class, () -> BillingConfig.fromEnvironment(Map.of("BILLING_PORT", "0")));
        assertThrows(IllegalArgumentException.class, () -> BillingConfig.fromEnvironment(Map.of("BILLING_DB_URL", "sqlite://")));
    }
}
