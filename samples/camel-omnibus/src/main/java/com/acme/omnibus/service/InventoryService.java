package com.acme.omnibus.service;

import com.acme.omnibus.model.OrderLine;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

/**
 * 库存预留。SKU-OUT 用于演示 split 分支里的失败处理。
 */
@Service
public class InventoryService {

    private static final Logger log = LoggerFactory.getLogger(InventoryService.class);

    public boolean reserve(OrderLine line) {
        if (line.getSku() == null || line.getSku().isEmpty()) {
            throw new IllegalArgumentException("sku is required");
        }
        if ("SKU-OUT".equals(line.getSku())) {
            throw new IllegalStateException("out of stock: " + line.getSku());
        }
        log.info("reserved {} x{}", line.getSku(), line.getQty());
        return true;
    }
}
