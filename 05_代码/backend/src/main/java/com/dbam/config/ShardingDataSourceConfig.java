package com.dbam.config;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import org.apache.shardingsphere.driver.api.ShardingSphereDataSourceFactory;
import org.apache.shardingsphere.infra.config.algorithm.AlgorithmConfiguration;
import org.apache.shardingsphere.infra.config.rule.RuleConfiguration;
import org.apache.shardingsphere.readwritesplitting.api.ReadwriteSplittingRuleConfiguration;
import org.apache.shardingsphere.readwritesplitting.api.rule.ReadwriteSplittingDataSourceRuleConfiguration;
import org.apache.shardingsphere.shadow.api.config.ShadowRuleConfiguration;
import org.apache.shardingsphere.shadow.api.config.datasource.ShadowDataSourceConfiguration;
import org.apache.shardingsphere.shadow.api.config.table.ShadowTableConfiguration;
import org.apache.shardingsphere.sharding.api.config.ShardingRuleConfiguration;
import org.apache.shardingsphere.sharding.api.config.rule.ShardingTableReferenceRuleConfiguration;
import org.apache.shardingsphere.sharding.api.config.rule.ShardingTableRuleConfiguration;
import org.apache.shardingsphere.sharding.api.config.strategy.keygen.KeyGenerateStrategyConfiguration;
import org.apache.shardingsphere.sharding.api.config.strategy.sharding.StandardShardingStrategyConfiguration;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;

import javax.sql.DataSource;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;

/**
 * 数据源装配（D-03 分片 / D-09 读写分离 / D-16 !SHADOW / D-60 profile 分层）。
 * 三个 profile（application-{full,sharding,plain}.yml 设 dbam.mode）：
 *  - full    ：ShardingSphere 分片 + 读写分离（ds_a: m0 写 / s0 读；ds_b: m1 写 / s1 读），可选 !SHADOW；
 *  - sharding：仅分片（ds_a=m0、ds_b=m1 直连，无读写分离）；
 *  - plain   ：R1 降级，不用 ShardingSphere，直连 m0 单库。
 * 说明：Hikari 初始化失败不阻塞启动（initializationFailTimeout=-1），健康检查会标出哪个实例 down。
 */
@Configuration
public class ShardingDataSourceConfig {
    private static final Logger log = LoggerFactory.getLogger(ShardingDataSourceConfig.class);

    @Value("${dbam.mode:full}")
    private String mode;
    @Value("${dbam.db.host:127.0.0.1}")
    private String host;
    @Value("${dbam.db.username:dbam}")
    private String username;
    @Value("${dbam.db.password}")
    private String password;
    @Value("${dbam.db.audit-port:3312}")
    private int auditPort;
    @Value("${dbam.db.ports.m0:3311}")
    private int m0;
    @Value("${dbam.db.ports.m1:3312}")
    private int m1;
    @Value("${dbam.db.ports.s0:3313}")
    private int s0;
    @Value("${dbam.db.ports.s1:3314}")
    private int s1;
    @Value("${dbam.db.pool.maximum-pool-size:8}")
    private int maxPool;
    @Value("${dbam.db.pool.minimum-idle:2}")
    private int minIdle;
    @Value("${dbam.db.pool.connection-timeout-ms:3000}")
    private long connTimeoutMs;
    @Value("${dbam.shadow.rule-enabled:false}")
    private boolean shadowRuleEnabled;

    private HikariDataSource hikari(String name, int port, String db) {
        HikariConfig cfg = new HikariConfig();
        // Q-014（2026-12-26 白天40 轮）：必须带 useAffectedRows=true。
        // MySQL Connector/J 默认 useAffectedRows=false（客户端带 CLIENT_FOUND_ROWS）→
        // 「INSERT ... ON DUPLICATE KEY UPDATE id = id」命中重复键但没改值时返回 1（matched）而不是 0（affected）→
        // IdempotentOrderWriter 把重复 eventId 误计成 inserted、duplicateSkipped 恒 0（数据本身仍幂等，只是计数口径错）。
        cfg.setJdbcUrl("jdbc:mysql://" + host + ":" + port + "/" + db
                + "?useUnicode=true&characterEncoding=utf8&serverTimezone=Asia/Shanghai&useSSL=false&allowPublicKeyRetrieval=true&rewriteBatchedStatements=true&useAffectedRows=true");
        cfg.setUsername(username);
        cfg.setPassword(password);
        cfg.setMaximumPoolSize(maxPool);
        cfg.setMinimumIdle(minIdle);
        cfg.setConnectionTimeout(connTimeoutMs);
        cfg.setPoolName("dbam-" + name);
        cfg.setInitializationFailTimeout(-1);
        return new HikariDataSource(cfg);
    }

