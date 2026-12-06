package com.acme.omnibus.service;

import com.acme.omnibus.model.Payment;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;

/**
 * 收单网关桩。金额超过 5 万视为被拒，用于演示 choice / doCatch / 补偿。
 */
@Service
public class PaymentGateway {

    private static final BigDecimal LIMIT = new BigDecimal("50000");

    public String capture(Payment payment) {
        if (payment.getAmount() != null && payment.getAmount().compareTo(LIMIT) > 0) {
            return "DECLINED";
        }
        return "CAPTURED";
    }
}
