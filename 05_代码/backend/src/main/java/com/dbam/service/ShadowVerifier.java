package com.dbam.service;

import com.dbam.config.DbamPools;
import com.dbam.config.TimingDataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 影子库一致性校验（D-15 / C07）：逐片（t_order_0..3）对主库与 shadow_db 做
 * COUNT(*) + SUM(CRC32(CONCAT_WS('#',id,order_no,user_id,amount,status))) 比对，并算最大同步延迟
 * max(TIMESTAMPDIFF(MICROSECOND, created_at, sync_time))/1000。
 * 输出 {tables:4, diffRows, checksumEqual, maxDelayMs, perTable[]}。
 */
@Service
public class ShadowVerifier {
    private static final String CHECKSUM_SQL = "SELECT COUNT(*) AS c, COALESCE(SUM(CRC32(CONCAT_WS('#', id, order_no, user_id, amount, status))), 0) AS s FROM t_order_%d";
    private static final String DELAY_SQL = "SELECT COALESCE(MAX(TIMESTAMPDIFF(MICROSECOND, created_at, sync_time)), 0) AS d FROM t_order_%d";

    private final DbamPools pools;
    private final JdbcTemplate shadowJdbc;

    public ShadowVerifier(DbamPools pools, @Qualifier("shadowJdbc") JdbcTemplate shadowJdbc) {
        this.pools = pools;
        this.shadowJdbc = shadowJdbc;
    }

    public Map<String, Object> verify() {
        List<Map<String, Object>> perTable = new ArrayList<>();
        long totalDiff = 0;
        boolean allEqual = true;
        long maxDelay = 0;
        for (int n = 0; n < 4; n++) {
            TimingDataSource masterPool = pools.get(n <= 1 ? "m0" : "m1");
            JdbcTemplate master = new JdbcTemplate(masterPool);
            Map<String, Object> m = master.queryForMap(String.format(CHECKSUM_SQL, n));
            Map<String, Object> s = shadowJdbc.queryForMap(String.format(CHECKSUM_SQL, n));
            long mc = ((Number) m.get("c")).longValue();
            long sc = ((Number) s.get("c")).longValue();
            long ms = ((Number) m.get("s")).longValue();
            long ss = ((Number) s.get("s")).longValue();
            boolean equal = isEqual(mc, ms, sc, ss);
            long diff = Math.abs(mc - sc);
            totalDiff += diff;
            allEqual = allEqual && equal;
            long delay = 0;
            try {
                Number d = shadowJdbc.queryForObject(String.format(DELAY_SQL, n), Long.class);
                delay = d == null ? 0 : d.longValue() / 1000L;
            } catch (Exception ignored) {
                // 影子表为空时 MAX 为 NULL → 0
            }
            maxDelay = Math.max(maxDelay, delay);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("table", "t_order_" + n);
            row.put("masterRows", mc);
            row.put("shadowRows", sc);
            row.put("equal", equal);
            perTable.add(row);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("tables", 4);
        out.put("diffRows", totalDiff);
        out.put("checksumEqual", allEqual);
        out.put("maxDelayMs", maxDelay);
        out.put("perTable", perTable);
        return out;
    }

    /** 纯逻辑比对（供单测）：行数相等且 crc 合计相等才算一致。 */
    public static boolean isEqual(long masterRows, long masterSum, long shadowRows, long shadowSum) {
        return masterRows == shadowRows && masterSum == shadowSum;
    }
}