    @Bean
    public DbamPools dbamPools() {
        DbamPools pools = new DbamPools();
        pools.add("m0", new TimingDataSource("m0", hikari("m0", m0, "ds_a")));
        pools.add("s0", new TimingDataSource("s0", hikari("s0", s0, "ds_a")));
        pools.add("m1", new TimingDataSource("m1", hikari("m1", m1, "ds_b")));
        pools.add("s1", new TimingDataSource("s1", hikari("s1", s1, "ds_b")));
        if (shadowRuleEnabled) {
            pools.add("shadow", new TimingDataSource("shadow", hikari("shadow", s1, "shadow_db")));
        }
        return pools;
    }

    @Bean("auditDataSource")
    public DataSource auditDataSource() {
        return hikari("audit", auditPort, "db_audit");
    }

    @Bean("auditJdbc")
    public NamedParameterJdbcTemplate auditJdbc(@Qualifier("auditDataSource") DataSource auditDataSource) {
        // 注意：@Primary 的 dataSource 是 ShardingSphere（只认识逻辑表 t_order/t_order_item）。
        // 按类型注入 DataSource 时 @Primary 优先于参数名匹配，会把 ShardingSphere 注进来 → 写 t_sql_audit 报
        // TableNotExistsException → 必须显式 @Qualifier 指向直连 db_audit 的 HikariDataSource。
        return new NamedParameterJdbcTemplate(auditDataSource);
    }

    /** 影子库 JdbcTemplate（D-15 校验 / D-14 同步用；直连 s1:3314 shadow_db，不走 ShardingSphere） */
    @Bean("shadowJdbc")
    public org.springframework.jdbc.core.JdbcTemplate shadowJdbc() {
        return new org.springframework.jdbc.core.JdbcTemplate(hikari("shadow", s1, "shadow_db"));
    }

    /**
     * 走 @Primary ShardingSphere 组合数据源（分片 + 读写分离）的 JdbcTemplate（D-42 幂等写入用，Q-013 修复）。
     * 为什么必须显式定义：Spring Boot 的 JdbcTemplate 自动装配带 @ConditionalOnMissingBean(JdbcOperations.class)，
     * 容器里一旦有 JdbcTemplate 类型的 bean（本类上面的 shadowJdbc）自动配置就整体退让 → 不加 @Qualifier 的
     * 「JdbcTemplate jdbc」注入会拿到 shadowJdbc（连 s1:3314 的 shadow_db）→ INSERT INTO t_order 报
     * "Table 'shadow_db.t_order' doesn't exist"（Q-013 根因；Q-010 影子同步恒失败同源）。
     */
    @Bean("shardingJdbc")
    public org.springframework.jdbc.core.JdbcTemplate shardingJdbc(@Qualifier("dataSource") DataSource dataSource) {
        return new org.springframework.jdbc.core.JdbcTemplate(dataSource);
    }

    @Bean
    @Primary
    public DataSource dataSource(DbamPools pools) throws SQLException {
        Map<String, TimingDataSource> p = pools.all();
        if ("plain".equalsIgnoreCase(mode)) {
            log.warn("[DBAM] mode=plain：未启用 ShardingSphere（R1 降级），仅直连 m0 单库 ds_a");
            return p.get("m0");
        }
        Map<String, DataSource> real = new LinkedHashMap<>();
        Collection<RuleConfiguration> rules = new ArrayList<>();
        // 注意：ShardingSphere 5.4.1 装配时用反射读 HikariDataSource 的 jdbcUrl/username/password 拿元数据
        // （StorageResourceUtils.getStorageUnitNodeMapper → DataSourcePoolPropertiesCreator → HikariDataSourcePoolMetaData SPI，
        //  type 严格等于 "com.zaxxer.hikari.HikariDataSource"）。必须传底层 HikariDataSource，不能传 TimingDataSource 包装器，
        //  否则取不到 url → NPE（null.toString()）。
        if ("sharding".equalsIgnoreCase(mode)) {
            real.put("ds_a", p.get("m0").delegate());
            real.put("ds_b", p.get("m1").delegate());
            rules.add(shardingRule("ds_a", "ds_b"));
            log.info("[DBAM] mode=sharding：分片 only（ds_a=m0:{}, ds_b=m1:{}）", m0, m1);
        } else {
            real.put("m0", p.get("m0").delegate());
            real.put("m1", p.get("m1").delegate());
            real.put("s0", p.get("s0").delegate());
            real.put("s1", p.get("s1").delegate());
            rules.add(shardingRule("ds_a", "ds_b"));
            rules.add(readwriteRule());
            if (shadowRuleEnabled) {
                real.put("shadow_ds", p.get("shadow").delegate());
                try {
                    rules.add(shadowRule());
                    log.info("[DBAM] mode=full：分片 + 读写分离 + !SHADOW 影子规则");
                } catch (RuntimeException ex) {
                    log.error("[DBAM] !SHADOW 影子规则装配失败，已降级为仅分片+读写分离（记 _问题台账 P2-4）：{}", ex.toString());
                }
            } else {
                log.info("[DBAM] mode=full：分片 + 读写分离（!SHADOW 未启用，dbam.shadow.rule-enabled=false）");
            }
        }
        Properties props = new Properties();
        props.setProperty("sql-show", "false");
        return ShardingSphereDataSourceFactory.createDataSource(real, rules, props);
    }

