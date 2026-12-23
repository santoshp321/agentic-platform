package com.agentplatform.customersupport.api;

import com.agentplatform.customersupport.domain.*;
import com.agentplatform.customersupport.repository.*;
import com.agentplatform.customersupport.service.SupportWorkflowService;
import org.springframework.http.HttpStatus;
import org.springframework.data.domain.PageRequest;
import org.springframework.web.bind.annotation.*;
import org.springframework.transaction.annotation.Transactional;
import java.util.List;
import static com.agentplatform.customersupport.api.ApiModels.*;
import static com.agentplatform.customersupport.domain.Statuses.*;

@RestController
@RequestMapping("/api")
public class OrderController {
    private final SupportWorkflowService workflow;
    private final OrderRepository orders;
    private final ShipmentRepository shipments;
    private final ReturnRequestRepository returns;
    private final RefundRepository refunds;
    private final StatusHistoryRepository histories;
    private final ProductRepository products;

    public OrderController(SupportWorkflowService workflow, OrderRepository orders, ShipmentRepository shipments,
                           ReturnRequestRepository returns, RefundRepository refunds, StatusHistoryRepository histories,
                           ProductRepository products) {
        this.workflow=workflow;this.orders=orders;this.shipments=shipments;this.returns=returns;this.refunds=refunds;this.histories=histories;this.products=products;
    }

    @GetMapping("/products")
    @Transactional(readOnly=true)
    public List<ProductView> getProducts() {
        return products.findAll().stream().map(p->new ProductView(p.getSku(),p.getName(),p.getType().name(),p.isFinalSale())).toList();
    }

    @PostMapping("/orders")
    @Transactional
    @ResponseStatus(HttpStatus.CREATED)
    public OrderView createOrder(@RequestBody CreateOrderBody body) {
        if(body==null || body.productSku()==null || body.productSku().isBlank()) throw new IllegalArgumentException("productSku is required");
        Product product=products.findBySku(body.productSku()).orElseThrow(()->new MissingResourceException("Product not found: "+body.productSku()));
        Order order=workflow.createOrder(product.getId());
        return view(order);
    }

    @GetMapping("/orders/{orderNumber}")
    @Transactional(readOnly=true)
    public OrderView getOrder(@PathVariable String orderNumber) { return view(requireOrder(orderNumber)); }

    @GetMapping("/orders/recent")
    @Transactional(readOnly=true)
    public List<RecentOrderView> getRecentOrders(@RequestParam(defaultValue="3") int limit) {
        if(limit<1) throw new IllegalArgumentException("limit must be at least 1");
        int boundedLimit=Math.min(limit,10);
        return orders.findAllByOrderByCreatedAtDescIdDesc(PageRequest.of(0,boundedLimit)).stream()
                .map(this::recentOrderView).toList();
    }

    @PatchMapping("/orders/{orderNumber}/status")
    @Transactional
    public OrderView changeOrderStatus(@PathVariable String orderNumber,@RequestBody StatusChange body) {
        if(body==null || body.status()==null) throw new IllegalArgumentException("status is required");
        Order order=requireOrder(orderNumber); OrderStatus next=parse(OrderStatus.class,body.status());
        if(next==OrderStatus.IN_PROGRESS) workflow.startProcessing(order.getId());
        else if(next==OrderStatus.DELIVERED) workflow.deliverShipment(order.getId());
        else workflow.transitionOrder(order.getId(),next);
        return view(order);
    }

    @GetMapping("/orders/{orderNumber}/return-eligibility")
    @Transactional(readOnly=true)
    public EligibilityView eligibility(@PathVariable String orderNumber) {
        Order order=requireOrder(orderNumber); var result=workflow.eligibility(order.getId());
        return new EligibilityView(result.eligible(),result.deadline(),result.reasonCode(),result.message());
    }

