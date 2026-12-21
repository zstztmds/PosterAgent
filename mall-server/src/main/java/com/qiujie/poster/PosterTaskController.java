package com.qiujie.poster;

import cn.dev33.satoken.stp.StpUtil;
import com.fasterxml.jackson.databind.JsonNode;
import com.qiujie.common.Response;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.*;

@RestController
@RequestMapping("/portal/poster/tasks")
public class PosterTaskController {
    private static final Logger log = LoggerFactory.getLogger(PosterTaskController.class);
    private final PosterStrategyService strategies;
    private final PosterAgentClient agent;
    private PosterQueueService queue;

    @org.springframework.beans.factory.annotation.Autowired(required=false)
    void useQueue(PosterQueueService queue) { this.queue = queue; }

    private final Set<String> users = new HashSet<>();

    public PosterTaskController(PosterStrategyService strategies, PosterAgentClient agent,
                                @Value("${POSTER_MARKET_USERS:}") String ids) {
        this.strategies = strategies;
        this.agent = agent;
        for (String id : ids.split(",")) if (id.trim().matches("[1-9][0-9]*")) users.add(id.trim());
    }

    private String owner() {
        String user = StpUtil.getLoginIdAsString();
        if (!users.contains(user)) throw new PosterError(403, "当前账号没有试点店铺权限");
        return "mall:" + user;
    }

    private String task(String id) {
        if (!id.matches("[a-f0-9]{32}")) throw new PosterError(404, "任务不存在");
        return id;
    }

    @PostMapping
    public ResponseEntity<Response<JsonNode>> create(@RequestBody JsonNode request,
            @RequestHeader(value="Idempotency-Key", defaultValue="") String key,
            @RequestParam(defaultValue="false") boolean force) {
        String owner = owner();
        if (!key.matches("[A-Za-z0-9_.:-]{1,128}")) throw new PosterError(400, "需要有效的幂等键");
        if (request.has("context") || request.has("owner") || request.has("strategy_version"))
            throw new PosterError(422, "用户和策略由商城确定");
        JsonNode brief = request.path("brief");
        if (!"market".equals(brief.path("shop_id").asText())) throw new PosterError(403, "店铺未授权");
        if (!"cover".equals(request.path("output").asText()) || request.hasNonNull("ip_id")
                || request.hasNonNull("product_image") || request.hasNonNull("product_images"))
            throw new PosterError(422, "试点仅支持商城原图封面，不支持个人 IP");
        String scene = brief.path("poster_type").asText() + ".cover";
        var policy = strategies.resolve(scene);
        String trace = UUID.randomUUID().toString().replace("-", "");
        var context = Map.of("owner", owner, "trace_id", trace, "scene", scene, "strategy_version", policy.strategy_version(),
                "common_version", policy.common_version(), "prompts", policy.prompts(), "digest", policy.digest());
        log.info("poster submit trace={} scene={} requestedVersion={}", trace, scene, policy.strategy_version());
        var result = queue != null ? queue.submit(owner,request,context,key,force) : agent.query(owner, "?force=" + force, Map.of("request", request, "context", context), key);
        log.info("poster accepted trace={} task={} boundVersion={}", trace, result.path("id").asText(),
                result.path("strategy_version").asInt());
        return ResponseEntity.accepted().body(Response.success(result));
    }

    @GetMapping
    public Response<JsonNode> recent() {
        if (queue != null) return Response.success(queue.recent(owner()));
        return Response.success(agent.query(owner(), "", null, null));
    }

    @GetMapping("/{id}")
    public Response<JsonNode> progress(@PathVariable String id) {
        if (queue != null) return Response.success(queue.get(owner(),task(id)));
        return Response.success(agent.query(owner(), "/" + task(id), null, null));
    }

    @PostMapping("/{id}/resume")
    public ResponseEntity<Response<JsonNode>> resume(@PathVariable String id) {
        if (queue != null) return ResponseEntity.accepted().body(Response.success(queue.resume(owner(),task(id))));
        return ResponseEntity.accepted().body(Response.success(
                agent.query(owner(), "/" + task(id) + "/resume", Map.of(), null)));
    }

    @GetMapping("/{id}/cover")
    public ResponseEntity<byte[]> cover(@PathVariable String id) {
        if (queue != null) return queue.cover(owner(),task(id));
        return agent.cover(owner(), task(id));
    }
}
