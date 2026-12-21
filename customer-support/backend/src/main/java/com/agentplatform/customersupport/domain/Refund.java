package com.agentplatform.customersupport.domain;

import jakarta.persistence.*;
import java.time.Instant;
import static com.agentplatform.customersupport.domain.Statuses.RefundStatus;

@Entity
@Table(name="refunds")
public class Refund {
    @Id @GeneratedValue(strategy=GenerationType.IDENTITY) private Long id;
    @OneToOne(optional=false, fetch=FetchType.LAZY) @JoinColumn(nullable=false, unique=true) private ReturnRequest returnRequest;
    @Enumerated(EnumType.STRING) @Column(nullable=false) private RefundStatus status;
    @Column(nullable=false, updatable=false) private Instant initiatedAt;
    private Instant processedAt;
    protected Refund() {}
    public Refund(ReturnRequest request, Instant initiatedAt){this.returnRequest=request;this.initiatedAt=initiatedAt;this.status=RefundStatus.REFUND_INITIATED;}
    public Long getId(){return id;} public ReturnRequest getReturnRequest(){return returnRequest;} public RefundStatus getStatus(){return status;} public Instant getInitiatedAt(){return initiatedAt;} public Instant getProcessedAt(){return processedAt;}
    public void setStatus(RefundStatus status, Instant processedAt){this.status=status;this.processedAt=processedAt;}
}
