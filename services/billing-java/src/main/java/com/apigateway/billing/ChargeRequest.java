package com.apigateway.billing;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.math.BigDecimal;
import java.math.RoundingMode;

/** Strict camelCase input. Money is never rounded or converted through double. */
public record ChargeRequest(long userId, BigDecimal amountInr) {
    public static final BigDecimal MAX_AMOUNT = new BigDecimal("999999999999.99");

    public ChargeRequest {
        if (userId <= 0) throw new IllegalArgumentException("userId must be a positive integer");
        if (amountInr == null || amountInr.signum() <= 0 || amountInr.compareTo(MAX_AMOUNT) > 0) {
            throw new IllegalArgumentException("amountInr must be between 0.01 and 999999999999.99");
        }
        try {
            amountInr = amountInr.setScale(2, RoundingMode.UNNECESSARY);
        } catch (ArithmeticException e) {
            throw new IllegalArgumentException("amountInr must have at most two decimal places");
        }
    }

    public static ChargeRequest parse(byte[] body) {
        final JsonNode node;
        try {
            node = Json.MAPPER.readTree(body);
        } catch (IOException e) {
            throw new IllegalArgumentException("Request body must be a single valid JSON object");
        }
        if (node == null || !node.isObject() || node.size() != 2 || !node.has("userId") || !node.has("amountInr")) {
            throw new IllegalArgumentException("Expected exactly userId and amountInr");
        }
        JsonNode user = node.get("userId");
        JsonNode amount = node.get("amountInr");
        if (!user.isIntegralNumber() || !user.canConvertToLong()) {
            throw new IllegalArgumentException("userId must be a positive integer");
        }
        if (!amount.isNumber()) throw new IllegalArgumentException("amountInr must be a JSON number");
        return new ChargeRequest(user.longValue(), amount.decimalValue());
    }
}
