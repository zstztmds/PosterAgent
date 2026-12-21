package com.qiujie.poster;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import java.util.*;
import java.util.concurrent.ThreadLocalRandom;

@Service
@ConditionalOnProperty(name="POSTER_QUEUE_ENABLED", havingValue="true")
public class PosterLeaseService {
    private static final String ACTIVE = """
             WHERE id=? AND execution_version=? AND worker_id=? AND status='RUNNING' AND lease_until>NOW(3)
            """;
    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final ObjectMapper json = new ObjectMapper();
    private final int lease;
    private final int maxRetries;

    public PosterLeaseService(JdbcTemplate db, PlatformTransactionManager manager,
            @Value("${POSTER_LEASE_SECONDS:60}") int lease, @Value("${POSTER_TASK_RETRIES:3}") int maxRetries) {
        this.db=db;
        this.tx=new TransactionTemplate(manager);
        if (lease<15 || maxRetries<0 || maxRetries>10) throw new IllegalArgumentException("海报租约或重试配置无效");
        this.lease=lease;
        this.maxRetries=maxRetries;
    }

    public record Run(String id,int version,String worker) {
        public Run {
            if (id==null || !id.matches("[a-f0-9]{32}") || version<1 || worker==null || !worker.matches("[A-Za-z0-9_.:-]{1,96}"))
                throw new PosterError(422,"执行标识无效");
        }
    }

    private JsonNode parse(String raw) {
        try { return json.readTree(raw); }
        catch (JsonProcessingException e) { throw new PosterError(500,"任务快照异常"); }
    }

    private void check(int n) {
        if (n!=1) throw new PosterError(409,"执行权已失效");
    }

    public Object claim(Run run) {
        return tx.execute(s -> {
            int n=db.update("""
                    UPDATE poster_task SET status='RUNNING',stage='恢复检查点',worker_id=?,
                      lease_until=TIMESTAMPADD(SECOND,?,NOW(3))
                    WHERE id=? AND execution_version=? AND status='PENDING'
                    """,run.worker,lease,run.id,run.version);
            if (n==0) return Map.of("claimed",false);
            var result=json.createObjectNode();
            result.put("claimed",true).put("lease",lease);
            var row=db.queryForMap("SELECT payload,input_digest,effective_digest,owner FROM poster_task WHERE id=?",run.id);
            result.set("payload",parse((String)row.get("payload")));
            for (String field : List.of("input_digest","effective_digest","owner")) result.put(field,row.get(field).toString());
            var saved=result.putObject("checkpoints");
            db.query("SELECT node,output FROM poster_checkpoint WHERE task_id=?",rs -> {
                saved.set(rs.getString(1),parse(rs.getString(2)));
            },run.id);
            return result;
        });
    }

    public void heartbeat(Run r) {
        check(db.update("UPDATE poster_task SET lease_until=TIMESTAMPADD(SECOND,?,NOW(3))"+ACTIVE,
                lease,r.id,r.version,r.worker));
    }

    public void start(Run r,String node,boolean paid) {
        check(db.update("UPDATE poster_task SET stage=?,inflight=?"+ACTIVE+" AND inflight=0",
                node,paid,r.id,r.version,r.worker));
    }

    public void save(Run r,String node,JsonNode output) {
        tx.executeWithoutResult(s -> {
            // Only the checkpoint of the recorded paid step may clear the uncertain-call marker.
            check(db.update("UPDATE poster_task SET completed=completed+1,inflight=0"+ACTIVE+
                    " AND (inflight=0 OR stage=?)",r.id,r.version,r.worker,node));
            db.update("INSERT INTO poster_checkpoint(task_id,node,execution_version,output) VALUES(?,?,?,?)",
                    r.id,node,r.version,output.toString());
        });
    }

