package com.dbam.pipeline;

/** Kafka 订单事件（L5 / D-40）：{"eventId","userId","orderNo","amount","status","sku","qty","createdAt"} */
public class OrderEvent {
    public String eventId;
    public Long userId;
    public String orderNo;
    public Double amount;
    public String status;
    public String sku;
    public Integer qty;
    public String createdAt;

    public boolean valid() {
        return eventId != null && !eventId.isBlank() && userId != null && orderNo != null && !orderNo.isBlank() && amount != null;
    }
}