package com.agentplatform.customersupport.repository;
import com.agentplatform.customersupport.domain.Refund;
import org.springframework.data.jpa.repository.JpaRepository;
public interface RefundRepository extends JpaRepository<Refund,Long> { java.util.Optional<Refund> findByReturnRequestId(Long returnRequestId); }
