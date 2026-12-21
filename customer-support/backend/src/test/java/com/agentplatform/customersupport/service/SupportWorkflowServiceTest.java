package com.agentplatform.customersupport.service;

import com.agentplatform.customersupport.domain.*;
import com.agentplatform.customersupport.repository.*;
import org.junit.jupiter.api.Test;
import java.time.*;
import static com.agentplatform.customersupport.domain.Statuses.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.any;

class SupportWorkflowServiceTest {
    private SupportWorkflowService service(OrderRepository orders, ShipmentRepository shipments, ProductRepository products, Clock clock) {
        return new SupportWorkflowService(products,orders,shipments,mock(ReturnRequestRepository.class),mock(RefundRepository.class),mock(StatusHistoryRepository.class),clock);
    }

    @Test void deadlineUsesUtcCalendarDateAndInclusiveWindow() {
        OrderRepository orders=mock(OrderRepository.class); ShipmentRepository shipments=mock(ShipmentRepository.class);
        ProductRepository products=mock(ProductRepository.class);
        Product p=new Product("A","Apparel",ProductType.APPAREL,false);
        Order o=new Order("ORD-A",p,Instant.parse("2026-01-01T00:00:00Z"));
        o.setStatus(OrderStatus.DELIVERED);
        Shipment s=new Shipment(o); s.setStatus(ShipmentStatus.DELIVERED); s.setDeliveredAt(Instant.parse("2026-12-01T23:30:00Z"));
        when(orders.findById(4L)).thenReturn(java.util.Optional.of(o)); when(shipments.findByOrderId(4L)).thenReturn(java.util.Optional.of(s));
        SupportWorkflowService svc=service(orders,shipments,products,Clock.fixed(Instant.parse("2026-12-31T23:59:59Z"),ZoneOffset.UTC));
        assertEquals(LocalDate.of(2026,12,31),svc.returnDeadline(4L)); assertTrue(svc.isReturnEligible(4L));
    }

    @Test void returnIsIneligibleAfterInclusiveDeadline() {
        OrderRepository orders=mock(OrderRepository.class); ShipmentRepository shipments=mock(ShipmentRepository.class);
        ProductRepository products=mock(ProductRepository.class);
        Order o=new Order("ORD-B",new Product("B","Care",ProductType.PERSONAL_CARE,false),Instant.EPOCH);
        o.setStatus(OrderStatus.DELIVERED);
        Shipment s=new Shipment(o); s.setStatus(ShipmentStatus.DELIVERED); s.setDeliveredAt(Instant.parse("2026-12-01T10:00:00Z"));
        when(orders.findById(5L)).thenReturn(java.util.Optional.of(o)); when(shipments.findByOrderId(5L)).thenReturn(java.util.Optional.of(s));
        SupportWorkflowService svc=service(orders,shipments,products,Clock.fixed(Instant.parse("2026-12-16T00:00:00Z"),ZoneOffset.UTC));
        assertFalse(svc.isReturnEligible(5L));
    }

    @Test void finalSaleIsIneligibleEvenInsideWindow() {
        OrderRepository orders=mock(OrderRepository.class); ShipmentRepository shipments=mock(ShipmentRepository.class);
        Product p=new Product("FS","Final sale",ProductType.ELECTRONICS,true);
        Order o=new Order("ORD-FS",p,Instant.EPOCH); o.setStatus(OrderStatus.DELIVERED);
        Shipment s=new Shipment(o); s.setStatus(ShipmentStatus.DELIVERED); s.setDeliveredAt(Instant.now());
        when(orders.findById(8L)).thenReturn(java.util.Optional.of(o)); when(shipments.findByOrderId(8L)).thenReturn(java.util.Optional.of(s));
        assertFalse(service(orders,shipments,mock(ProductRepository.class),Clock.systemUTC()).isReturnEligible(8L));
    }

    @Test void invalidOrderTransitionDoesNotChangeStatusOrWriteHistory() {
        OrderRepository orders=mock(OrderRepository.class); StatusHistoryRepository history=mock(StatusHistoryRepository.class);
        Order order=new Order("ORD-X",new Product("X","Thing",ProductType.APPAREL,false),Instant.EPOCH);
        when(orders.findById(9L)).thenReturn(java.util.Optional.of(order));
        SupportWorkflowService svc=new SupportWorkflowService(mock(ProductRepository.class),orders,mock(ShipmentRepository.class),mock(ReturnRequestRepository.class),mock(RefundRepository.class),history,Clock.systemUTC());
        assertThrows(IllegalStateException.class,()->svc.transitionOrder(9L,OrderStatus.DELIVERED));
        assertEquals(OrderStatus.ORDERED,order.getStatus()); verifyNoInteractions(history);
    }

