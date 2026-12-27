package com.dbam.app;

import java.util.List;

/** POST /api/sql/execute 入参（D-19）：{sql, params?, schema?, timeoutMs?, maxRows?, dialect?}。 */
public class SqlExecuteRequest {
    public String sql;
    public List<Object> params;
    public String schema;
    public Integer timeoutMs;
    public Integer maxRows;
    public String dialect;
}