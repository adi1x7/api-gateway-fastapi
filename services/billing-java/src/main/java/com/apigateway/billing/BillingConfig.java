package com.apigateway.billing;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import java.util.Map;

public record BillingConfig(String host, int port, String databaseUrl, String databaseUser, String databasePassword) {
    public static BillingConfig fromEnvironment(Map<String, String> environment) {
        String host = environment.getOrDefault("BILLING_HOST", "127.0.0.1");
        int port;
        try {
            port = Integer.parseInt(environment.getOrDefault("BILLING_PORT", "8080"));
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException("BILLING_PORT must be an integer");
        }
        if (host.isBlank() || port < 1 || port > 65535) {
            throw new IllegalArgumentException("BILLING_HOST and BILLING_PORT are invalid");
        }
        String url = environment.getOrDefault("BILLING_DB_URL", "jdbc:postgresql://127.0.0.1:5432/gateway");
        if (!url.startsWith("jdbc:postgresql://")) {
            throw new IllegalArgumentException("BILLING_DB_URL must start with jdbc:postgresql://");
        }
        return new BillingConfig(host, port, url, environment.getOrDefault("BILLING_DB_USER", "gateway"),
                environment.getOrDefault("BILLING_DB_PASSWORD", "gateway"));
    }

    public HikariDataSource createDataSource() {
        var config = new HikariConfig();
        config.setJdbcUrl(databaseUrl);
        config.setUsername(databaseUser);
        config.setPassword(databasePassword);
        config.setMaximumPoolSize(8);
        config.setMinimumIdle(1);
        config.setConnectionTimeout(5000);
        config.setValidationTimeout(2000);
        config.setInitializationFailTimeout(5000);
        config.addDataSourceProperty("connectTimeout", "5");
        config.addDataSourceProperty("socketTimeout", "10");
        config.setPoolName("billing-ledger");
        return new HikariDataSource(config);
    }

    @Override
    public String toString() {
        return "BillingConfig[host=" + host + ", port=" + port + ", database=<redacted>]";
    }
}
