import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * LoadGen —— 压测小工具（D-54 / T-24）。
 *
 * 单文件、零外部依赖（JDK 17 java.net.http.HttpClient），可直接 `java 05_代码/loadgen/LoadGen.java --scenario s1 ...` 运行。
 * 场景：
 *   s1 单分片点查：POST /api/sql/execute  SELECT ... FROM t_order WHERE user_id = ? LIMIT 5
 *   s2 跨片聚合：  POST /api/sql/execute  SELECT COUNT(*) FROM t_order
 *   s3 写 + 影子同步：POST /api/sql/execute  INSERT INTO t_order(order_no,event_id,user_id,amount,status,sku,qty) VALUES (?,?,?,?,?,?,?)
 * 说明：
 *   - 本工具不读 .env；token 通过 --token 传入，或由 --token-url(/api/auth/token) + --secret 自动签发（admin）。
 *   - 统计口径：warmup 秒后开始计入；延迟为单请求耗时（ms）；错误 = HTTP 非 200 或响应 code != "0" 或 429。
 *   - 令牌桶限流（20 cap / 10/s per operator）：默认用 1 个 operator，高并发下 429 会被计入 rateLimited（不是 error）；
 *     若要压「不限流」口径，请用多个 operator（--operators N）或自行评估。
 */
public class LoadGen {

    static final Pattern TRACE = Pattern.compile("\"traceId\"\\s*:\\s*\"([^\"]*)\"");

    public static void main(String[] args) throws Exception {
        String scenario = getArg(args, "--scenario", "s1");
        int concurrency = Integer.parseInt(getArg(args, "--concurrency", "50"));
        if (concurrency < 1) concurrency = 1;
        if (concurrency > 200) concurrency = 200;
        int durationSec = Integer.parseInt(getArg(args, "--duration", "60"));
        if (durationSec < 1) durationSec = 1;
        int warmupSec = Integer.parseInt(getArg(args, "--warmup", "10"));
        if (warmupSec < 0) warmupSec = 0;
        String baseUrl = getArg(args, "--base-url", "http://127.0.0.1:8099");
        String token = getArg(args, "--token", "");
        String secret = getArg(args, "--secret", System.getenv("DBAM_TOKEN_SECRET") == null ? "" : System.getenv("DBAM_TOKEN_SECRET"));
        String out = getArg(args, "--out", "");
        String role = getArg(args, "--role", "write");

        HttpClient client = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(3))
                .version(HttpClient.Version.HTTP_1_1)
                .build();

        if (token.isEmpty()) {
            if (secret.isEmpty()) {
                System.err.println("ERROR: 需要 --token 或 --secret（或环境变量 DBAM_TOKEN_SECRET）");
                System.exit(2);
            }
            token = issueToken(client, baseUrl, role, secret);
        }

        // 探活：服务未起直接给出明确错误
        try {
            HttpResponse<String> h = client.send(HttpRequest.newBuilder(URI.create(baseUrl + "/api/health"))
                    .timeout(Duration.ofSeconds(3)).GET().build(), HttpResponse.BodyHandlers.ofString());
            if (h.statusCode() != 200) {
                System.err.println("WARN: /api/health 返回 HTTP " + h.statusCode() + "，继续压测（错误率可能 100%）");
            }
        } catch (Exception e) {
            System.err.println("ERROR: 服务不可达 " + baseUrl + " → " + e.getMessage() + "（请先 devctl.py up）");
            System.exit(1);
        }

        final String tok = token;
        final String sql;
        final boolean write;
        switch (scenario) {
            case "s1" -> sql = "SELECT id, order_no, amount FROM t_order WHERE user_id = ? LIMIT 5";
            case "s2" -> sql = "SELECT COUNT(*) AS c FROM t_order";
            case "s3" -> sql = "INSERT INTO t_order(order_no, event_id, user_id, amount, status, sku, qty) VALUES (?, ?, ?, ?, ?, ?, ?)";
            default -> {
                System.err.println("ERROR: --scenario 只能是 s1|s2|s3");
                System.exit(2);
                return;
            }
        }
        write = "s3".equals(scenario);
        final String path = baseUrl + "/api/sql/execute";

