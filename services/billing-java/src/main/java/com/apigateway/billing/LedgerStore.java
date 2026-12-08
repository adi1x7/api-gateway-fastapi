package com.apigateway.billing;

import java.sql.SQLException;
import java.util.List;

public interface LedgerStore {
    Invoice charge(ChargeRequest request) throws SQLException;
    List<Invoice> invoices(long userId, int limit, int offset) throws SQLException;
    boolean healthy() throws SQLException;
}
