package com.apigateway.billing;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.logging.Logger;

/** Matches routes explicitly because HttpServer contexts match prefixes, not complete paths. */
public final class BillingServer implements AutoCloseable {
    public static final int MAX_BODY_BYTES = 16 * 1024;
    private static final Logger LOG = Logger.getLogger(BillingServer.class.getName());
    private final HttpServer server;
    private final ThreadPoolExecutor executor;
    private final LedgerStore ledger;

    public BillingServer(InetSocketAddress address, LedgerStore ledger) throws IOException {
        this.ledger = ledger;
        server = HttpServer.create(address, 128);
        executor = new ThreadPoolExecutor(8, 8, 0, TimeUnit.SECONDS,
                new ArrayBlockingQueue<>(128), new ThreadPoolExecutor.CallerRunsPolicy());
        server.setExecutor(executor);
        server.createContext("/", this::handle);
    }

    public void start() { server.start(); }
    public int port() { return server.getAddress().getPort(); }

    private void handle(HttpExchange exchange) throws IOException {
        try {
            dispatch(exchange);
        } catch (IllegalArgumentException e) {
            error(exchange, 400, "invalid_request", e.getMessage());
        } catch (SQLException e) {
            LOG.warning("Billing database operation failed; SQLState=" + e.getSQLState());
            exchange.getResponseHeaders().set("Retry-After", "1");
            error(exchange, 503, "database_unavailable", "Billing database unavailable");
        } catch (RuntimeException e) {
            LOG.warning("Unexpected billing request failure: " + e.getClass().getSimpleName());
            error(exchange, 500, "internal_error", "An unexpected error occurred");
        } finally {
            exchange.close();
        }
    }

    private void dispatch(HttpExchange exchange) throws IOException, SQLException {
        String path = exchange.getRequestURI().getRawPath();
        if (path.equals("/health")) {
            if (!method(exchange, "GET")) return;
            if (ledger.healthy()) {
                send(exchange, 200, Map.of("status", "ok", "service", "billing-java"));
            } else {
                error(exchange, 503, "database_unavailable", "Billing database unavailable");
            }
        } else if (path.equals("/charge")) {
            if (!method(exchange, "POST")) return;
            String contentType = exchange.getRequestHeaders().getFirst("Content-Type");
            if (contentType == null || !contentType.split(";", 2)[0].trim().toLowerCase(Locale.ROOT).equals("application/json")) {
                error(exchange, 415, "unsupported_media_type", "Use Content-Type: application/json");
                return;
            }
            byte[] body = exchange.getRequestBody().readNBytes(MAX_BODY_BYTES + 1);
            if (body.length > MAX_BODY_BYTES) {
                error(exchange, 413, "payload_too_large", "Request body exceeds 16 KiB");
                return;
            }
            send(exchange, 201, ledger.charge(ChargeRequest.parse(body)));
        } else if (path.startsWith("/invoices/")) {
            if (!method(exchange, "GET")) return;
            String user = path.substring("/invoices/".length());
            if (!user.matches("[1-9][0-9]{0,18}")) throw new IllegalArgumentException("userId must be a positive integer");
            long userId;
            try {
                userId = Long.parseLong(user);
            } catch (NumberFormatException e) {
                throw new IllegalArgumentException("userId is out of range");
            }
            Map<String, String> query = queryParameters(exchange.getRequestURI().getRawQuery());
            int limit = integerParameter(query, "limit", 100, 1, 1000);
            int offset = integerParameter(query, "offset", 0, 0, Integer.MAX_VALUE);
            send(exchange, 200, ledger.invoices(userId, limit, offset));
        } else {
            error(exchange, 404, "not_found", "Endpoint not found");
        }
    }

    private static boolean method(HttpExchange exchange, String allowed) throws IOException {
        if (exchange.getRequestMethod().equals(allowed)) return true;
        exchange.getResponseHeaders().set("Allow", allowed);
        error(exchange, 405, "method_not_allowed", "Method not allowed");
        return false;
    }

    private static Map<String, String> queryParameters(String raw) {
        var result = new HashMap<String, String>();
        if (raw == null || raw.isEmpty()) return result;
        for (String pair : raw.split("&")) {
            String[] fields = pair.split("=", 2);
            String name = URLDecoder.decode(fields[0], StandardCharsets.UTF_8);
            String value = fields.length == 2 ? URLDecoder.decode(fields[1], StandardCharsets.UTF_8) : "";
            if ((!name.equals("limit") && !name.equals("offset")) || result.putIfAbsent(name, value) != null) {
                throw new IllegalArgumentException("Only one limit and one offset parameter are supported");
            }
        }
        return result;
    }

    private static int integerParameter(Map<String, String> query, String name, int fallback, int minimum, int maximum) {
        try {
            int value = query.containsKey(name) ? Integer.parseInt(query.get(name)) : fallback;
            if (value < minimum || value > maximum) throw new NumberFormatException();
            return value;
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException("Invalid " + name + " parameter");
        }
    }

    private static void error(HttpExchange exchange, int status, String code, String message) throws IOException {
        send(exchange, status, Map.of("error", Map.of("code", code, "message", message)));
    }

    private static void send(HttpExchange exchange, int status, Object body) throws IOException {
        byte[] bytes = Json.MAPPER.writeValueAsBytes(body);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.getResponseHeaders().set("Cache-Control", "no-store");
        if (exchange.getRequestMethod().equals("HEAD")) {
            exchange.sendResponseHeaders(status, -1);
        } else {
            exchange.sendResponseHeaders(status, bytes.length);
            exchange.getResponseBody().write(bytes);
        }
    }

    @Override
    public void close() {
        server.stop(1);
        executor.shutdown();
        try {
            if (!executor.awaitTermination(5, TimeUnit.SECONDS)) executor.shutdownNow();
        } catch (InterruptedException e) {
            executor.shutdownNow();
            Thread.currentThread().interrupt();
        }
    }
}
