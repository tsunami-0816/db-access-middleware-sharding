package com.dbam.service;

import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** SqlRouteServiceTest（4 条 · D-04/D-05/D-06）：user_id % 4 → t_order_{n}（0/1 在 ds_a，2/3 在 ds_b）。 */
class SqlRouteServiceTest {
    private final SqlRouteService route = new SqlRouteService();

    @Test
    void selectByUserIdPlaceholderSingleShard() {
        List<String> hit = route.hitShards("SELECT", "SELECT id FROM t_order WHERE user_id = ?",
                List.of(5), List.of("t_order"));
        assertEquals(List.of("ds_a.t_order_1"), hit);
    }

    @Test
    void selectByUserIdNumericLiteral() {
        List<String> hit = route.hitShards("SELECT", "SELECT id FROM t_order WHERE user_id = 6 LIMIT 10",
                List.of(), List.of("t_order"));
        assertEquals(List.of("ds_b.t_order_2"), hit);
    }

    @Test
    void selectWithoutUserIdRoutesAllFourShards() {
        List<String> hit = route.hitShards("SELECT", "SELECT COUNT(*) FROM t_order",
                List.of(), List.of("t_order"));
        assertEquals(Arrays.asList("ds_a.t_order_0", "ds_a.t_order_1", "ds_b.t_order_2", "ds_b.t_order_3"), hit);
    }

    @Test
    void insertByUserIdPlaceholder() {
        List<String> hit = route.hitShards("INSERT",
                "INSERT INTO t_order(order_no, event_id, user_id, amount) VALUES (?, ?, ?, ?)",
                Arrays.asList("NO-1", "evt-1", 9L, 12.5), List.of("t_order"));
        assertEquals(List.of("ds_a.t_order_1"), hit);
    }

    @Test
    void orderItemTableKeepsItsOwnPhysicalName() {
        List<String> hit = route.hitShards("SELECT", "SELECT id FROM t_order_item WHERE user_id = 2",
                List.of(), List.of("t_order_item"));
        assertEquals(List.of("ds_b.t_order_item_2"), hit);
    }
}