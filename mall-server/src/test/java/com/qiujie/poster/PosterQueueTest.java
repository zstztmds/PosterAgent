package com.qiujie.poster;

import com.fasterxml.jackson.databind.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.amqp.rabbit.connection.CachingConnectionFactory;
import org.springframework.amqp.rabbit.core.RabbitAdmin;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.ImportAutoConfiguration;
import org.springframework.boot.autoconfigure.jackson.JacksonAutoConfiguration;
import org.springframework.boot.autoconfigure.http.HttpMessageConvertersAutoConfiguration;
import org.springframework.boot.autoconfigure.web.servlet.*;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.annotation.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.*;
import org.springframework.transaction.PlatformTransactionManager;

import java.io.File;
import java.util.*;
import java.util.concurrent.*;

import static org.junit.jupiter.api.Assertions.*;

class PosterQueueTest {
    private static final String QUEUE="poster.it";

    @Test
    void delayIsBounded() {
        for (int i=1;i<=5;i++) {
            int lower=10<<(i-1);
            int actual=PosterOutbox.backoff(i);
            assertTrue(actual>=lower && actual<=lower+4);
        }
    }

    @TestConfiguration
    @ImportAutoConfiguration({ServletWebServerFactoryAutoConfiguration.class,WebMvcAutoConfiguration.class,
            DispatcherServletAutoConfiguration.class,JacksonAutoConfiguration.class,HttpMessageConvertersAutoConfiguration.class})
    @Import({PosterWorkerController.class,PosterAdvice.class,PosterQueueService.class,PosterLeaseService.class,
            PosterAgentClient.class,PosterStrategyService.class,PosterOutbox.class})
    static class Isolated {
        @Bean JdbcTemplate jdbc() {
            return new JdbcTemplate(new DriverManagerDataSource("jdbc:mysql://127.0.0.1:"+
                    System.getenv("POSTER_IT_DB_PORT")+"/poster_it?allowPublicKeyRetrieval=true&useSSL=false",
                    "root",System.getenv("POSTER_IT_PASSWORD")));
        }
        @Bean PlatformTransactionManager transactionManager(JdbcTemplate jdbc) {
            return new DataSourceTransactionManager(Objects.requireNonNull(jdbc.getDataSource()));
        }
        @Bean CachingConnectionFactory amqp() {
            var factory=new CachingConnectionFactory("127.0.0.1",Integer.parseInt(System.getenv("POSTER_IT_MQ_PORT")));
            factory.setUsername("poster");
            factory.setPassword(System.getenv("POSTER_IT_PASSWORD"));
            factory.setPublisherConfirmType(CachingConnectionFactory.ConfirmType.CORRELATED);
            factory.setPublisherReturns(true);
            return factory;
        }
    }

