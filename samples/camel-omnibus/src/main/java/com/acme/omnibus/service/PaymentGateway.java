package com.acme.omnibus.service;

import com.acme.omnibus.model.Payment;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;

/**
 * Acquirer gateway stub. Amounts above 50,000 are declined, demonstrating choice / doCatch / compensation.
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
