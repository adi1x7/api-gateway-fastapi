package com.apigateway.billing;

import java.net.InetSocketAddress;
import java.util.concurrent.CountDownLatch;
import java.util.logging.Logger;

public final class BillingApplication {
    private BillingApplication() {}

    public static void main(String[] args) throws Exception {
        BillingConfig config = BillingConfig.fromEnvironment(System.getenv());
        var stopped = new CountDownLatch(1);
        var closed = new CountDownLatch(1);
        // Keep the shutdown hook alive until try-with-resources has closed both resources.
        var shutdownHook = new Thread(() -> {
            stopped.countDown();
            try { closed.await(); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        }, "billing-shutdown");
        try {
            try (var dataSource = config.createDataSource()) {
                var ledger = new BillingLedger(dataSource);
                ledger.initialize();
                try (var server = new BillingServer(new InetSocketAddress(config.host(), config.port()), ledger)) {
                    Runtime.getRuntime().addShutdownHook(shutdownHook);
                    server.start();
                    Logger.getLogger(BillingApplication.class.getName()).info("Billing listening on " + config.host() + ":" + server.port());
                    stopped.await();
                }
            }
        } finally {
            closed.countDown();
            try { Runtime.getRuntime().removeShutdownHook(shutdownHook); } catch (IllegalStateException ignored) { }
        }
    }
}
