package com.apigateway.billing;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import javax.sql.DataSource;

/** All SQL parameters are bound. Each operation borrows its own pooled connection. */
public final class BillingLedger implements LedgerStore {
    private final DataSource dataSource;

    public BillingLedger(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    public void initialize() throws SQLException, IOException {
        final String schema;
        try (var stream = BillingLedger.class.getResourceAsStream("/schema.sql")) {
            if (stream == null) throw new IOException("Missing billing schema resource");
            schema = new String(stream.readAllBytes(), StandardCharsets.UTF_8);
        }
        try (var connection = dataSource.getConnection()) {
            connection.setAutoCommit(false);
            try (var statement = connection.createStatement()) {
                statement.setQueryTimeout(5);
                // Serialize first startup across service replicas.
                statement.execute("SELECT pg_advisory_xact_lock(71842002)");
                for (String sql : schema.split(";")) {
                    if (!sql.isBlank()) statement.execute(sql);
                }
                connection.commit();
            } catch (SQLException | RuntimeException e) {
                rollback(connection, e);
                throw e;
            }
        }
    }

    @Override
    public Invoice charge(ChargeRequest request) throws SQLException {
        try (var connection = dataSource.getConnection()) {
            connection.setAutoCommit(false);
            try {
                Invoice invoice;
                try (var statement = connection.prepareStatement("""
                        INSERT INTO billing_ledger (transaction_id, user_id, amount_inr)
                        VALUES (?, ?, ?) RETURNING transaction_id, user_id, amount_inr, created_at
                        """)) {
                    statement.setQueryTimeout(5);
                    statement.setObject(1, UUID.randomUUID());
                    statement.setLong(2, request.userId());
                    statement.setBigDecimal(3, request.amountInr());
                    try (var result = statement.executeQuery()) {
                        if (!result.next()) throw new SQLException("Ledger insert returned no row");
                        invoice = readInvoice(result);
                    }
                }
                // Deferred constraints can still fail at commit; only return a committed invoice.
                connection.commit();
                return invoice;
            } catch (SQLException | RuntimeException e) {
                rollback(connection, e);
                throw e;
            }
        }
    }

    @Override
    public List<Invoice> invoices(long userId, int limit, int offset) throws SQLException {
        if (userId <= 0 || limit < 1 || limit > 1000 || offset < 0) {
            throw new IllegalArgumentException("Invalid invoice query");
        }
        try (var connection = dataSource.getConnection(); var statement = connection.prepareStatement("""
                SELECT transaction_id, user_id, amount_inr, created_at FROM billing_ledger
                WHERE user_id = ? ORDER BY created_at, transaction_id LIMIT ? OFFSET ?
                """)) {
            statement.setQueryTimeout(5);
            statement.setLong(1, userId);
            statement.setInt(2, limit);
            statement.setInt(3, offset);
            try (var result = statement.executeQuery()) {
                var invoices = new ArrayList<Invoice>();
                while (result.next()) invoices.add(readInvoice(result));
                return invoices;
            }
        }
    }

    @Override
    public boolean healthy() throws SQLException {
        try (var connection = dataSource.getConnection()) {
            return connection.isValid(2);
        }
    }

    private static Invoice readInvoice(ResultSet row) throws SQLException {
        return new Invoice(row.getObject("transaction_id", UUID.class), row.getLong("user_id"),
                row.getBigDecimal("amount_inr"), row.getObject("created_at", OffsetDateTime.class).toInstant().toString());
    }

    private static void rollback(Connection connection, Exception original) {
        try {
            connection.rollback();
        } catch (SQLException rollbackError) {
            original.addSuppressed(rollbackError);
        }
    }
}
