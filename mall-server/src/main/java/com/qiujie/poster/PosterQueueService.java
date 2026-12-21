package com.qiujie.poster;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;

@Service
@ConditionalOnProperty(name="POSTER_QUEUE_ENABLED", havingValue="true")
public class PosterQueueService {
    private static final String PUBLIC = """
            SELECT id, 'market' AS shop, 'create' AS kind, status, stage, error, completed,
              scene, trace_id, strategy_version, strategy_digest, effective_digest, skill_applied,
              execution_version, retries, DATE_FORMAT(updated_at,'%Y-%m-%d %H:%i:%s') AS updated_at,
              IF(status='SUCCEEDED',id,NULL) AS project_id, IF(status='SUCCEEDED',1,NULL) AS result_version
            FROM poster_task WHERE owner=?
            """;
    private final JdbcTemplate db;
    private final PosterAgentClient agent;
    private final TransactionTemplate tx;
    private final ObjectMapper json = new ObjectMapper().enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);

    public PosterQueueService(JdbcTemplate db, PosterAgentClient agent, PlatformTransactionManager manager) {
        this.db = db;
        this.agent = agent;
        tx = new TransactionTemplate(manager);
    }

    private static String hash(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private String replay(String owner, String path, String body) {
        var rows = db.queryForList("""
                SELECT id, JSON_UNQUOTE(JSON_EXTRACT(request_keys,?)) AS body FROM poster_task
                WHERE owner=? AND JSON_CONTAINS_PATH(request_keys,'one',?) LIMIT 1
                """,path,owner,path);
        if (rows.isEmpty()) return null;
        if (!body.equals(rows.get(0).get("body"))) throw new PosterError(409,"同一个幂等键不能用于不同的请求");
        return (String) rows.get(0).get("id");
    }

    public JsonNode submit(String owner, JsonNode request, Map<String,?> context, String key, boolean force) {
        String token = hash(key), path = "$.\"" + token + "\"";
        String body;
        try {
            body = hash(force + ":" + json.writeValueAsString(json.convertValue(request, Object.class)));
        } catch (JsonProcessingException ex) {
            throw new PosterError(422, "请求格式有误");
        }
        String existing = replay(owner,path,body);
        if (existing != null) return get(owner,existing);

        // Freeze the same catalogue facts, image bytes and model configuration as direct runs.
        // No network calls or generation while holding the user lock.
        JsonNode prepared = agent.query(owner,"/prepare",Map.of("request",request,"context",context),null);
        String input = prepared.path("input_digest").asText(), effective = prepared.path("effective_digest").asText();
        if (!prepared.path("snapshot").isObject() || !input.matches("[0-9a-f]{64}") || !effective.matches("[0-9a-f]{64}"))
            throw new PosterError(502,"无法准备商品快照");
        String fingerprint = hash(input + effective);
        ObjectNode payload = json.createObjectNode();
        payload.set("snapshot",prepared.get("snapshot"));
        payload.set("context",json.valueToTree(context));
        String frozen = payload.toString();
        if (frozen.getBytes(StandardCharsets.UTF_8).length > 32 * 1024 * 1024)
            throw new PosterError(413,"选品素材过大，请减少商品数量");

        String id = tx.execute(s -> {
            // Serialize matching and binding aliases only within this authenticated account.
            if (db.queryForList("SELECT id FROM sys_user WHERE id=? FOR UPDATE",Long.parseLong(owner.substring(5))).isEmpty())
                throw new PosterError(403,"商城账号不存在");
            String replayed = replay(owner,path,body);
            if (replayed != null) return replayed;
            var matches = db.queryForList("""
                    SELECT id FROM poster_task WHERE owner=? AND input_digest=? AND
                    (status='UNKNOWN' OR (status IN ('RUNNING','PENDING') AND (? OR fingerprint=?))
                     OR (NOT ? AND fingerprint=?))
                    ORDER BY (status='UNKNOWN') DESC,(status IN ('PENDING','RUNNING')) DESC,created_at DESC LIMIT 1
                    """,String.class,owner,input,force,fingerprint,force,fingerprint);
            if (!matches.isEmpty()) {
                String match = matches.get(0);
                db.update("UPDATE poster_task SET request_keys=JSON_SET(request_keys,?,?) WHERE id=?",path,body,match);
                return match;
            }
            String task = UUID.randomUUID().toString().replace("-","");
            db.update("""
                    INSERT INTO poster_task(id,owner,scene,strategy_version,trace_id,skill_applied,
                      strategy_digest,effective_digest,input_digest,fingerprint,request_keys,payload,status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,JSON_OBJECT(?,?),?,'PENDING')
                    """,task,owner,context.get("scene"),context.get("strategy_version"),context.get("trace_id"),
                    prepared.path("skill_applied").asBoolean(),context.get("digest"),effective,input,fingerprint,token,body,frozen);
            schedule(db,task,1,0);
            return task;
        });
        return get(owner,id);
    }

    static void schedule(JdbcTemplate db,String id,int version,int delaySeconds) {
        db.update("""
                INSERT INTO poster_task_outbox(task_id,execution_version,next_retry_time)
                VALUES(?,?,TIMESTAMPADD(SECOND,?,NOW(3)))
                """,id,version,delaySeconds);
    }

    public JsonNode get(String owner,String id) {
        var rows = db.queryForList(PUBLIC+" AND id=?",owner,id);
        if (rows.isEmpty()) throw new PosterError(404,"未找到任务");
        return json.valueToTree(rows.get(0));
    }

    public JsonNode recent(String owner) {
        return json.valueToTree(db.queryForList(PUBLIC+" ORDER BY created_at DESC LIMIT 30",owner));
    }

    public ResponseEntity<byte[]> cover(String owner,String id) {
        var rows = db.queryForList("SELECT status,cover_mime,cover FROM poster_task WHERE owner=? AND id=?",owner,id);
        if (rows.isEmpty()) throw new PosterError(404,"未找到任务");
        var row = rows.get(0);
        if (!"SUCCEEDED".equals(row.get("status"))) throw new PosterError(409,"封面尚未生成");
        if (row.get("cover")==null) return ResponseEntity.noContent().build();
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .contentType(MediaType.parseMediaType((String)row.get("cover_mime"))).body((byte[])row.get("cover"));
    }

    public JsonNode resume(String owner,String id) {
        get(owner,id);
        retry(id,owner,"FAILED");
        return get(owner,id);
    }

    public void redrive(String id) {
        retry(id,null,"DEAD");
    }

    private void retry(String id,String owner,String status) {
        tx.executeWithoutResult(s -> {
            int changed = db.update("""
                    UPDATE poster_task SET status='PENDING',stage='等待续跑',error=NULL,retries=0,
                        execution_version=execution_version+1,worker_id=NULL,lease_until=NULL
                    WHERE id=? AND status=? AND inflight=0 AND (? IS NULL OR owner=?)
                    """,id,status,owner,owner);
            if (changed!=1) throw new PosterError(409,"仅能重投对应的失败任务，结果未知时请先核实计费");
            schedule(db,id,db.queryForObject("SELECT execution_version FROM poster_task WHERE id=?",Integer.class,id),0);
        });
    }
}
