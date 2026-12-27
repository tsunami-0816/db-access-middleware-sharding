package com.dbam;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 数据库访问中间件（分片 / 读写分离 / 影子库 / 治理 / 方言适配 / 数据管道 / 慢 SQL 观测）后端入口。
 * 启动：java -jar target/dbam-app.jar（profile 由 SPRING_PROFILES_ACTIVE 或 application.yml 的 spring.profiles.active=full 决定）。
 */
@SpringBootApplication
@EnableScheduling
public class DbamApplication {
    public static void main(String[] args) {
        SpringApplication.run(DbamApplication.class, args);
    }
}