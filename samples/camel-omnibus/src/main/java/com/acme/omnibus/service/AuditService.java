package com.acme.omnibus.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * 审计。被 wireTap、onCompletion、intercept 三处调用，用于验证「旁路不影响主链路」。
 */
@Service
public class AuditService {

    private static final Logger log = LoggerFactory.getLogger(AuditService.class);

    private final List<String> records = Collections.synchronizedList(new ArrayList<>());

    public void record(String message) {
        records.add(message);
        log.info("audit: {}", message);
    }

    public List<String> records() {
        return List.copyOf(records);
    }

    public void clear() {
        records.clear();
    }
}
