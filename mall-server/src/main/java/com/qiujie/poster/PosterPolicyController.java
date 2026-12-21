package com.qiujie.poster;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

@RestController
@RequestMapping("/internal/poster/policies")
public class PosterPolicyController {
    private final PosterStrategyService policies;
    private final byte[] secret;

    public PosterPolicyController(PosterStrategyService policies, @Value("${POSTER_SERVICE_TOKEN:}") String secret) {
        this.policies = policies;
        this.secret = secret.getBytes(StandardCharsets.UTF_8);
    }

    @GetMapping("/{scene}")
    public ResponseEntity<PosterStrategyService.Snapshot> resolve(@PathVariable String scene,
            @RequestHeader(value="X-Poster-Token", defaultValue="") String token) {
        if (secret.length < 32 || !MessageDigest.isEqual(secret, token.getBytes(StandardCharsets.UTF_8)))
            throw new PosterError(403, "服务凭证无效");
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(policies.resolve(scene));
    }
}
