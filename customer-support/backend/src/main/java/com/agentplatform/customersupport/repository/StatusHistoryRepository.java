package com.agentplatform.customersupport.repository;
import com.agentplatform.customersupport.domain.StatusHistory;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;
public interface StatusHistoryRepository extends JpaRepository<StatusHistory,Long> { List<StatusHistory> findByOwnerTypeAndOwnerIdOrderByChangedAtAsc(String ownerType, Long ownerId); }
