package com.qiujie.poster;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import java.util.regex.Pattern;

@Service
public class PosterStrategyService {
    static final Set<String> SCENES = Set.of("promotion.cover", "holiday.cover", "brand.cover",
            "launch.cover", "recommendation.cover");
    static final Set<String> COMMON = Set.of(
            "ip_requirement", "ip_visual", "ip_review", "selling_rule",
            "edit_scope", "worker_rules", "detail_skill", "shared-scene",
            "05-poster-banner", "image_base", "image_edit", "image_cover",
            "image_ip", "image_detail", "single_scene", "single_grid",
            "single_price", "single_uniform", "single_feature", "single_showcase",
            "single_snack", "single_base", "single_edit", "single_multi");
    static final Set<String> TOOLS = Set.of("ip_check", "eval_single", "eval_pair");
    static Set<String> keys(String scene) {
        return switch (scene) {
            case "common" -> COMMON;
            case "tools" -> TOOLS;
            default -> {
                if (!SCENES.contains(scene)) throw new PosterError(422, "未开放的海报场景");
                yield KEYS;
            }
        };
    }
    static final Set<String> KEYS = Set.of("planning", "product", "market", "copy", "visual",
            "art_review", "patch_review", "patch_copy", "patch_visual", "quality",
            "task_product", "task_market", "task_copy", "task_visual", "cover_skill");
    private static final Pattern VARIABLE = Pattern.compile("\\$\\{(poster_type|product_count)\\}");
    private final JdbcTemplate db;
    private final ObjectMapper mapper;

    public PosterStrategyService(JdbcTemplate db, ObjectMapper mapper) {
        this.db = db;
        this.mapper = mapper;
    }

    public record Policy(String scene, int version, long revision, int activeVersion,
                         Map<String, String> prompts, String digest) {}

    static String checksum(Map<String, String> prompts) {
        
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            for (var entry : new TreeMap<>(prompts).entrySet()) {
                String text = entry.getValue();
                if (text == null || text.isBlank() || text.codePointCount(0, text.length()) > 8000
                        || text.indexOf(0) >= 0 || VARIABLE.matcher(text).replaceAll("").contains("${")
                        || !StandardCharsets.UTF_8.newEncoder().canEncode(text)) {
                    throw new PosterError(422, "模板内容或变量无效 " + entry.getKey());
                }
                digest.update((entry.getKey() + "\0" + text + "\0").getBytes(StandardCharsets.UTF_8));
            }
            return HexFormat.of().formatHex(digest.digest());
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private static void validate(String scene, Map<String, String> prompts) {
        if (prompts == null || !keys(scene).equals(prompts.keySet()))
            throw new PosterError(422, "模板清单不完整");
        if ("tools".equals(scene) && prompts.values().stream().anyMatch(v -> v != null && v.contains("${")))
            throw new PosterError(422, "独立校验和评测没有活动变量");
    }

    public record Snapshot(String scene, int strategy_version, int common_version,
                           Map<String, String> prompts, String digest) {}

    @Transactional(readOnly = true, isolation = org.springframework.transaction.annotation.Isolation.REPEATABLE_READ)
    public Snapshot resolve(String scene) {
        if ("tools".equals(scene)) {
            Policy tools = get(scene, null);
            return new Snapshot(scene, tools.version(), 0, tools.prompts(), tools.digest());
        }
        if (!SCENES.contains(scene)) throw new PosterError(422, "未开放的海报场景");
        Policy activity = get(scene, null);
        Policy shared = get("common", null);
        var prompts = new TreeMap<>(activity.prompts());
        prompts.putAll(shared.prompts());
        return new Snapshot(scene, activity.version(), shared.version(), prompts, checksum(prompts));
    }

    public Policy get(String scene, Integer version) {
        keys(scene);
        var rows = db.query("""
                SELECT v.version, v.prompts_json, v.digest, a.revision, a.active_version
                FROM poster_scene_active a JOIN poster_strategy_version v ON v.scene=a.scene
                WHERE a.scene=? AND v.version=COALESCE(?,a.active_version)
                """, (rs, i) -> {
            try {
                Map<String, String> prompts = mapper.readValue(rs.getString(2), new TypeReference<>() {});
                validate(scene, prompts);
                if (!checksum(prompts).equals(rs.getString(3))) throw new PosterError(503, "策略摘要异常，暂停受理");
                return new Policy(scene, rs.getInt(1), rs.getLong(4), rs.getInt(5), prompts, rs.getString(3));
            } catch (JsonProcessingException e) {
                throw new PosterError(503, "策略内容无法读取");
            }
        }, scene, version);
        if (rows.isEmpty()) throw new PosterError(version == null ? 503 : 404, "场景尚未初始化或版本不存在");
        return rows.get(0);
    }

    // Serialize draft allocation per scene. Drafts never update the active pointer.
    @Transactional
    public Policy create(String scene, int baseVersion, Map<String, String> changes, long operator) {
        if (scene == null || baseVersion < 1 || changes == null || changes.isEmpty())
            throw new PosterError(422, "请指定场景、基础版本和要修改的模板");
        db.queryForList("SELECT scene FROM poster_scene_active WHERE scene=? FOR UPDATE", scene);
        var base = get(scene, baseVersion);
        var prompts = new TreeMap<>(base.prompts());
        prompts.putAll(changes);
        validate(scene, prompts);
        String digest = checksum(prompts);
        if (digest.equals(base.digest())) throw new PosterError(422, "模板没有变化");
        int version = db.queryForObject("SELECT MAX(version)+1 FROM poster_strategy_version WHERE scene=?",
                Integer.class, scene);
        try {
            db.update("""
                    INSERT INTO poster_strategy_version(scene,version,prompts_json,digest,created_by)
                    VALUES(?,?,?,?,?)
                    """, scene, version, mapper.writeValueAsString(prompts), digest, operator);
        } catch (JsonProcessingException e) {
            throw new PosterError(422, "模板无法序列化");
        }
        return get(scene, version);
    }

    @Transactional
    public Policy activate(String scene, int version, long revision) {
        Policy target = get(scene, version);
        if (db.update("""
                UPDATE poster_scene_active SET active_version=?, revision=revision+1
                WHERE scene=? AND revision=?
                """, version, scene, revision) != 1)
            throw new PosterError(409, "已有其他发布，请重新读取当前版本");
        return new Policy(scene, version, revision + 1, version, target.prompts(), target.digest());
    }
}
