package com.acme.omnibus.support;

/**
 * Business validation failure. Corresponds to exceptions thrown by throwException / validation branches in the original Camel route.
 */
public class ValidationException extends RuntimeException {

    public ValidationException(String message) {
        super(message);
    }
}
