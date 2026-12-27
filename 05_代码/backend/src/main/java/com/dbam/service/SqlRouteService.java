package com.dbam.service;

import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * SqlRouteService（D-04 单分片点查 / D-05 跨片全路由 / D-06 绑定表联查）：
 * 由 SQL + 参数预计算命中分片 hitShards（逻辑落点 ds_a.t_order_0/1、ds_b.t_order_2/3）。
 * 分片规则：user_id % 4 → t_order_{n}；n∈{0,1} 在 ds_a（m0/s0），n∈{2,3} 在 ds_b（m1/s1）。
 * 无 user_id 条件（聚合 / 跨片查询）→ 4 片全路由（ShardingSphere 全路由后内存归并）。
 */
@Service
public class SqlRouteService {
    private static final Pattern USER_ID_EQ = Pattern.compile("(?i)\\buser_id\\s*=\\s*(\\?|'?\\d+'?)");
    private static final Pattern INSERT_HEAD = Pattern.compile("(?is)\\binsert\\s+into\\s+[`\\w.]+\\s*\\(([^)]*)\\)\\s*values\\s*\\(([^)]*)\\)");

    /** 返回命中分片列表（按 t_order_0..3 顺序去重）。 */
    public List<String> hitShards(String sqlType, String sql, List<Object> params, List<String> tables) {
        String table = "t_order";
        if (tables != null && tables.contains("t_order_item") && !tables.contains("t_order")) {
            table = "t_order_item";
        }
        Set<Integer> shards = new LinkedHashSet<>();
        Object uid = null;
        if ("INSERT".equals(sqlType)) {
            uid = insertUserId(sql, params);
        } else {
            uid = whereUserId(sql, params);
        }
        if (uid instanceof Number n) {
            int s = (int) Math.floorMod(n.longValue(), 4L);
            shards.add(s);
        } else if (uid != null) {
            try {
                shards.add((int) Math.floorMod(Long.parseLong(uid.toString().trim()), 4L));
            } catch (NumberFormatException ignored) {
                // 非数字分片键 → 全路由
            }
        }
        if (shards.isEmpty()) {
            shards.add(0);
            shards.add(1);
            shards.add(2);
            shards.add(3);
        }
        List<String> out = new ArrayList<>();
        for (int s : shards) {
            out.add((s <= 1 ? "ds_a." : "ds_b.") + table + "_" + s);
        }
        return out;
    }

    private Object whereUserId(String sql, List<Object> params) {
        Matcher m = USER_ID_EQ.matcher(sql);
        while (m.find()) {
            String v = m.group(1);
            if ("?".equals(v)) {
                int idx = countChar(sql, m.start(1), '?');
                if (params != null && idx < params.size()) {
                    return params.get(idx);
                }
            } else {
                return v.replace("'", "");
            }
        }
        return null;
    }

    private Object insertUserId(String sql, List<Object> params) {
        Matcher m = INSERT_HEAD.matcher(sql);
        if (!m.find()) {
            return null;
        }
        String[] cols = m.group(1).split(",");
        String[] vals = m.group(2).split(",");
        for (int i = 0; i < cols.length && i < vals.length; i++) {
            String col = cols[i].replace("`", "").trim().toLowerCase(Locale.ROOT);
            if ("user_id".equals(col)) {
                String v = vals[i].trim();
                if ("?".equals(v)) {
                    int idx = countChar(m.group(2), valsPosition(m.group(2), i), '?');
                    if (params != null && idx < params.size()) {
                        return params.get(idx);
                    }
                    return null;
                }
                return v.replace("'", "");
            }
        }
        return null;
    }

    private static int valsPosition(String valuesPart, int tokenIndex) {
        int idx = 0;
        int count = 0;
        int i = 0;
        while (i < valuesPart.length() && count < tokenIndex) {
            if (valuesPart.charAt(i) == ',') {
                count++;
            }
            i++;
        }
        idx = i;
        return idx;
    }

    private static int countChar(String s, int endExclusive, char c) {
        int n = 0;
        for (int i = 0; i < endExclusive && i < s.length(); i++) {
            if (s.charAt(i) == c) {
                n++;
            }
        }
        return n;
    }
}