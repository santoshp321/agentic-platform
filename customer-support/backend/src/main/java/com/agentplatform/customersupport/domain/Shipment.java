package com.agentplatform.customersupport.domain;

import jakarta.persistence.*;
import java.time.Instant;
import static com.agentplatform.customersupport.domain.Statuses.ShipmentStatus;

@Entity
@Table(name="shipments")
public class Shipment {
    @Id @GeneratedValue(strategy=GenerationType.IDENTITY) private Long id;
    @OneToOne(optional=false, fetch=FetchType.LAZY) @JoinColumn(nullable=false, unique=true) private Order order;
    @Enumerated(EnumType.STRING) @Column(nullable=false) private ShipmentStatus status;
    private Instant deliveredAt;
    protected Shipment() {}
    public Shipment(Order order){this.order=order;this.status=ShipmentStatus.IN_PROGRESS;}
    public Long getId(){return id;} public Order getOrder(){return order;} public ShipmentStatus getStatus(){return status;} public Instant getDeliveredAt(){return deliveredAt;}
    public void setStatus(ShipmentStatus s){status=s;} public void setDeliveredAt(Instant t){deliveredAt=t;}
}
