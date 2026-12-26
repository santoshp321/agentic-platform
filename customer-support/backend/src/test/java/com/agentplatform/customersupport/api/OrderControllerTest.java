package com.agentplatform.customersupport.api;

import com.agentplatform.customersupport.domain.Order;
import com.agentplatform.customersupport.domain.Product;
import com.agentplatform.customersupport.repository.*;
import com.agentplatform.customersupport.service.SupportWorkflowService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.domain.PageRequest;
import static com.agentplatform.customersupport.domain.Statuses.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(OrderController.class)
@Import(ApiExceptionHandler.class)
class OrderControllerTest {
    @Autowired MockMvc mvc;
    @MockitoBean SupportWorkflowService workflow;
    @MockitoBean OrderRepository orders;
    @MockitoBean ShipmentRepository shipments;
    @MockitoBean ReturnRequestRepository returns;
    @MockitoBean RefundRepository refunds;
    @MockitoBean StatusHistoryRepository histories;
    @MockitoBean ProductRepository products;

    @Test void productsReturnsEveryCatalogProductWithStableSku() throws Exception {
        when(products.findAll()).thenReturn(List.of(
                new Product("SKU-TEE", "Cotton T-Shirt", ProductType.APPAREL, false),
                new Product("SKU-SHOES", "Running Shoes", ProductType.APPAREL, false),
                new Product("SKU-MOISTURIZER", "Daily Moisturizer", ProductType.PERSONAL_CARE, false)
        ));

        mvc.perform(get("/api/products"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$", org.hamcrest.Matchers.hasSize(3)))
                .andExpect(jsonPath("$[0].sku").value("SKU-TEE"))
                .andExpect(jsonPath("$[0].name").value("Cotton T-Shirt"));

        verify(products).findAll();
    }

    @Test void missingOrderMapsTo404() throws Exception {
        when(orders.findByOrderNumber("ORD-UNKNOWN")).thenReturn(Optional.empty());
        mvc.perform(get("/api/orders/ORD-UNKNOWN"))
                .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("NOT_FOUND"));
    }

    @Test void recentOrdersDefaultsToThreeAndQueriesNewestFirst() throws Exception {
        Order order=new Order("ORD-RECENT",new Product("SKU-1","Item",ProductType.APPAREL,false),Instant.EPOCH);
        when(orders.findAllByOrderByCreatedAtDescIdDesc(PageRequest.of(0,3))).thenReturn(List.of(order));

        mvc.perform(get("/api/orders/recent"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].orderNumber").value("ORD-RECENT"))
                .andExpect(jsonPath("$[0].product.name").value("Item"))
                .andExpect(jsonPath("$[0].shipment").doesNotExist());

        verify(orders).findAllByOrderByCreatedAtDescIdDesc(PageRequest.of(0,3));
    }

    @Test void recentOrdersCapsRequestedLimitAtTen() throws Exception {
        when(orders.findAllByOrderByCreatedAtDescIdDesc(PageRequest.of(0,10))).thenReturn(List.of());

        mvc.perform(get("/api/orders/recent").param("limit","25"))
                .andExpect(status().isOk()).andExpect(jsonPath("$").isArray());

        verify(orders).findAllByOrderByCreatedAtDescIdDesc(PageRequest.of(0,10));
    }

    @Test void recentOrdersRejectsNonPositiveLimit() throws Exception {
        mvc.perform(get("/api/orders/recent").param("limit","0"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        verifyNoInteractions(orders);
    }

    @Test void invalidOrderStatusMapsTo400() throws Exception {
        Order order=new Order("ORD-1",new Product("S1","Item",ProductType.APPAREL,false),Instant.EPOCH);
        when(orders.findByOrderNumber("ORD-1")).thenReturn(Optional.of(order));
        mvc.perform(patch("/api/orders/ORD-1/status").contentType("application/json").content("{\"status\":\"NOPE\"}"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        verifyNoInteractions(workflow);
    }

    @Test void rejectedBusinessTransitionMapsTo409() throws Exception {
        Order order=new Order("ORD-2",new Product("S2","Item",ProductType.APPAREL,false),Instant.EPOCH);
        when(orders.findByOrderNumber("ORD-2")).thenReturn(Optional.of(order));
        doThrow(new IllegalStateException("Invalid order transition" )).when(workflow).transitionOrder(order.getId(),OrderStatus.CANCELLED);
        mvc.perform(patch("/api/orders/ORD-2/status").contentType("application/json").content("{\"status\":\"CANCELLED\"}"))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("BUSINESS_CONFLICT"));
    }
}
