package com.agentplatform.customersupport.domain;

import jakarta.persistence.*;
import static com.agentplatform.customersupport.domain.Statuses.ProductType;

@Entity
@Table(name = "products")
public class Product {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
    @Column(nullable = false, unique = true) private String sku;
    @Column(nullable = false) private String name;
    @Enumerated(EnumType.STRING) @Column(nullable = false) private ProductType type;
    @Column(nullable = false) private boolean finalSale;
    protected Product() {}
    public Product(String sku, String name, ProductType type, boolean finalSale) { this.sku=sku; this.name=name; this.type=type; this.finalSale=finalSale; }
    public Long getId(){return id;} public String getSku(){return sku;} public String getName(){return name;} public ProductType getType(){return type;} public boolean isFinalSale(){return finalSale;}
}