        ExecutorService pool = Executors.newFixedThreadPool(concurrency);
        CountDownLatch ready = new CountDownLatch(concurrency);
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch done = new CountDownLatch(concurrency);
        long startNanos = System.nanoTime();
        long warmupNanos = TimeUnit.SECONDS.toNanos(warmupSec);
        long endNanos = startNanos + TimeUnit.SECONDS.toNanos(durationSec + warmupSec);

        List<List<Long>> latenciesPerThread = Collections.synchronizedList(new ArrayList<>());
        AtomicLong ok = new AtomicLong();
        AtomicLong errors = new AtomicLong();
        AtomicLong rateLimited = new AtomicLong();
        AtomicLong denied = new AtomicLong();
        AtomicLong total = new AtomicLong();

        for (int t = 0; t < concurrency; t++) {
            final int tid = t;
            pool.submit(() -> {
                List<Long> lats = new ArrayList<>(4096);
                latenciesPerThread.add(lats);
                ready.countDown();
                try { start.await(); } catch (InterruptedException ignored) {}
                long seq = 0;
                try {
                    while (System.nanoTime() < endNanos) {
                        seq++;
                        String body = buildBody(scenario, sql, write, tid, seq);
                        HttpRequest req = HttpRequest.newBuilder(URI.create(path))
                                .timeout(Duration.ofSeconds(5))
                                .header("Content-Type", "application/json")
                                .header("Authorization", "Bearer " + tok)
                                .POST(HttpRequest.BodyPublishers.ofString(body, StandardCharsets.UTF_8))
                                .build();
                        long t0 = System.nanoTime();
                        int status = -1;
                        String resp = "";
                        try {
                            HttpResponse<String> r = client.send(req, HttpResponse.BodyHandlers.ofString());
                            status = r.statusCode();
                            resp = r.body() == null ? "" : r.body();
                        } catch (Exception e) {
                            status = -1;
                        }
                        long costMs = (System.nanoTime() - t0) / 1_000_000L;
                        boolean counting = System.nanoTime() >= startNanos + warmupNanos;
                        total.incrementAndGet();
                        if (counting) {
                            lats.add(costMs);
                            if (status == 429 || resp.contains("RATE_429")) {
                                rateLimited.incrementAndGet();
                            } else if (status == 200 && (resp.contains("\"code\":\"0\"") || resp.contains("\"code\": \"0\""))) {
                                ok.incrementAndGet();
                            } else if (status == 403) {
                                denied.incrementAndGet();
                                errors.incrementAndGet();
                            } else {
                                errors.incrementAndGet();
                            }
                        }
                    }
                } finally {
                    done.countDown();
                }
            });
        }
        ready.await();
        start.countDown();
        done.await(durationSec + warmupSec + 30L, TimeUnit.SECONDS);
        pool.shutdownNow();
        long elapsedMs = (System.nanoTime() - startNanos) / 1_000_000L;

        List<Long> all = new ArrayList<>();
        synchronized (latenciesPerThread) {
            for (List<Long> l : latenciesPerThread) all.addAll(l);
        }
        Collections.sort(all);
        long measuredSec = Math.max(1, durationSec);
        double qps = ok.get() / (double) measuredSec;
        long p50 = pct(all, 50), p95 = pct(all, 95), p99 = pct(all, 99);
        double errRate = total.get() == 0 ? 0 : errors.get() / (double) total.get();
        double rlRate = total.get() == 0 ? 0 : rateLimited.get() / (double) total.get();

