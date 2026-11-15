# 用三个问题检查结果保存

范围：T010/T011。实现见 [output.go](../../cmd/runner/output.go)，测试见 [output_test.go](../../cmd/runner/output_test.go)，CLI 调用见 [main.go](../../cmd/runner/main.go)。

T010/T011 当时的进度：先保持行为不变地抽取文件助手，确认旧测试通过；再写可运行的故障测试、观察 Red，最后修改保存流程到 Green。新增 5 个测试函数、17 个子测试；完整套件为 30 个测试函数、128 个子测试，全部通过。

## Contract：向调用方承诺什么？

先写 predictions.jsonl 并成功关闭，再写 run_config.json.tmp 并成功关闭，最后把临时摘要改名为 run_config.json。正式摘要名是完成标记。

- 预测或摘要的创建、写入、关闭、发布失败：退出 1，stderr 明确报告 Run incomplete 及原因；不发布正式摘要。
- 已打开的文件会被关闭；部分预测和临时摘要保留供排查。
- 所有案例处理完且有单条检索失败：允许发布 completed_with_errors 摘要，仍退出 1。它与整个运行未完成不同。
- 结果目录由 CLI 独占创建；旧目录在写入前就被拒绝。文件助手只用于这个新建目录，没有并发写入者。

## Invariant：哪些性质必须保持？

| 性质 | 对应测试 |
| --- | --- |
| 正式摘要出现前，预测和临时摘要都已成功关闭 | TestOutputPublishesOnlyAfterBothFilesClose |
| 文件故障时没有正式摘要，也不打印成功处理提示；输入文件不变 | TestOutputFileFailuresNeverPublishCompletion |
| 写入失败也会关闭文件；写入和关闭同时失败时，两个原因都保留 | TestOutputPreservesWriteAndCloseErrors |
| 发布前检查到取消，不发布摘要；已成功发布后收到取消，保留完成结果 | 两个 TestOutputCancellation… 测试 |

取消是协作式检查：创建前、每次写入前后、关闭后、改名前检查 context。系统的文件调用不会被强行终止。成功改名是本轮的完成点；之后的取消不会把已发布结果改称“未完成”。

## Failure Mode：怎样主动挑战这些承诺？

| 场景 | 故障如何注入 | 应观察到什么 |
| --- | --- | --- |
| 预测/摘要创建失败 | create 返回错误 | 退出 1、无正式摘要 |
| 预测/摘要写入一半报错 | Writer 先写半段，再返回错误 | 保留部分文件、关闭文件、无正式摘要 |
| 只写一部分却返回 nil | Writer 返回较小的字节数 | 转成 io.ErrShortWrite，不能误报成功 |
| 预测/摘要关闭失败 | 实际关闭临时测试文件，再返回模拟错误 | 不把文件内容完整误认为保存成功 |
| 摘要改名失败 | publish 返回错误 | 预测和临时摘要保留，正式摘要不存在 |
| 输出过程取消 | 在预测/摘要的创建、写入、关闭时 cancel，共六处 | 下一次检查停止流程，无正式摘要 |
| 摘要成功改名后取消 | publish 成功后 cancel | 保持 completed，不能同时声称未完成 |
| 写入和关闭同时失败 | 两个操作返回不同错误 | errors.Is 可以找到两个原因 |

测试使用 t.TempDir 中的真实文件，通过包内 create/publish 函数和 Write/Close 包装器控制错误。没有填满磁盘，也没有依赖文件权限来碰运气。

## 实际 Red → Green

旧流程的测试实际暴露：摘要关闭失败时留下有效的正式摘要、短写被当成成功、输出阶段取消后仍发布，以及写入错误掩盖关闭错误。

修复后统一检查短写和 context，始终关闭文件并合并错误；摘要先写临时文件，成功关闭后才发布。整个改动没有改变检索接口、案例格式或模拟排名。

本页保留 T010/T011 的教学记录。后续已完成完整异常回归与验收，最新结果及交接见 [validation-current.md](validation-current.md)。
