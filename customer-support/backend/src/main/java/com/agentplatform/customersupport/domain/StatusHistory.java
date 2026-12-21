package com.agentplatform.customersupport.domain;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
@Table(name="status_history", indexes=@Index(name="idx_status_history_owner", columnList="ownerType, ownerId, changedAt"))
public class StatusHistory {
    @Id @GeneratedValue(strategy=GenerationType.IDENTITY) private Long id;
    @Column(nullable=false, length=24) private String ownerType;
    @Column(nullable=false) private Long ownerId;
    @Column(length=32) private String previousStatus;
    @Column(nullable=false, length=32) private String newStatus;
    @Column(nullable=false, updatable=false) private Instant changedAt;
    protected StatusHistory() {}
    public StatusHistory(String ownerType, Long ownerId, String previousStatus, String newStatus, Instant changedAt){this.ownerType=ownerType;this.ownerId=ownerId;this.previousStatus=previousStatus;this.newStatus=newStatus;this.changedAt=changedAt;}
    public Long getId(){return id;} public String getOwnerType(){return ownerType;} public Long getOwnerId(){return ownerId;} public String getPreviousStatus(){return previousStatus;} public String getNewStatus(){return newStatus;} public Instant getChangedAt(){return changedAt;}
}