        String json = String.format(Locale.ROOT,
                "{%n  \"scenario\": \"%s\",%n  \"concurrency\": %d,%n  \"durationSec\": %d,%n  \"warmupSec\": %d,%n"
                        + "  \"requests\": %d,%n  \"ok\": %d,%n  \"errors\": %d,%n  \"rateLimited\": %d,%n  \"denied\": %d,%n"
                        + "  \"qps\": %.2f,%n  \"errorRate\": %.4f,%n  \"rateLimitedRate\": %.4f,%n"
                        + "  \"p50Ms\": %d,%n  \"p95Ms\": %d,%n  \"p99Ms\": %d,%n  \"maxMs\": %d,%n  \"elapsedMs\": %d%n}",
                scenario, concurrency, durationSec, warmupSec, total.get(), ok.get(), errors.get(), rateLimited.get(),
                denied.get(), qps, errRate, rlRate, p50, p95, p99, all.isEmpty() ? 0 : all.get(all.size() - 1), elapsedMs);
        System.out.println(json);
        if (!out.isEmpty()) {
            Path p = Path.of(out);
            if (p.getParent() != null) Files.createDirectories(p.getParent());
            Files.writeString(p, json, StandardCharsets.UTF_8);
        }
        System.exit(ok.get() > 0 ? 0 : 1);
    }

    static String buildBody(String scenario, String sql, boolean write, int thread, long seq) {
        StringBuilder sb = new StringBuilder(256);
        sb.append("{\"sql\":\"").append(sql.replace("\"", "\\\"")).append("\",\"timeoutMs\":3000,\"maxRows\":1,\"params\":[");
        if ("s1".equals(scenario)) {
            // init_db 种子：uid = shard + 4*(1000+i)，i∈[0,249]；覆盖 4 片
            long r = ThreadLocalRandom.current().nextLong(250);
            int shard = (int) (r % 4);
            long uid = shard + 4L * (1000L + r);
            sb.append(uid);
        } else if (write) {
            long uniq = System.nanoTime() % 1_000_000_000L;
            String orderNo = "LG-" + thread + "-" + uniq + "-" + seq;
            String eventId = "lg-" + thread + "-" + uniq + "-" + seq;
            long uid = 7L + 4L * ThreadLocalRandom.current().nextLong(1000);
            sb.append('"').append(orderNo).append('"').append(',');
            sb.append('"').append(eventId).append('"').append(',');
            sb.append(uid).append(',');
            sb.append(String.format(Locale.ROOT, "%.2f", 50.0 + ThreadLocalRandom.current().nextInt(500))).append(',');
            sb.append("\"CREATED\",\"SKU-LG\",1");
        }
        sb.append("]}");
        return sb.toString();
    }

    static long pct(List<Long> sorted, int p) {
        if (sorted.isEmpty()) return 0;
        int idx = (int) Math.min(sorted.size() - 1L, Math.max(0L, Math.round((sorted.size() - 1) * (p / 100.0))));
        return sorted.get(idx);
    }

    static String issueToken(HttpClient client, String baseUrl, String role, String secret) throws IOException, InterruptedException {
        String body = "{\"operator\":\"loadgen\",\"role\":\"" + role + "\",\"secret\":\"" + secret + "\",\"ttlSec\":86400}";
        HttpResponse<String> r = client.send(HttpRequest.newBuilder(URI.create(baseUrl + "/api/auth/token"))
                .timeout(Duration.ofSeconds(3)).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(body, StandardCharsets.UTF_8)).build(), HttpResponse.BodyHandlers.ofString());
        Matcher m = Pattern.compile("\"token\"\\s*:\\s*\"([^\"]+)\"").matcher(r.body() == null ? "" : r.body());
        if (r.statusCode() != 200 || !m.find()) {
            System.err.println("ERROR: 签发 token 失败 HTTP " + r.statusCode() + " body=" + r.body());
            System.exit(2);
        }
        return m.group(1);
    }

    static String getArg(String[] args, String name, String def) {
        for (int i = 0; i < args.length - 1; i++) {
            if (name.equals(args[i])) return args[i + 1];
        }
        return def;
    }
}