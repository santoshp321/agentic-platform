package com.agentplatform.customersupport.repository;
import com.agentplatform.customersupport.domain.Product;
import org.springframework.data.jpa.repository.JpaRepository;
public interface ProductRepository extends JpaRepository<Product,Long> { boolean existsBySku(String sku); java.util.Optional<Product> findBySku(String sku); }
