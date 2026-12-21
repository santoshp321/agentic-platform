package com.agentplatform.customersupport.domain;

import jakarta.persistence.*;
import java.time.Instant;
import static com.agentplatform.customersupport.domain.Statuses.OrderStatus;

@Entity
@Table(name="orders")
public class Order {
    @Id @GeneratedValue(strategy=GenerationType.IDENTITY) private Long id;
    @Column(nullable=false, unique=true) private String orderNumber;
    @ManyToOne(optional=false, fetch=FetchType.LAZY) private Product product;
    @Column(nullable=false, updatable=false) private int quantity=1;
    @Enumerated(EnumType.STRING) @Column(nullable=false) private OrderStatus status;
    @Column(nullable=false, updatable=false) private Instant createdAt;
    protected Order() {}
    public Order(String orderNumber, Product product, Instant createdAt){this.orderNumber=orderNumber;this.product=product;this.createdAt=createdAt;this.status=OrderStatus.ORDERED;}
    public Long getId(){return id;} public String getOrderNumber(){return orderNumber;} public Product getProduct(){return product;} public int getQuantity(){return quantity;} public OrderStatus getStatus(){return status;} public Instant getCreatedAt(){return createdAt;}
    public void setStatus(OrderStatus status){this.status=status;}
}
