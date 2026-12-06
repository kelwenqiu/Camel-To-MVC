package com.acme.omnibus.support;

/**
 * 业务校验失败。对应原 Camel route 里 throwException / 校验分支抛出的异常。
 */
public class ValidationException extends RuntimeException {

    public ValidationException(String message) {
        super(message);
    }
}
