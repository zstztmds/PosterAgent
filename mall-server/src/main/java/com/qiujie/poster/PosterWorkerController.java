package com.qiujie.poster;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Map;

@RestController
@ConditionalOnProperty(name="POSTER_QUEUE_ENABLED", havingValue="true")
@RequestMapping("/internal/poster/worker")
public class PosterWorkerController {
    private final PosterLeaseService leases;
    private final String secret;

    public PosterWorkerController(PosterLeaseService leases,@Value("${POSTER_SERVICE_TOKEN:}") String secret) {
        this.leases=leases;
        if (secret.length()<32) throw new IllegalStateException("缺少海报服务凭证");
        this.secret=secret;
    }

    @PostMapping("/{action}")
    public Object update(@PathVariable String action, @RequestHeader(value="X-Poster-Token",defaultValue="") String token,
                         @RequestBody JsonNode body) {
        if (!MessageDigest.isEqual(secret.getBytes(StandardCharsets.UTF_8),token.getBytes(StandardCharsets.UTF_8)))
            throw new PosterError(403,"服务凭证无效");
        var run=new PosterLeaseService.Run(body.path("id").asText(),body.path("version").asInt(),body.path("worker").asText());
        String node=body.path("node").asText();
        if ((action.equals("start") || action.equals("save")) && (node.isBlank() || node.length()>128))
            throw new PosterError(422,"节点无效");
        switch (action) {
            case "claim" -> { return leases.claim(run); }
            case "heartbeat" -> leases.heartbeat(run);
            case "start" -> leases.start(run,node,body.path("paid").asBoolean());
            case "save" -> leases.save(run,node,body.required("output"));
            case "finish" -> leases.complete(run,body.required("result"));
            case "fail" -> leases.fail(run,body.path("code").asText());
            default -> throw new PosterError(404,"未知操作");
        }
        return Map.of("ok",true);
    }
}
