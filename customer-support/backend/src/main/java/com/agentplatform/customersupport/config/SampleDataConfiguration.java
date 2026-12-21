package com.agentplatform.customersupport.config;

import com.agentplatform.customersupport.domain.*;
import com.agentplatform.customersupport.repository.*;
import org.springframework.boot.CommandLineRunner;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.annotation.Transactional;
import java.time.Instant;
import java.util.List;
import static com.agentplatform.customersupport.domain.Statuses.*;

@Configuration
public class SampleDataConfiguration {
    @Bean
    CommandLineRunner loadSampleData(ProductRepository products, OrderRepository orders,
                                     ShipmentRepository shipments, StatusHistoryRepository histories) {
        return args -> seed(products,orders,shipments,histories);
    }

    @Transactional
    void seed(ProductRepository products, OrderRepository orders, ShipmentRepository shipments, StatusHistoryRepository histories) {
        if(products.count()>0) return;
        List<Product> sample=products.saveAll(List.of(
                new Product("ELEC-001","Wireless Headphones",ProductType.ELECTRONICS,false),
                new Product("ELEC-002","Clearance Tablet",ProductType.ELECTRONICS,true),
                new Product("CARE-001","Daily Moisturizer",ProductType.PERSONAL_CARE,false),
                new Product("CARE-002","Gentle Cleanser",ProductType.PERSONAL_CARE,false),
                new Product("APP-001","Cotton T-Shirt",ProductType.APPAREL,false),
                new Product("APP-002","Clearance Jacket",ProductType.APPAREL,true)));
        Instant now=Instant.now();
        Order demo=orders.save(new Order("ORD-DEMO-0001",sample.get(0),now));
        histories.save(new StatusHistory("ORDER",demo.getId(),null,OrderStatus.ORDERED.name(),now));
        Shipment shipment=shipments.save(new Shipment(demo));
        histories.save(new StatusHistory("SHIPMENT",shipment.getId(),null,ShipmentStatus.IN_PROGRESS.name(),now));
    }
}