    public void complete(Run r,JsonNode result) {
        String mime=null;
        byte[] bytes=null;
        String image=result.path("image").asText();
        if (!image.startsWith("mock://")) {
            int comma=image.indexOf(',');
            if (comma<0 || !image.substring(0,comma).matches("data:image/(png|jpeg|webp);base64"))
                throw new PosterError(422,"封面格式无效");
            mime=image.substring(5,comma-7);
            bytes=Base64.getDecoder().decode(image.substring(comma+1));
            if (bytes.length==0 || bytes.length>12_000_000) throw new PosterError(422,"封面大小无效");
        }
        if (!result.path("spec").isObject() || !result.path("trace").isArray()) throw new PosterError(422,"作品数据缺失");
        ((com.fasterxml.jackson.databind.node.ObjectNode)result).remove("image");
        check(db.update("""
                UPDATE poster_task SET result_json=?,cover_mime=?,cover=?,status='SUCCEEDED',
                  stage='已完成',lease_until=NULL,error=NULL
                """+ACTIVE+" AND inflight=0",result.toString(),mime,bytes,r.id,r.version,r.worker));
    }

    public void fail(Run r,String code) {
        tx.executeWithoutResult(s -> {
            var rows=db.queryForList("SELECT retries,inflight FROM poster_task"+ACTIVE+" FOR UPDATE",r.id,r.version,r.worker);
            if (rows.isEmpty()) throw new PosterError(409,"执行权已失效");
            transition(r.id,r.version,rows.get(0),code);
        });
    }

    public void recoverExpired() {
        for (String id : db.queryForList("""
                SELECT id FROM poster_task WHERE status='RUNNING' AND lease_until<=NOW(3)
                ORDER BY lease_until LIMIT 50
                """,String.class)) {
            tx.executeWithoutResult(s -> {
                var rows=db.queryForList("""
                        SELECT retries,inflight,execution_version FROM poster_task
                        WHERE id=? AND status='RUNNING' AND lease_until<=NOW(3) FOR UPDATE SKIP LOCKED
                        """,id);
                if (!rows.isEmpty()) transition(id,((Number)rows.get(0).get("execution_version")).intValue(),rows.get(0),"EXPIRED");
            });
        }
    }

    // Caller holds the task row lock. Old messages can never claim a later execution_version.
    private void transition(String id,int version,Map<String,Object> row,String code) {
        int retries=((Number)row.get("retries")).intValue();
        boolean paid=Boolean.TRUE.equals(row.get("inflight")) || "1".equals(String.valueOf(row.get("inflight")));
        boolean unknown=paid && !Set.of("REJECTED","RATE_LIMIT").contains(code);
        boolean transientError=Set.of("EXPIRED","TEMPORARY","RATE_LIMIT").contains(code);
        if (!unknown && transientError && retries<maxRetries) {
            db.update("""
                    UPDATE poster_task SET status='PENDING',stage='等待自动续跑',error=NULL,
                     worker_id=NULL,lease_until=NULL,inflight=0,execution_version=execution_version+1,retries=retries+1
                    WHERE id=?
                    """,id);
            int delay=Math.min(300,5<<retries) + ThreadLocalRandom.current().nextInt(5);
            PosterQueueService.schedule(db,id,version+1,delay);
            return;
        }
        String message = unknown ? "生图已发起但结果未知，停止重试，请核实计费。" : switch (code) {
            case "CONFIG" -> "Worker 模型配置或策略与任务不一致";
            case "REJECTED" -> "模型拒绝请求，请检查参数、密钥或余额";
            case "INVALID" -> "输入或设计校验未通过，请检查商品和需求";
            default -> transientError ? "自动重试已达上限，请检查服务后续跑" : "执行失败，请核对运行日志";
        };
        db.update("UPDATE poster_task SET status=?,stage=?,error=?,lease_until=NULL,inflight=? WHERE id=?",
                unknown?"UNKNOWN":"FAILED",unknown?"结果待确认":"已暂停",message,unknown,id);
    }
}
