package com.qiujie.poster;

import org.slf4j.*;
import org.springframework.amqp.core.*;
import org.springframework.amqp.rabbit.connection.*;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import jakarta.annotation.PreDestroy;

@Component
@ConditionalOnProperty(name="POSTER_QUEUE_ENABLED", havingValue="true")
public class PosterOutbox {
    private static final Logger log=LoggerFactory.getLogger(PosterOutbox.class);
    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final PosterLeaseService leases;
    private final RabbitTemplate rabbit;
    private final String queue;
    private final AtomicBoolean busy=new AtomicBoolean();
    private final ExecutorService sender=Executors.newSingleThreadExecutor();

    public PosterOutbox(JdbcTemplate db, PlatformTransactionManager manager, PosterLeaseService leases,
                        ConnectionFactory factory, @Value("${POSTER_QUEUE_NAME:mall.poster.v2}") String queue) {
        this.db=db;
        this.tx=new TransactionTemplate(manager);
        this.leases=leases;
        this.queue=queue;
        rabbit=new RabbitTemplate(factory);
        rabbit.setMandatory(true);
    }

    @Bean
    public Queue posterWorkQueue() {
        return QueueBuilder.durable(queue).build();
    }

    @Scheduled(fixedDelayString="${POSTER_POLL_MS:1000}")
    public void dispatch() {
        // Blocking publisher confirms must not occupy the Spring scheduler or the request thread.
        if (!busy.compareAndSet(false,true)) return;
        sender.submit(() -> {
            try {
                for (int i=0;i<32 && !Thread.currentThread().isInterrupted();i++)
                    if (!publishOne()) break;
            } catch (RuntimeException e) {
                log.error("海报消息补偿失败 {}",e.getClass().getSimpleName());
            } finally { busy.set(false); }
        });
    }

    @Scheduled(fixedDelay=5000)
    public void reap() { leases.recoverExpired(); }

    @PreDestroy
    public void close() { sender.shutdownNow(); }

    record Delivery(String task,int version,int attempts,int maxRetries) {}

    private Delivery reserve() {
        return tx.execute(s -> {
            List<Delivery> due=db.query("""
                    SELECT task_id,execution_version,attempts,max_retries FROM poster_task_outbox
                    WHERE status IN ('READY','RETRY','SENDING') AND next_retry_time<=NOW(3)
                    ORDER BY next_retry_time LIMIT 1 FOR UPDATE SKIP LOCKED
                    """,(rs,i)->new Delivery(rs.getString(1),rs.getInt(2),rs.getInt(3)+1,rs.getInt(4)));
            if (due.isEmpty()) return null;
            Delivery d=due.get(0);
            // If the publisher crashes before confirm, another instance can re-send after this deadline.
            db.update("""
                    UPDATE poster_task_outbox SET status='SENDING',attempts=?,next_retry_time=TIMESTAMPADD(SECOND,30,NOW(3))
                    WHERE task_id=? AND execution_version=?
                    """,d.attempts,d.task,d.version);
            return d;
        });
    }

    boolean publishOne() {
        Delivery d=reserve();
        if (d==null) return false;
        String error=null;
        if (d.attempts>d.maxRetries+1) error="PUBLISHER_EXPIRED";
        else try {
            String payload="{\"id\":\""+d.task+"\",\"version\":"+d.version+"}";
            Message message=MessageBuilder.withBody(payload.getBytes(StandardCharsets.UTF_8))
                    .setContentType(MessageProperties.CONTENT_TYPE_JSON)
                    .setDeliveryMode(MessageDeliveryMode.PERSISTENT).build();
            var confirm=new CorrelationData();
            rabbit.send("",queue,message,confirm);
            var ack=confirm.getFuture().get(5,TimeUnit.SECONDS);
            if (confirm.getReturned()!=null) error="UNROUTABLE";
            else if (!ack.isAck()) error="BROKER_NACK";
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            error="INTERRUPTED";
        } catch (Exception e) {
            error=e.getClass().getSimpleName();
        }
        record(d,error);
        return true;
    }

    static int backoff(int attempts) {
        return Math.min(600,10<<Math.min(attempts-1,6)) + ThreadLocalRandom.current().nextInt(5);
    }

    private void record(Delivery d,String error) {
        String status=error==null?"SENT":d.attempts>d.maxRetries?"DEAD":"RETRY";
        tx.executeWithoutResult(s -> {
            int n=db.update("""
                    UPDATE poster_task_outbox SET status=?,last_error=?,next_retry_time=TIMESTAMPADD(SECOND,?,NOW(3))
                    WHERE task_id=? AND execution_version=? AND status='SENDING' AND attempts=?
                    """,status,error,backoff(d.attempts),d.task,d.version,d.attempts);
            if (n==1 && status.equals("DEAD")) {
                db.update("""
                        UPDATE poster_task SET status='DEAD',stage='投递失败',error='消息投递次数已耗尽，请联系管理员'
                        WHERE id=? AND execution_version=? AND status='PENDING'
                        """,d.task,d.version);
                log.error("海报消息投递耗尽 task={} version={} cause={}",d.task,d.version,error);
            }
        });
    }
}