    private ShardingRuleConfiguration shardingRule(String dbA, String dbB) {
        ShardingRuleConfiguration rule = new ShardingRuleConfiguration();

        ShardingTableRuleConfiguration order = new ShardingTableRuleConfiguration("t_order",
                dbA + ".t_order_0," + dbA + ".t_order_1," + dbB + ".t_order_2," + dbB + ".t_order_3");
        order.setTableShardingStrategy(new StandardShardingStrategyConfiguration("user_id", "t_order_inline"));
        order.setKeyGenerateStrategy(new KeyGenerateStrategyConfiguration("id", "snowflake"));
        rule.getTables().add(order);

        ShardingTableRuleConfiguration item = new ShardingTableRuleConfiguration("t_order_item",
                dbA + ".t_order_item_0," + dbA + ".t_order_item_1," + dbB + ".t_order_item_2," + dbB + ".t_order_item_3");
        item.setTableShardingStrategy(new StandardShardingStrategyConfiguration("user_id", "t_order_item_inline"));
        rule.getTables().add(item);

        rule.getBindingTableGroups().add(new ShardingTableReferenceRuleConfiguration("t_order_binding", "t_order,t_order_item"));

        // 2026-12-26 夜间 50 轮：4 片分布为 ds_a.{0,1} + ds_b.{2,3}（同名表只存在于所属库）。
        // ShardingSphere 5.4.1 的 StandardShardingStrategy 按库逐个校验“算出的表名必须在该库的 actualTableNames 里”，
        // 只配表策略 → 算 t_order_1 时检查 ds_b（只有 t_order_2/3）→ 抛“Routed target t_order_1 does not exist”；
        // 所以必须同时配库级分片策略：user_id % 4 ∈ {0,1} → ds_a，{2,3} → ds_b。
        rule.setDefaultDatabaseShardingStrategy(new StandardShardingStrategyConfiguration("user_id", "ds_inline"));
        Properties dsProps = new Properties();
        dsProps.setProperty("algorithm-expression", "ds_${user_id % 4 < 2 ? 'a' : 'b'}");
        rule.getShardingAlgorithms().put("ds_inline", new AlgorithmConfiguration("INLINE", dsProps));

        Properties orderProps = new Properties();
        orderProps.setProperty("algorithm-expression", "t_order_${user_id % 4}");
        rule.getShardingAlgorithms().put("t_order_inline", new AlgorithmConfiguration("INLINE", orderProps));
        Properties itemProps = new Properties();
        itemProps.setProperty("algorithm-expression", "t_order_item_${user_id % 4}");
        rule.getShardingAlgorithms().put("t_order_item_inline", new AlgorithmConfiguration("INLINE", itemProps));

        rule.getKeyGenerators().put("snowflake", new AlgorithmConfiguration("SNOWFLAKE", new Properties()));
        return rule;
    }

    private ReadwriteSplittingRuleConfiguration readwriteRule() {
        List<ReadwriteSplittingDataSourceRuleConfiguration> ds = new ArrayList<>();
        ds.add(new ReadwriteSplittingDataSourceRuleConfiguration("ds_a", "m0", List.of("s0"), "rr"));
        ds.add(new ReadwriteSplittingDataSourceRuleConfiguration("ds_b", "m1", List.of("s1"), "rr"));
        Map<String, AlgorithmConfiguration> lbs = new LinkedHashMap<>();
        lbs.put("rr", new AlgorithmConfiguration("ROUND_ROBIN", new Properties()));
        return new ReadwriteSplittingRuleConfiguration(ds, lbs);
    }

    /** !SHADOW：shadow 列（VALUE_MATCH：insert 且 shadow=1 → ds_shadow 影子库 shadow_db）(D-16) */
    private ShadowRuleConfiguration shadowRule() {
        ShadowRuleConfiguration rule = new ShadowRuleConfiguration();
        List<ShadowDataSourceConfiguration> ds = new ArrayList<>();
        ds.add(new ShadowDataSourceConfiguration("ds_a_shadow", "ds_a", "shadow_ds"));
        ds.add(new ShadowDataSourceConfiguration("ds_b_shadow", "ds_b", "shadow_ds"));
        rule.setDataSources(ds);
        Properties props = new Properties();
        props.setProperty("operation", "insert");
        props.setProperty("column", "shadow");
        props.setProperty("value", "1");
        rule.getShadowAlgorithms().put("shadow_value_match", new AlgorithmConfiguration("VALUE_MATCH", props));
        rule.setDefaultShadowAlgorithmName("shadow_value_match");
        Map<String, ShadowTableConfiguration> tables = new LinkedHashMap<>();
        tables.put("t_order", new ShadowTableConfiguration(List.of("ds_a_shadow", "ds_b_shadow"), List.of("shadow_value_match")));
        tables.put("t_order_item", new ShadowTableConfiguration(List.of("ds_a_shadow", "ds_b_shadow"), List.of("shadow_value_match")));
        rule.setTables(tables);
        return rule;
    }
}