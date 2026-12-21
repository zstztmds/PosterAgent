package com.qiujie.poster;

import cn.dev33.satoken.stp.StpUtil;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.*;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mockStatic;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class PosterStrategyTest {
    private final ObjectMapper json = new ObjectMapper();
    private PosterStrategyService policies;
    private TransactionTemplate tx;
    private JdbcTemplate db;

    @BeforeEach
    void init() throws Exception {
        var data = new DriverManagerDataSource("jdbc:h2:mem:" + UUID.randomUUID() + ";MODE=MySQL;DB_CLOSE_DELAY=-1");
        tx = new TransactionTemplate(new DataSourceTransactionManager(data));
        db = new JdbcTemplate(data);
        policies = new PosterStrategyService(db, json);
        db.execute("CREATE TABLE poster_strategy_version(scene VARCHAR,version INT,prompts_json TEXT," +
                "digest VARCHAR,created_by BIGINT, PRIMARY KEY(scene,version))");
        db.execute("CREATE TABLE poster_scene_active(scene VARCHAR PRIMARY KEY,active_version INT,revision BIGINT)");
        var scenes = new HashSet<>(PosterStrategyService.SCENES);
        scenes.addAll(List.of("common","tools"));
        for (String scene : scenes) {
            Map<String,String> prompts = new HashMap<>();
            PosterStrategyService.keys(scene).forEach(k -> prompts.put(k, k + " v1"));
            db.update("INSERT INTO poster_strategy_version VALUES(?,1,?,?,0)",scene,
                    json.writeValueAsString(prompts),PosterStrategyService.checksum(prompts));
            db.update("INSERT INTO poster_scene_active VALUES(?,1,1)",scene);
        }
    }

    @Test
    void sharedRulesArePublishedAtomicallyAndOnlyReadWithServiceCredentials() throws Exception {
        var before = policies.resolve("brand.cover");
        policies.create("common",1,Map.of("ip_requirement","清晰露脸"),123);
        assertEquals(before, policies.resolve("brand.cover"));
        policies.activate("common",2,1);
        for (String scene : PosterStrategyService.SCENES) {
            var current = policies.resolve(scene);
            assertEquals("清晰露脸", current.prompts().get("ip_requirement"));
            assertEquals(2, current.common_version());
            assertNotEquals(before.digest(), current.digest());
        }
        assertThrows(PosterError.class, () -> policies.create("tools",1,Map.of("ip_check","${poster_type}"),123));
        assertThrows(PosterError.class, () -> policies.create("common",1,Map.of("visual","new"),123));
        var api = new PosterPolicyController(policies, "t".repeat(32));
        assertThrows(PosterError.class, () -> api.resolve("tools",""));
        assertEquals(3, api.resolve("tools","t".repeat(32)).getBody().prompts().size());
    }

    @Test
    void draftPublishAndRollback() {
        String scene = "holiday.cover";
        var draft = tx.execute(s -> policies.create(scene, 1, Map.of("copy","促销 ${product_count} 款"), 2));
        assertEquals(2, draft.version());
        assertEquals(1, policies.get(scene,null).version());
        assertEquals("visual v1", draft.prompts().get("visual"));
        assertEquals(2, policies.activate(scene, 2, 1).revision());
        assertEquals(409, assertThrows(PosterError.class, () -> policies.activate(scene, 1, 1)).status);
        assertEquals(2, policies.get(scene,null).version());
        assertEquals(1, policies.get("promotion.cover",null).version());
        policies.activate(scene, 1, 2);
        assertEquals(1, policies.get(scene,null).version());
        for (var patch : List.of(Map.of("unknown","x"), Map.of("visual","${invalid}"), Map.of("cover_skill"," "))) {
            assertEquals(422, assertThrows(PosterError.class, () -> policies.create(scene, 1, patch, 2)).status);
        }
    }

    @Test
    void onlyOnePublisherWins() throws Exception {
        String scene = "holiday.cover";
        policies.create(scene,1,Map.of("visual","v2"),2);
        var pool = Executors.newFixedThreadPool(2);
        Callable<Integer> publish = () -> {
            try {
                tx.execute(s -> policies.activate(scene,2,1));
                return 200;
            } catch (PosterError e) {
                return e.status;
            }
        };
        try {
            var results = pool.invokeAll(List.of(publish,publish));
            assertEquals(Set.of(200,409),Set.of(results.get(0).get(),results.get(1).get()));
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void noDefaultShopAccess() throws Exception {
        var mvc = MockMvcBuilders.standaloneSetup(new PosterTaskController(policies,
                new PosterAgentClient(json,"http://127.0.0.1:1",""),""))
                .setControllerAdvice(new PosterAdvice()).build();
        try (var auth = mockStatic(StpUtil.class)) {
            auth.when(StpUtil::getLoginIdAsString).thenReturn("123");
            mvc.perform(get("/portal/poster/tasks")).andExpect(status().isForbidden());
        }
    }

    // Explicit opt-in only. Target must be an isolated local, trace-only Python runner.
    @Test
    @EnabledIfEnvironmentVariable(named="POSTER_SMOKE_SEED",matches=".+")
    void submitToPython() throws Exception {
        String seed = Files.readString(Path.of(System.getenv("POSTER_SMOKE_SEED"))).strip();
        Map<String,String> prompts = json.readValue(seed, new TypeReference<>() {});
        db.update("UPDATE poster_strategy_version SET prompts_json=?, digest=? WHERE scene LIKE '%.cover'", seed, PosterStrategyService.checksum(prompts));
        var client = new PosterAgentClient(json,"http://127.0.0.1:18821",System.getenv("POSTER_SERVICE_TOKEN"));
        var mvc = MockMvcBuilders.standaloneSetup(new PosterTaskController(policies,client,"123,456"))
                .setControllerAdvice(new PosterAdvice()).build();
        String path = "/portal/poster/tasks";
        String input = """
                {"brief":{"shop_id":"market","poster_type":"holiday","holiday":"春节",
                 "product_ids":["50","51","52","53"]},"output":"cover","preference":"拜年，茶几上摆一盘零食"}
                """;
        try (var auth = mockStatic(StpUtil.class)) {
            auth.when(StpUtil::getLoginIdAsString).thenReturn("123");
            for (int version : List.of(1,2,1)) {
                String key = "demo" + version;
                var task = mvc.perform(post(path).header("Idempotency-Key",key)
                                .contentType("application/json").content(input))
                        .andExpect(status().isAccepted()).andExpect(jsonPath("$.data.strategy_version").value(version))
                        .andReturn().getResponse();
                String id = json.readTree(task.getContentAsByteArray()).at("/data/id").asText();
                for (int i=0;i<80;i++) {
                    var state = client.query("mall:123","/"+id,null,null).path("status").asText();
                    if (state.equals("SUCCEEDED")) break;
                    Thread.sleep(150);
                }
                mvc.perform(get(path+"/"+id+"/cover")).andExpect(status().isNoContent());
                if (version==1 && policies.get("holiday.cover",null).version()==1) {
                    policies.create("holiday.cover",1,Map.of("cover_skill","按 ${poster_type} 设计春节动作构图"),123);
                    policies.activate("holiday.cover",2,1);
                }
                auth.when(StpUtil::getLoginIdAsString).thenReturn("456");
                mvc.perform(get(path+"/"+id)).andExpect(status().isNotFound());
                auth.when(StpUtil::getLoginIdAsString).thenReturn("123");
            }
            mvc.perform(get(path)).andExpect(jsonPath("$.data.length()").value(2));
            String promotion = """
                    {"brief":{"shop_id":"market","poster_type":"promotion","campaign_ids":["112","113","114","115"]},
                     "output":"cover","preference":"周五追剧，热闹一点，别排成商品清单"}
                    """;
            mvc.perform(post(path).header("Idempotency-Key","promo")
                    .contentType("application/json").content(promotion))
                    .andExpect(status().isAccepted()).andExpect(jsonPath("$.data.strategy_version").value(1))
                    .andExpect(jsonPath("$.data.scene").value("promotion.cover"));
            policies.activate("holiday.cover",1,2);
            mvc.perform(post(path+"?force=true").header("Idempotency-Key","rollback")
                    .contentType("application/json").content(input))
                    .andExpect(status().isAccepted()).andExpect(jsonPath("$.data.strategy_version").value(1));
            for (int i=0;i<100;i++) {
                var list = client.query("mall:123","",null,null);
                if (list.size()==4 && list.findValuesAsText("status").stream().allMatch("SUCCEEDED"::equals)) return;
                Thread.sleep(150);
            }
            fail("Both scenes and the forced rollback must complete");
        }
    }
}
