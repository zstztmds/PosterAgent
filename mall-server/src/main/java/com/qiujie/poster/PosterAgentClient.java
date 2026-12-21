package com.qiujie.poster;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.*;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import java.net.http.HttpClient;
import java.time.Duration;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import java.io.IOException;

@Component
public class PosterAgentClient {
    private final RestClient client;
    private final ObjectMapper json;
    private final String secret;

    public PosterAgentClient(ObjectMapper json,
                             @Value("${POSTER_AGENT_URL:http://127.0.0.1:8821}") String url,
                             @Value("${POSTER_SERVICE_TOKEN:}") String secret) {
        this.json = json;
        this.secret = secret;
        // Uvicorn does not accept cleartext HTTP/2 upgrade requests with a streaming body.
        var transport = new JdkClientHttpRequestFactory(HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(Duration.ofSeconds(3)).followRedirects(HttpClient.Redirect.NEVER).build());
        transport.setReadTimeout(Duration.ofSeconds(25));
        this.client = RestClient.builder().baseUrl(url.replaceAll("/+$", "") + "/internal/poster/tasks")
                .requestFactory(transport).build();
    }

    private ResponseEntity<byte[]> send(String owner, String path, Object body, String key) {
        if (secret.length() < 32) throw new PosterError(503, "商城海报服务尚未配置");
        try {
            var call = client.method(body == null ? HttpMethod.GET : HttpMethod.POST).uri(path)
                    .header("X-Poster-Token", secret).header("X-Poster-Owner", owner);
            if (key != null) call.header("Idempotency-Key", key);
            if (body != null) call.contentType(MediaType.APPLICATION_JSON).body(body);
            return call.retrieve().onStatus(code -> !code.is2xxSuccessful(), (req, res) -> {
                int status = res.getStatusCode().value();
                if (status == 404) throw new PosterError(404, "未找到该任务或封面");
                if (status == 409) throw new PosterError(409, "幂等键冲突或任务暂不可续跑");
                if (status == 422) throw new PosterError(422, "请检查选品、活动有效期和封面参数");
                throw new PosterError(502, "海报服务异常，请保留原提交记录");
            }).toEntity(byte[].class);
        } catch (RestClientException e) {
            throw new PosterError(504, body == null ? "暂时无法读取任务" : "受理结果待确认，请使用原幂等键重试");
        }
    }

    JsonNode query(String owner, String path, Object body, String key) {
        byte[] data = send(owner, path, body, key).getBody();
        try {
            if (data != null) {
                JsonNode node = json.readTree(data);
                if (node != null && (node.isObject() || node.isArray())) return node;
            }
        } catch (IOException ignored) {
            // Do not expose upstream responses or the strategy payload to the caller.
        }
        throw new PosterError(502, "未收到有效的任务记录");
    }

    ResponseEntity<byte[]> cover(String owner, String id) {
        var result = send(owner, "/" + id + "/cover", null, null);
        if (result.getStatusCode().value() == 204) return ResponseEntity.noContent().build();
        MediaType type = result.getHeaders().getContentType();
        if (type == null || !("image".equals(type.getType()) &&
                java.util.Set.of("png", "jpeg", "webp").contains(type.getSubtype())))
            throw new PosterError(502, "无法读取封面");
        return ResponseEntity.ok().contentType(type).cacheControl(CacheControl.noStore()).body(result.getBody());
    }
}
