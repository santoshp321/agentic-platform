package com.agentplatform.customersupport.domain;

public final class Statuses {
    private Statuses() {}
    public enum ProductType { ELECTRONICS, PERSONAL_CARE, APPAREL }
    public enum OrderStatus { ORDERED, IN_PROGRESS, SHIPPED, DELIVERED, CANCELLED }
    public enum ShipmentStatus { IN_PROGRESS, SHIPPED, DELIVERED }
    public enum ReturnReason { DAMAGED, DEFECTIVE, WRONG_ITEM, CHANGED_MIND, OTHER }
    public enum ReturnStatus { REQUESTED, APPROVED, REJECTED }
    public enum RefundStatus { REFUND_INITIATED, REFUND_SUCCESS, REFUND_FAILED }
}
