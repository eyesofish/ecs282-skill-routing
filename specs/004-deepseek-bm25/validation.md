# DeepSeek 改写联调记录

2026-11-21（UTC），C 使用已提交的 `2d9a79e48e009a83a13ac4c79c04d45e5fe4d49c` 构建运行器，完成两次真实的 DeepSeek Chat Completions 请求。运行 ID 是 `deepseek-smoke-8dd8ca085b0a417e915368fd6b03627d`。A 的两条临时 dev 案例来自同一道 TESS 光变曲线题，用于验证接口。[数据用途](../../data/stage2/provisional/README.md)

| 历史条件 | HTTP | 输入 tokens | 输出 tokens | API 耗时 | 对照一致的名次 |
|---|---:|---:|---:|---:|---:|
| related-500 | 200 | 855 | 29 | 7.98 秒 | 20/20 |
| unrelated-500 | 200 | 899 | 18 | 0.77 秒 | 20/20 |

客户端请求的模型与服务返回的标识均为 `deepseek-flash`。当日官方列出的后端版本为 `DeepSeek-V4.1-Flash-1017`。提示版本为 `standalone-en-v1`，思考模式关闭，温度为 0，最多生成 128 tokens。两次共用 1,801 tokens。表中耗时包含网络往返、服务端处理及响应读取。[官方模型说明](https://api-docs.deepseek.com/quick_start/pricing/)

每条预测均含 20 个不同的 Hard 库原始技能 ID。用同一份保存的改写独立调用 B 的 Python 接口，两条案例的全部 40 个位置均相同。A 的严格报告记录预期、收到和成功均为 2，错误、缺失、无效、额外案例均为 0，`validation_errors=[]`、`complete=true`。两条改写都保留了从 TESS 光变曲线中寻找轨道周期的目标，也都省略了原请求要求的五位小数精度。后续评价改写质量时应单独检查约束保留情况。

本轮使用 [quickstart 命令](quickstart.md)，资产参数分别为 `../dev15-b-reference`、`../stage1-bm25/model`、`../stage1-bm25/candidates.jsonl`，输出目录为 `../deepseek-smoke-runs/first`。本地 `rewrites.jsonl` 的 SHA-256 为 `d9413e35e0ce5cd6d819eacc0a2860326c7f382df83084005d2facf5f6333209`。独立检索生成的 `reference.jsonl` 的 SHA-256 为 `a9e1afad1d92ba2029e0ed96a59630f565a41359ffc72db7bcadfe5529d93128`。

## 回归

- Windows 和 WSL 分别通过 59 项 Go 顶层测试，均执行了 Go CLI 与 Python 桥的端到端用例。Windows 通过 `go vet ./...`。
- Windows 全仓 142 项 Python 测试均通过。Windows 和 WSL 均通过 7 项改写联调单测及 38 项原基线单测。模拟响应覆盖了限流、超时、空改写、截断、排名错位和部分失败。
- 无密钥的进程使用原 Query Only 入口重跑了 15 道正式 dev 案例。15/15 成功，300/300 个位置一致，B 的参考文件与 003 已归档结果逐字节相同。
