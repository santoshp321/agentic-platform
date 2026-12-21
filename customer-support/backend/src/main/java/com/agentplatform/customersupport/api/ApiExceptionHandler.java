package com.agentplatform.customersupport.api;

import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.server.ResponseStatusException;
import static com.agentplatform.customersupport.api.ApiModels.ErrorView;

@RestControllerAdvice
public class ApiExceptionHandler {
    @ExceptionHandler(MissingResourceException.class)
    public org.springframework.http.ResponseEntity<ErrorView> notFound(MissingResourceException e) {
        return org.springframework.http.ResponseEntity.status(HttpStatus.NOT_FOUND).body(new ErrorView("NOT_FOUND",e.getMessage()));
    }
    @ExceptionHandler(IllegalArgumentException.class)
    public org.springframework.http.ResponseEntity<ErrorView> badRequest(IllegalArgumentException e) {
        return org.springframework.http.ResponseEntity.badRequest().body(new ErrorView("INVALID_REQUEST",e.getMessage()));
    }
    @ExceptionHandler(IllegalStateException.class)
    public org.springframework.http.ResponseEntity<ErrorView> conflict(IllegalStateException e) {
        return org.springframework.http.ResponseEntity.status(HttpStatus.CONFLICT).body(new ErrorView("BUSINESS_CONFLICT",e.getMessage()));
    }
}
