# jmeter/ 性能测试说明

本机未安装 Apache JMeter（`where jmeter` 不存在，`C:\Users\25399\.cache\allure` 只有 Allure）。
按 SOP「本机未装 JMeter 同样如实记降级」，本目录放置 Python 多线程压测脚本 `perf_benchmark.py`，对真实
`POST /api/sql/execute` 全栈做三档/四档并发压测，输出 QPS、成功请求 P50/P95/P99、错误率、限流次数。

## 运行

```powershell
cd D:\lg\project\工作流测试\projects\db-access-middleware-sharding\08_测试\qa-automation
py -3.11 jmeter\perf_benchmark.py --secret <DBAM_TOKEN_SECRET> --concurrency 10,20,50,100 --duration 10 `
  --out ..\evidence\perf_results.json --csv ..\evidence\perf_results.csv
```

说明：每次请求本地按 TokenService 同算法签发独立 operator 的只读 token，避免单用户令牌桶人为限流；
429 限流能力由 `testcases/l2_api/test_observability_api.py::test_rate_limit_zero_false_positive_then_429` 单独验证。