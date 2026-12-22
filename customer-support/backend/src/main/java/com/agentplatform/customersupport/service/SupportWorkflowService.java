package com.agentplatform.customersupport.service;

import com.agentplatform.customersupport.domain.*;
import com.agentplatform.customersupport.repository.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.UUID;
import static com.agentplatform.customersupport.domain.Statuses.*;

@Service
public class SupportWorkflowService {
    private final ProductRepository products;
    private final OrderRepository orders;
    private final ShipmentRepository shipments;
    private final ReturnRequestRepository returns;
    private final RefundRepository refunds;
    private final StatusHistoryRepository histories;
    private final Clock clock;

    @Autowired
    public SupportWorkflowService(ProductRepository products, OrderRepository orders, ShipmentRepository shipments,
                                  ReturnRequestRepository returns, RefundRepository refunds,
                                  StatusHistoryRepository histories) {
        this(products, orders, shipments, returns, refunds, histories, Clock.systemUTC());
    }
    SupportWorkflowService(ProductRepository products, OrderRepository orders, ShipmentRepository shipments,
                           ReturnRequestRepository returns, RefundRepository refunds,
                           StatusHistoryRepository histories, Clock clock) {
        this.products=products; this.orders=orders; this.shipments=shipments; this.returns=returns;
        this.refunds=refunds; this.histories=histories; this.clock=clock;
    }

    @Transactional
    public Order createOrder(Long productId) {
        Product product=products.findById(productId).orElseThrow(()->new IllegalArgumentException("Product not found: "+productId));
        Order order=orders.save(new Order("ORD-"+UUID.randomUUID().toString().substring(0,8).toUpperCase(), product, now()));
        history("ORDER", order.getId(), null, order.getStatus().name());
        return order;
    }

    @Transactional
    public Order transitionOrder(Long id, OrderStatus next) {
        Order order=requireOrder(id); OrderStatus prev=order.getStatus();
        boolean valid=(prev==OrderStatus.ORDERED && (next==OrderStatus.IN_PROGRESS || next==OrderStatus.CANCELLED))
                || (prev==OrderStatus.IN_PROGRESS && (next==OrderStatus.SHIPPED || next==OrderStatus.CANCELLED))
                || (prev==OrderStatus.SHIPPED && next==OrderStatus.DELIVERED);
        if(!valid) throw new IllegalStateException("Invalid order transition: "+prev+" -> "+next);
        if(next==OrderStatus.SHIPPED) {
            Shipment shipment=shipments.findByOrderId(id).orElseThrow(()->new IllegalStateException("Shipment not found"));
            transitionShipmentEntity(shipment, ShipmentStatus.SHIPPED, now());
        }
        if(next==OrderStatus.DELIVERED) throw new IllegalStateException("Use deliverShipment so order and shipment update atomically");
        order.setStatus(next); history("ORDER", id, prev.name(), next.name()); return order;
    }

    @Transactional
    public Shipment startProcessing(Long orderId) {
        Order order=requireOrder(orderId);
        if(order.getStatus()!=OrderStatus.ORDERED) throw new IllegalStateException("Order must be ORDERED");
        OrderStatus prev=order.getStatus(); order.setStatus(OrderStatus.IN_PROGRESS);
        history("ORDER",orderId,prev.name(),OrderStatus.IN_PROGRESS.name());
        Shipment shipment=shipments.save(new Shipment(order)); history("SHIPMENT",shipment.getId(),null,shipment.getStatus().name());
        return shipment;
    }

    @Transactional
    public void deliverShipment(Long orderId) {
        Shipment shipment=shipments.findByOrderId(orderId).orElseThrow(()->new IllegalArgumentException("Shipment not found"));
        Order order=shipment.getOrder();
        if(shipment.getStatus()!=ShipmentStatus.SHIPPED || order.getStatus()!=OrderStatus.SHIPPED)
            throw new IllegalStateException("Shipment and order must be SHIPPED before delivery");
        Instant at=now(); transitionShipmentEntity(shipment,ShipmentStatus.DELIVERED,at);
        OrderStatus previous=order.getStatus(); order.setStatus(OrderStatus.DELIVERED);
        history("ORDER",orderId,previous.name(),OrderStatus.DELIVERED.name());
    }

    @Transactional(readOnly=true)
    public LocalDate returnDeadline(Long orderId) {
        Order order=requireOrder(orderId); Shipment shipment=requireDeliveredShipment(orderId);
        int days=order.getProduct().getType()==ProductType.PERSONAL_CARE?14:30;
        return shipment.getDeliveredAt().atZone(ZoneOffset.UTC).toLocalDate().plusDays(days);
    }