    @Test void deliveryTransitionUpdatesShipmentOrderAndBothHistories() {
        OrderRepository orders=mock(OrderRepository.class); ShipmentRepository shipments=mock(ShipmentRepository.class);
        StatusHistoryRepository history=mock(StatusHistoryRepository.class);
        Order order=new Order("ORD-D",new Product("D","Thing",ProductType.APPAREL,false),Instant.EPOCH); order.setStatus(OrderStatus.SHIPPED);
        Shipment shipment=new Shipment(order); shipment.setStatus(ShipmentStatus.SHIPPED);
        when(shipments.findByOrderId(10L)).thenReturn(java.util.Optional.of(shipment));
        SupportWorkflowService svc=new SupportWorkflowService(mock(ProductRepository.class),orders,shipments,mock(ReturnRequestRepository.class),mock(RefundRepository.class),history,Clock.fixed(Instant.parse("2026-12-21T12:00:00Z"),ZoneOffset.UTC));
        svc.deliverShipment(10L);
        assertEquals(OrderStatus.DELIVERED,order.getStatus()); assertEquals(ShipmentStatus.DELIVERED,shipment.getStatus()); assertNotNull(shipment.getDeliveredAt());
        verify(history).save(argThat(h->h.getOwnerType().equals("ORDER") && h.getPreviousStatus().equals("SHIPPED") && h.getNewStatus().equals("DELIVERED")));
        verify(history).save(argThat(h->h.getOwnerType().equals("SHIPMENT") && h.getPreviousStatus().equals("SHIPPED") && h.getNewStatus().equals("DELIVERED")));
    }

    @Test void approvingReturnCreatesInitiatedRefundAndRecordsBothTransitions() {
        ReturnRequestRepository returnRepo=mock(ReturnRequestRepository.class); RefundRepository refundRepo=mock(RefundRepository.class);
        StatusHistoryRepository history=mock(StatusHistoryRepository.class);
        ReturnRequest request=new ReturnRequest(new Order("ORD-R",new Product("R","Thing",ProductType.APPAREL,false),Instant.EPOCH),ReturnReason.CHANGED_MIND,null,Instant.EPOCH);
        when(returnRepo.findById(12L)).thenReturn(java.util.Optional.of(request));
        when(refundRepo.save(any(Refund.class))).thenAnswer(invocation->invocation.getArgument(0));
        SupportWorkflowService svc=new SupportWorkflowService(mock(ProductRepository.class),mock(OrderRepository.class),mock(ShipmentRepository.class),returnRepo,refundRepo,history,Clock.systemUTC());
        svc.decideReturn(12L,ReturnStatus.APPROVED);
        assertEquals(ReturnStatus.APPROVED,request.getStatus());
        verify(refundRepo).save(argThat(r->r.getStatus()==RefundStatus.REFUND_INITIATED));
        verify(history).save(argThat(h->h.getOwnerType().equals("RETURN") && h.getNewStatus().equals("APPROVED")));
        verify(history).save(argThat(h->h.getOwnerType().equals("REFUND") && h.getPreviousStatus()==null && h.getNewStatus().equals("REFUND_INITIATED")));
    }

    @Test void failedRefundIsTerminal() {
        RefundRepository refundRepo=mock(RefundRepository.class); StatusHistoryRepository history=mock(StatusHistoryRepository.class);
        Refund refund=new Refund(new ReturnRequest(new Order("ORD-RF",new Product("RF","Thing",ProductType.APPAREL,false),Instant.EPOCH),ReturnReason.OTHER,null,Instant.EPOCH),Instant.EPOCH);
        when(refundRepo.findById(13L)).thenReturn(java.util.Optional.of(refund));
        SupportWorkflowService svc=new SupportWorkflowService(mock(ProductRepository.class),mock(OrderRepository.class),mock(ShipmentRepository.class),mock(ReturnRequestRepository.class),refundRepo,history,Clock.systemUTC());
        svc.completeRefund(13L,RefundStatus.REFUND_FAILED);
        assertEquals(RefundStatus.REFUND_FAILED,refund.getStatus());
        assertThrows(IllegalStateException.class,()->svc.completeRefund(13L,RefundStatus.REFUND_SUCCESS));
        verify(history,times(1)).save(any(StatusHistory.class));
    }
}
