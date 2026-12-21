package com.agentplatform.customersupport.domain;

import jakarta.persistence.*;
import java.time.Instant;
import static com.agentplatform.customersupport.domain.Statuses.ReturnReason;
import static com.agentplatform.customersupport.domain.Statuses.ReturnStatus;

@Entity
@Table(name="return_requests")
public class ReturnRequest {
    @Id @GeneratedValue(strategy=GenerationType.IDENTITY) private Long id;
    @OneToOne(optional=false, fetch=FetchType.LAZY) @JoinColumn(nullable=false, unique=true) private Order order;
    @Enumerated(EnumType.STRING) @Column(nullable=false) private ReturnReason reason;
    @Column(length=2000) private String issueDescription;
    @Enumerated(EnumType.STRING) @Column(nullable=false) private ReturnStatus status;
    @Column(nullable=false, updatable=false) private Instant requestedAt;
    protected ReturnRequest() {}
    public ReturnRequest(Order order, ReturnReason reason, String issueDescription, Instant requestedAt){this.order=order;this.reason=reason;this.issueDescription=issueDescription;this.requestedAt=requestedAt;this.status=ReturnStatus.REQUESTED;}
    public Long getId(){return id;} public Order getOrder(){return order;} public ReturnReason getReason(){return reason;} public String getIssueDescription(){return issueDescription;} public ReturnStatus getStatus(){return status;} public Instant getRequestedAt(){return requestedAt;}
    public void setStatus(ReturnStatus status){this.status=status;}
}
