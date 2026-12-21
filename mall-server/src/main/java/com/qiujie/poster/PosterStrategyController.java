package com.qiujie.poster;

import cn.dev33.satoken.annotation.SaCheckRole;
import cn.dev33.satoken.stp.StpUtil;
import com.qiujie.common.Response;
import com.qiujie.poster.PosterStrategyService.Policy;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@SaCheckRole("admin")
@RequestMapping("/admin/poster")
public class PosterStrategyController {
    private final PosterStrategyService strategies;

    public PosterStrategyController(PosterStrategyService strategies) {
        this.strategies = strategies;
    }

    public record Draft(String scene, int baseVersion, Map<String, String> changes) {}
    public record Publish(int version, long revision) {}

    @PostMapping("/tasks/{id}/redrive")
    public Response<Void> redrive(@PathVariable String id) {
        StpUtil.checkRole("admin");
        if (queue == null) throw new PosterError(404, "未启用海报队列");
        queue.redrive(id);
        return Response.success();
    }

    private PosterQueueService queue;

    @org.springframework.beans.factory.annotation.Autowired(required=false)
    void useQueue(PosterQueueService queue) { this.queue = queue; }

    @GetMapping("/scenes/{scene}")
    public Response<Policy> read(@PathVariable String scene, @RequestParam(required = false) Integer version) {
        StpUtil.checkRole("admin");
        return Response.success(strategies.get(scene, version));
    }

    @PostMapping("/strategies")
    public Response<Policy> create(@RequestBody Draft body) {
        StpUtil.checkRole("admin");
        return Response.success(strategies.create(body.scene(), body.baseVersion(), body.changes(),
                StpUtil.getLoginIdAsLong()));
    }

    @PutMapping("/scenes/{scene}/active")
    public Response<Policy> publish(@PathVariable String scene, @RequestBody Publish body) {
        StpUtil.checkRole("admin");
        return Response.success(strategies.activate(scene, body.version(), body.revision()));
    }
}
