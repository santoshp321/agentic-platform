package com.agentplatform.customersupport.api;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;

public final class ApiModels {
    private ApiModels() {}
    public record StatusChange(String status) {}
    public record CreateOrderBody(String productSku) {}
    public record ReturnRequestBody(String reason, String description) {}
    public record EligibilityView(boolean eligible, LocalDate deadline, String reasonCode, String message) {}
    public record HistoryView(String previousStatus, String newStatus, Instant changedAt) {}
    public record ProductView(String sku, String name, String type, boolean finalSale) {}
    public record ShipmentView(Long id, String status, Instant deliveredAt, List<HistoryView> history) {}
    public record ReturnView(Long id, String reason, String description, String status, Instant requestedAt,
                             List<HistoryView> history, RefundView refund) {}
    public record RefundView(Long id, String status, Instant initiatedAt, Instant processedAt, List<HistoryView> history) {}
    public record OrderView(String orderNumber, String status, int quantity, Instant createdAt, ProductView product,
                            ShipmentView shipment, ReturnView returnRequest, List<HistoryView> history) {}
    public record RecentOrderView(String orderNumber, Instant createdAt, String status, ProductView product,
                                  RecentShipmentView shipment, String returnStatus, String refundStatus) {}
    public record RecentShipmentView(String status, Instant deliveredAt) {}
    public record ErrorView(String code, String message) {}
}