    @Test
    @EnabledIfEnvironmentVariable(named="POSTER_QUEUE_IT",matches="1")
    void endToEnd() throws Exception {
        var application=new SpringApplication(Isolated.class);
        try (var spring=application.run("--spring.config.name=poster-it","--server.port=0","--server.address=127.0.0.1")) {
            var db=spring.getBean(JdbcTemplate.class);
            var outbox=spring.getBean(PosterOutbox.class);
            var tasks=spring.getBean(PosterQueueService.class);
            var leases=spring.getBean(PosterLeaseService.class);
            var rabbit=new RabbitAdmin(spring.getBean(CachingConnectionFactory.class));
            var mapper=new ObjectMapper();
            String owner="mall:123";
            var policy=spring.getBean(PosterStrategyService.class).resolve("holiday.cover");
            var context=Map.of("owner",owner,"trace_id","a".repeat(32),"scene",policy.scene(),
                    "prompts",policy.prompts(),"digest",policy.digest(),"strategy_version",policy.strategy_version(),"common_version",policy.common_version());
            JsonNode request=mapper.readTree("""
                    {"brief":{"shop_id":"market","poster_type":"holiday","holiday":"春节","product_ids":["50","51"]},
                     "output":"cover","preference":"拜年茶几上摆糖果"}
                    """);
            var pool=Executors.newFixedThreadPool(2);
            String id;
            try {
                var first=pool.submit(()->tasks.submit(owner,request,context,"a",false));
                var second=pool.submit(()->tasks.submit(owner,request,context,"b",false));
                id=first.get().get("id").asText();
                assertEquals(id,second.get().get("id").asText());
            } finally { pool.shutdownNow(); }
            assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM poster_task_outbox",Integer.class));
            assertEquals(409,assertThrows(PosterError.class,()->tasks.submit(owner,request,context,"b",true)).status);
            assertEquals(404,assertThrows(PosterError.class,()->tasks.get("mall:222",id)).status);
            // Real mandatory return for an undeclared queue must not be counted as success.
            assertTrue(outbox.publishOne());
            assertEquals("RETRY",db.queryForObject("SELECT status FROM poster_task_outbox",String.class));
            assertFalse(outbox.publishOne());
            db.update("UPDATE poster_task_outbox SET next_retry_time=NOW(3),max_retries=1");
            assertTrue(outbox.publishOne());
            assertEquals("DEAD",tasks.get(owner,id).path("status").asText());
            tasks.redrive(id);
            rabbit.declareQueue(outbox.posterWorkQueue());
            assertTrue(outbox.publishOne());
            assertEquals("SENT",db.queryForObject("SELECT status FROM poster_task_outbox WHERE execution_version=2",String.class));

            int port=((ServletWebServerApplicationContext)spring).getWebServer().getPort();
            var pb=new ProcessBuilder(System.getenv("POSTER_IT_PYTHON"),"tests/verify_queue.py","--crash-worker")
                    .directory(new File("../poster-demo")).inheritIO();
            pb.environment().put("POSTER_MALL_URL","http://127.0.0.1:"+port);
            var crashed=pb.start();
            try {
                assertTrue(crashed.waitFor(180,TimeUnit.SECONDS));
                assertEquals(73,crashed.exitValue());
            } finally { crashed.destroyForcibly().waitFor(); }
            var a=new PosterLeaseService.Run(id,2,db.queryForObject(
                    "SELECT worker_id FROM poster_task WHERE id=?",String.class,id));
            var b=new PosterLeaseService.Run(id,2,"workerB");
            assertFalse(mapper.valueToTree(leases.claim(b)).path("claimed").asBoolean());
            assertEquals(1,tasks.get(owner,id).path("completed").asInt());
            leases.heartbeat(a);
            leases.recoverExpired();
            assertEquals("RUNNING",tasks.get(owner,id).path("status").asText());
            db.update("UPDATE poster_task SET lease_until=NOW(3) WHERE id=?",id);
            leases.recoverExpired();
            assertEquals(409,assertThrows(PosterError.class,()->leases.save(a,"late",request)).status);
            assertEquals(409,assertThrows(PosterError.class,()->leases.heartbeat(a)).status);
            db.update("UPDATE poster_task_outbox SET next_retry_time=NOW(3) WHERE status='READY'");
            assertTrue(outbox.publishOne());
            pb.command(System.getenv("POSTER_IT_PYTHON"),"queue_worker.py");
            var worker=pb.start();
            try {
                for (int k=0;k<360 && worker.isAlive();k++) {
                    String state=tasks.get(owner,id).get("status").asText();
                    if (!Set.of("PENDING","RUNNING").contains(state)) break;
                    Thread.sleep(500);
                }
                var record=tasks.get(owner,id);
                assertEquals("SUCCEEDED",record.path("status").asText(),record.toString());
                assertEquals(204,tasks.cover(owner,id).getStatusCode().value());
                assertTrue(db.queryForObject("SELECT result_json FROM poster_task WHERE id=?",String.class,id)
                        .contains("拜年茶几上摆糖果"));
                assertNotEquals(a.worker(),db.queryForObject("SELECT worker_id FROM poster_task WHERE id=?",String.class,id));
                assertEquals(3,db.queryForObject("SELECT MAX(execution_version) FROM poster_checkpoint",Integer.class));
                assertEquals(2,db.queryForObject("SELECT execution_version FROM poster_checkpoint WHERE node='解析需求'",Integer.class));
            } finally { worker.destroyForcibly().waitFor(); }

            String transientId=tasks.submit(owner,request,context,"transient",true).get("id").asText();
            for (int i=1;i<=4;i++) {
                var run=new PosterLeaseService.Run(transientId,i,"limited");
                leases.claim(run);
                leases.start(run,"生图",true);
                leases.fail(run,"RATE_LIMIT");
            }
            assertEquals("FAILED",tasks.get(owner,transientId).get("status").asText());
            assertEquals(3,tasks.get(owner,transientId).get("retries").asInt());
            assertEquals("PENDING",tasks.resume(owner,transientId).get("status").asText());
            var finalRun=new PosterLeaseService.Run(transientId,5,"manual");
            leases.claim(finalRun);
            leases.start(finalRun,"生图",true);
            leases.fail(finalRun,"REJECTED");
            assertEquals("FAILED",tasks.get(owner,transientId).get("status").asText());

            String other=tasks.submit(owner,request,context,"force",true).get("id").asText();
            var uncertain=new PosterLeaseService.Run(other,1,"workerC");
            leases.claim(uncertain);
            leases.start(uncertain,"生图",true);
            db.update("UPDATE poster_task SET lease_until=NOW(3) WHERE id=?",other);
            leases.recoverExpired();
            assertEquals("UNKNOWN",tasks.get(owner,other).get("status").asText());
            assertEquals(other,tasks.submit(owner,request,context,"repeat",true).get("id").asText());
            assertThrows(PosterError.class,()->tasks.resume(owner,other));
            assertEquals(409,assertThrows(PosterError.class,()->leases.start(uncertain,"retry",true)).status);
        }
    }
}