    @Transactional(readOnly=true)
    public boolean isReturnEligible(Long orderId) {
        return eligibility(orderId).eligible();
    }

    @Transactional(readOnly=true)
    public Eligibility eligibility(Long orderId) {
        Order order=requireOrder(orderId); Shipment shipment=shipments.findByOrderId(orderId).orElse(null);
        if(shipment==null || shipment.getStatus()!=ShipmentStatus.DELIVERED || order.getStatus()!=OrderStatus.DELIVERED)
            return new Eligibility(false,null,"NOT_DELIVERED","Order has not been delivered.");
        int days=order.getProduct().getType()==ProductType.PERSONAL_CARE?14:30;
        LocalDate deadline=shipment.getDeliveredAt().atZone(ZoneOffset.UTC).toLocalDate().plusDays(days);
        if(order.getProduct().isFinalSale()) return new Eligibility(false,deadline,"FINAL_SALE","Final-sale products are not eligible for standard returns.");
        if(LocalDate.now(clock).isAfter(deadline)) return new Eligibility(false,deadline,"WINDOW_EXPIRED","The return window has expired.");
        return new Eligibility(true,deadline,null,"Eligible for a return request.");
    }

    public record Eligibility(boolean eligible, LocalDate deadline, String reasonCode, String message) {}

    @Transactional
    public ReturnRequest requestReturn(Long orderId, ReturnReason reason, String description) {
        if(!isReturnEligible(orderId)) throw new IllegalStateException("Order is not eligible for return");
        if(returns.findByOrderId(orderId).isPresent()) throw new IllegalStateException("A return request already exists for this order");
        Order order=requireOrder(orderId);
        ReturnRequest request=returns.save(new ReturnRequest(order,reason,description,now()));
        history("RETURN",request.getId(),null,request.getStatus().name()); return request;
    }

    @Transactional
    public ReturnRequest decideReturn(Long returnId, ReturnStatus decision) {
        if(decision!=ReturnStatus.APPROVED && decision!=ReturnStatus.REJECTED) throw new IllegalArgumentException("Decision must be APPROVED or REJECTED");
        ReturnRequest request=returns.findById(returnId).orElseThrow(()->new IllegalArgumentException("Return not found"));
        if(request.getStatus()!=ReturnStatus.REQUESTED) throw new IllegalStateException("Return already decided");
        request.setStatus(decision); history("RETURN",returnId,ReturnStatus.REQUESTED.name(),decision.name());
        if(decision==ReturnStatus.APPROVED) {
            Refund refund=refunds.save(new Refund(request,now())); history("REFUND",refund.getId(),null,refund.getStatus().name());
        }
        return request;
    }

    @Transactional
    public Refund completeRefund(Long refundId, RefundStatus outcome) {
        if(outcome!=RefundStatus.REFUND_SUCCESS && outcome!=RefundStatus.REFUND_FAILED) throw new IllegalArgumentException("Outcome must be REFUND_SUCCESS or REFUND_FAILED");
        Refund refund=refunds.findById(refundId).orElseThrow(()->new IllegalArgumentException("Refund not found"));
        if(refund.getStatus()!=RefundStatus.REFUND_INITIATED) throw new IllegalStateException("Refund already completed");
        refund.setStatus(outcome,now()); history("REFUND",refundId,RefundStatus.REFUND_INITIATED.name(),outcome.name()); return refund;
    }

    private void transitionShipmentEntity(Shipment shipment, ShipmentStatus next, Instant at) {
        ShipmentStatus previous=shipment.getStatus();
        boolean valid=(previous==ShipmentStatus.IN_PROGRESS && next==ShipmentStatus.SHIPPED)
                || (previous==ShipmentStatus.SHIPPED && next==ShipmentStatus.DELIVERED);
        if(!valid) throw new IllegalStateException("Invalid shipment transition: "+previous+" -> "+next);
        shipment.setStatus(next); if(next==ShipmentStatus.DELIVERED) shipment.setDeliveredAt(at);
        history("SHIPMENT",shipment.getId(),previous.name(),next.name());
    }
    private Shipment requireDeliveredShipment(Long orderId) {
        Shipment s=shipments.findByOrderId(orderId).orElseThrow(()->new IllegalStateException("Shipment not found"));
        if(s.getStatus()!=ShipmentStatus.DELIVERED || s.getDeliveredAt()==null) throw new IllegalStateException("Order has not been delivered");
        return s;
    }
    private Order requireOrder(Long id){return orders.findById(id).orElseThrow(()->new IllegalArgumentException("Order not found: "+id));}
    private void history(String type,Long id,String from,String to){histories.save(new StatusHistory(type,id,from,to,now()));}
    private Instant now(){return clock.instant();}
}
