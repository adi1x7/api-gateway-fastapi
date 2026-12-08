package com.apigateway.billing;

import java.math.BigDecimal;
import java.util.UUID;

/** createdAt is an ISO-8601 UTC timestamp. Record component names define JSON. */
public record Invoice(UUID transactionId, long userId, BigDecimal amountInr, String createdAt) {}
