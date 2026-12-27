package com.dbam.config;

import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.apache.kafka.common.serialization.StringSerializer;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.annotation.EnableKafka;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.core.DefaultKafkaProducerFactory;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.core.ProducerFactory;
import org.springframework.kafka.listener.ContainerProperties;

import java.util.HashMap;
import java.util.Map;

/**
 * Kafka 配置（L5 / D-41）：自建批量监听容器工厂 batchFactory（BATCH + MANUAL_IMMEDIATE + max.poll.records=200）
 * 与 KafkaTemplate（DLT 发送 / 死信重放用）。Boot 的 KafkaAutoConfiguration 已在 application.yml 排除，
 * 以避免与自建 ConsumerFactory / KafkaTemplate 冲突。
 *
 * Q-012（2026-12-26 第 6 步）：Boot 3.1 的 KafkaAutoConfiguration 用 @Import 把 KafkaAnnotationDrivenConfiguration
 * 带进来（@EnableKafka 就在它里面）——排除 KafkaAutoConfiguration 会连带把 @EnableKafka 一起去掉，
 * @KafkaListener 不被处理、监听容器根本不注册（/api/pipeline/metrics lag 一直涨、consumedTotal=0，日志零 org.springframework.kafka 行）。
 * 故在本类显式补 @EnableKafka。
 */
@Configuration
@EnableKafka
public class KafkaConfig {

    @Bean("batchFactory")
    public ConcurrentKafkaListenerContainerFactory<String, String> batchFactory(
            @Value("${spring.kafka.bootstrap-servers:127.0.0.1:9092}") String brokers,
            @Value("${dbam.pipeline.batch-size:200}") int maxPollRecords) {
        Map<String, Object> cfg = new HashMap<>();
        cfg.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, brokers);
        cfg.put(ConsumerConfig.GROUP_ID_CONFIG, "dbam-pipeline");
        cfg.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        cfg.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, false);
        cfg.put(ConsumerConfig.MAX_POLL_RECORDS_CONFIG, maxPollRecords);
        cfg.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class);
        cfg.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class);
        DefaultKafkaConsumerFactory<String, String> cf = new DefaultKafkaConsumerFactory<>(cfg);
        ConcurrentKafkaListenerContainerFactory<String, String> factory = new ConcurrentKafkaListenerContainerFactory<>();
        factory.setConsumerFactory(cf);
        factory.setBatchListener(true);
        factory.getContainerProperties().setAckMode(ContainerProperties.AckMode.MANUAL_IMMEDIATE);
        factory.getContainerProperties().setPollTimeout(1000);
        return factory;
    }

    @Bean("pipelineProducerFactory")
    public ProducerFactory<String, String> pipelineProducerFactory(
            @Value("${spring.kafka.bootstrap-servers:127.0.0.1:9092}") String brokers) {
        Map<String, Object> cfg = new HashMap<>();
        cfg.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, brokers);
        cfg.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class);
        cfg.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class);
        cfg.put(ProducerConfig.ACKS_CONFIG, "1");
        cfg.put(ProducerConfig.MAX_BLOCK_MS_CONFIG, 3000);
        return new DefaultKafkaProducerFactory<>(cfg);
    }

    @Bean("pipelineKafkaTemplate")
    public KafkaTemplate<String, String> pipelineKafkaTemplate(
            @org.springframework.beans.factory.annotation.Qualifier("pipelineProducerFactory") ProducerFactory<String, String> pf) {
        return new KafkaTemplate<>(pf);
    }

    /** KafkaAdmin（Boot 的 KafkaAutoConfiguration 已排除，自建供 LagSampler 取 AdminClient 配置） */
    @Bean
    public org.springframework.kafka.core.KafkaAdmin kafkaAdmin(
            @Value("${spring.kafka.bootstrap-servers:127.0.0.1:9092}") String brokers) {
        org.springframework.kafka.core.KafkaAdmin admin = new org.springframework.kafka.core.KafkaAdmin(
                java.util.Map.of(org.apache.kafka.clients.admin.AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, brokers));
        admin.setFatalIfBrokerNotAvailable(false);
        return admin;
    }
}