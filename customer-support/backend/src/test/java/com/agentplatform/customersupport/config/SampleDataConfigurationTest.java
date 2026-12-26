package com.agentplatform.customersupport.config;

import com.agentplatform.customersupport.domain.Order;
import com.agentplatform.customersupport.domain.Product;
import com.agentplatform.customersupport.domain.Statuses.ProductType;
import com.agentplatform.customersupport.repository.OrderRepository;
import com.agentplatform.customersupport.repository.ProductRepository;
import com.agentplatform.customersupport.repository.ShipmentRepository;
import com.agentplatform.customersupport.repository.StatusHistoryRepository;
import org.junit.jupiter.api.Test;

import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class SampleDataConfigurationTest {

    @Test
    void seedsASeparateCottonTShirtOrderWhenItIsMissing() {
        ProductRepository products = mock(ProductRepository.class);
        OrderRepository orders = mock(OrderRepository.class);
        ShipmentRepository shipments = mock(ShipmentRepository.class);
        StatusHistoryRepository histories = mock(StatusHistoryRepository.class);
        Product shirt = new Product("APP-001", "Cotton T-Shirt", ProductType.APPAREL, false);
        when(products.count()).thenReturn(1L);
        when(products.findBySku("APP-001")).thenReturn(Optional.of(shirt));
        when(orders.findByOrderNumber("ORD-DEMO-0002")).thenReturn(Optional.empty());
        when(orders.save(any(Order.class))).thenAnswer(invocation -> invocation.getArgument(0));

        new SampleDataConfiguration().seed(products, orders, shipments, histories);

        var saved = org.mockito.ArgumentCaptor.forClass(Order.class);
        verify(orders).save(saved.capture());
        assertEquals("ORD-DEMO-0002", saved.getValue().getOrderNumber());
        assertSame(shirt, saved.getValue().getProduct());
        verify(histories).save(any());
        verify(shipments, never()).save(any());
    }

    @Test
    void doesNotCreateTheCottonTShirtOrderAgainOnRestart() {
        ProductRepository products = mock(ProductRepository.class);
        OrderRepository orders = mock(OrderRepository.class);
        ShipmentRepository shipments = mock(ShipmentRepository.class);
        StatusHistoryRepository histories = mock(StatusHistoryRepository.class);
        Product shirt = new Product("APP-001", "Cotton T-Shirt", ProductType.APPAREL, false);
        Order existing = new Order("ORD-DEMO-0002", shirt, java.time.Instant.now());
        when(products.count()).thenReturn(1L);
        when(products.findBySku("APP-001")).thenReturn(Optional.of(shirt));
        when(orders.findByOrderNumber("ORD-DEMO-0002")).thenReturn(Optional.of(existing));

        new SampleDataConfiguration().seed(products, orders, shipments, histories);

        verify(orders, never()).save(any());
        verify(histories, never()).save(any());
    }
}
