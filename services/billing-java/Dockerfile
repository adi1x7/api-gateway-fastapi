# syntax=docker/dockerfile:1
FROM maven:3.9-eclipse-temurin-17 AS builder
ENV MAVEN_OPTS="-Xmx512m"
WORKDIR /build
COPY services/billing-java/pom.xml ./pom.xml
COPY services/billing-java/src ./src
# Unit/HTTP tests run during build; PostgreSQL tests remain opt-in.
RUN mvn -B -ntp package dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory=target/dependency

FROM eclipse-temurin:17-jre-jammy AS runtime
WORKDIR /app
RUN groupadd --gid 10001 appuser && useradd --uid 10001 --gid 10001 --create-home appuser
COPY --from=builder /build/target/billing-java-1.0.0.jar ./billing.jar
COPY --from=builder /build/target/dependency ./lib
ENV BILLING_HOST=0.0.0.0 BILLING_PORT=8080
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD ["java", "-cp", "/app/billing.jar:/app/lib/*", "com.apigateway.billing.HealthCheck"]
CMD ["java", "-Xms32m", "-Xmx256m", "-cp", "/app/billing.jar:/app/lib/*", "com.apigateway.billing.BillingApplication"]
