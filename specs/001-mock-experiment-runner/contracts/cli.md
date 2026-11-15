# CLI / 文件接口 v1（草案）

本合同已由 C 模拟运行器实现并通过验收，具体测试与发布记录见 [validation-current.md](../validation-current.md)。这是当前 mock 合同，尚未与 A 的正式评分输出合同合并。

## 调用

从仓库根目录运行：

```powershell
go run ./cmd/runner --input examples/cases.dev.jsonl --output-dir runs/demo-01 --run-id demo-01 --retriever mock
```

| 参数 | 规则 |
| --- | --- |
| --input | 必需；案例文件路径 |
| --output-dir | 必需；必须是不存在的新目录，父目录可创建 |
| --run-id | 必需，非空白 |
| --retriever | 必须明确传 mock；不支持其他值 |
| --strategy | 默认 query_only，本轮只接受该值 |
| --top-k | 默认 20，必须为正整数 |
| --mock-fail-on-call | 默认 0；正整数表示让第几次调用失败，不能为负数 |

未知参数、模式不支持或参数错误，检索前退出。模拟运行不需要 Python、模型、GPU、账户密钥或外部服务。构建依赖须事先准备。

## 输入

见 [案例合同](cases.md)。普通未知字段接受并保留；已知答案字段仍拒绝。
完整输入预校验成功后才创建本次结果目录。CLI 负责 32 MiB 文件限制，输入加载层负责 1 MiB 行限制。

## 输出

- predictions.jsonl：按输入顺序一条案例一条结果，失败也记录。
- run_config.json：记录来源、参数、代码版本、时间与统计，最后作为完成标记发布。
- stdout：处理总数、成功数、失败数。
- stderr：错误原因；模拟提示。

预测必须包含 simulated=true、method=mock。成功返回 demo/alpha、demo/beta、demo/gamma 的前 min(top_k,3) 项，与输入文本、历史和正确标签无关。
失败记录有 error.code、error.message，没有成功排名。不得用模拟输出计算正式指标。

## 退出与完成判断

| 直接运行编译后的程序 | 含义 |
| --- | --- |
| 0 | 全部成功 |
| 1 | 输入/文件/取消等运行失败，或全部处理但有单条失败 |
| 2 | 参数或模式错误 |

go run 包装子程序时只保证非零表示失败；要检查精确退出码，运行构建后的程序。

已有结果目录拒绝覆盖。取消或写盘失败时可留下部分文件，但不发布有效完成摘要。
成功写入并关闭预测后，将同目录的 run_config.json.tmp 写入、关闭，再改名发布为 run_config.json。只有可解析且状态为 completed/completed_with_errors 的正式摘要才能作为完成记录，.tmp 文件不能作为完成标记。

取消通过 context 协作式检查：创建前、写入前后、关闭后及改名前检查；系统文件调用不被强行终止。发布前检查到取消时不发布；成功改名后即已完成，之后到达的取消不回滚结果，也不把本次运行改报未完成。文件失败明确报告 Run incomplete 和原因。