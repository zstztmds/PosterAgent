package com.qiujie.poster;

import com.qiujie.common.Response;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

class PosterError extends RuntimeException {
    final int status;

    PosterError(int status, String message) {
        super(message);
        this.status = status;
    }
}

@Order(Ordered.HIGHEST_PRECEDENCE)
@RestControllerAdvice(basePackageClasses = PosterError.class)
class PosterAdvice {
    @ExceptionHandler(PosterError.class)
    ResponseEntity<Response<Void>> handle(PosterError e) {
        return ResponseEntity.status(e.status).body(Response.error(e.status, e.getMessage()));
    }
}