    @PostMapping("/orders/{orderNumber}/returns")
    @Transactional
    @ResponseStatus(HttpStatus.CREATED)
    public ReturnView requestReturn(@PathVariable String orderNumber,@RequestBody ReturnRequestBody body) {
        if(body==null || body.reason()==null) throw new IllegalArgumentException("reason is required");
        Order order=requireOrder(orderNumber); ReturnReason reason=parse(ReturnReason.class,body.reason());
        ReturnRequest request=workflow.requestReturn(order.getId(),reason,body.description());
        return returnView(request);
    }

    @PatchMapping("/returns/{returnId}/status")
    @Transactional
    public ReturnView changeReturnStatus(@PathVariable Long returnId,@RequestBody StatusChange body) {
        if(body==null || body.status()==null) throw new IllegalArgumentException("status is required");
        ReturnRequest request=workflow.decideReturn(returnId,parse(ReturnStatus.class,body.status()));
        return returnView(request);
    }

    @PatchMapping("/refunds/{refundId}/status")
    @Transactional
    public RefundView changeRefundStatus(@PathVariable Long refundId,@RequestBody StatusChange body) {
        if(body==null || body.status()==null) throw new IllegalArgumentException("status is required");
        return refundView(workflow.completeRefund(refundId,parse(RefundStatus.class,body.status())));
    }

    private Order requireOrder(String number){return orders.findByOrderNumber(number).orElseThrow(()->new MissingResourceException("Order not found: "+number));}
    private RecentOrderView recentOrderView(Order order) {
        Shipment shipment=shipments.findByOrderId(order.getId()).orElse(null);
        ReturnRequest request=returns.findByOrderId(order.getId()).orElse(null);
        Refund refund=request==null?null:refunds.findByReturnRequestId(request.getId()).orElse(null);
        return new RecentOrderView(order.getOrderNumber(),order.getCreatedAt(),order.getStatus().name(),
                new ProductView(order.getProduct().getSku(),order.getProduct().getName(),order.getProduct().getType().name(),order.getProduct().isFinalSale()),
                shipment==null?null:new RecentShipmentView(shipment.getStatus().name(),shipment.getDeliveredAt()),
                request==null?null:request.getStatus().name(),refund==null?null:refund.getStatus().name());
    }
    private <E extends Enum<E>> E parse(Class<E> type,String raw){try{return Enum.valueOf(type,raw);}catch(RuntimeException e){throw new IllegalArgumentException("Invalid "+type.getSimpleName()+" value: "+raw);}}
    private OrderView view(Order order) {
        Shipment shipment=shipments.findByOrderId(order.getId()).orElse(null);
        ReturnRequest request=returns.findByOrderId(order.getId()).orElse(null);
        return new OrderView(order.getOrderNumber(),order.getStatus().name(),order.getQuantity(),order.getCreatedAt(),
                new ProductView(order.getProduct().getSku(),order.getProduct().getName(),order.getProduct().getType().name(),order.getProduct().isFinalSale()),
                shipment==null?null:shipmentView(shipment),request==null?null:returnView(request),history("ORDER",order.getId()));
    }
    private ShipmentView shipmentView(Shipment s){return new ShipmentView(s.getId(),s.getStatus().name(),s.getDeliveredAt(),history("SHIPMENT",s.getId()));}
    private ReturnView returnView(ReturnRequest r){Refund refund=refunds.findByReturnRequestId(r.getId()).orElse(null);return new ReturnView(r.getId(),r.getReason().name(),r.getIssueDescription(),r.getStatus().name(),r.getRequestedAt(),history("RETURN",r.getId()),refund==null?null:refundView(refund));}
    private RefundView refundView(Refund r){return new RefundView(r.getId(),r.getStatus().name(),r.getInitiatedAt(),r.getProcessedAt(),history("REFUND",r.getId()));}
    private List<HistoryView> history(String type,Long id){return histories.findByOwnerTypeAndOwnerIdOrderByChangedAtAsc(type,id).stream().map(h->new HistoryView(h.getPreviousStatus(),h.getNewStatus(),h.getChangedAt())).toList();}
}
