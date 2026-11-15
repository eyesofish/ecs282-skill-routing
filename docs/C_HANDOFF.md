# C 模拟运行器交接

本轮 T001～T016 已完成；实现分支是 `feature/query-rewriting`，[PR #4](https://github.com/eyesofish/ecs282-skill-routing/pull/4) 和 [Issue #2 交接消息](https://github.com/eyesofish/ecs282-skill-routing/issues/2#issuecomment-6886778753) 已发布。已请求 Fan、Serena review，至少一位通过后再合入 main。旧文档 PR #3 已由本 PR 接替并关闭。

## 现在能做什么

读取整份案例 → 检查 → 逐条模拟检索 → 保存结果。普通备注保留，但不进入检索；坏输入整批拒绝；单条失败有记录，后续继续；取消或写盘失败不会留下有效完成摘要。旧结果目录不会覆盖。

38 个顶层测试、170 个子测试通过；格式、go vet、编译和成功/故障演示均通过。证据与限制见 [验证记录](../specs/001-mock-experiment-runner/validation-current.md)。这只完成 C 的模拟运行器，真实检索、评分交接和 DeepSeek 查询改写尚未接入。

## 怎么试

在自己的干净检出目录切到 C 分支，或用 `gh pr checkout` 检出 Issue #2 中的实现 PR。在仓库根目录执行：

```powershell
go mod download
go test ./...
go run ./cmd/runner --input examples/cases.dev.jsonl --output-dir runs/handoff-01 --run-id handoff-01 --retriever mock
```

应看到 3 成功、0 失败。结果在 `runs/handoff-01/predictions.jsonl`，摘要在同目录 `run_config.json`。第二次要换新目录。
再加 `--mock-fail-on-call 2` 并换输出目录，应看到 2 成功、1 失败，第三条仍有结果。精确退出码及更多检查见 [quickstart](../specs/001-mock-experiment-runner/quickstart.md)。

**demo ID 是假的，不能拿来算检索分数。** 不应把模拟记录改成真实检索标记后送去评分。

## Fan：数据已收到，下一步对齐预测格式

已读取 `sijia/dataset` 的提交 `d4f8ed1bc11cfa57d24320554aef002f0a1e433e`，看过第一轮交接说明，并用其中 `data/stage1/dev_cases.jsonl` 的 5 条无答案案例跑过 C：5 条均能读取并完成 mock。
这次没有读取答案、调用评分器或验收整个 A 模块。候选库的版本与读取例子继续供 Serena 建 BM25。

双方分支目前存在下面的格式差异，真实联调前需要共同确定统一输出或转换位置：

| 内容 | 当前 C mock | A 的 contracts/v1/prediction.schema.json |
| --- | --- | --- |
| schema_version | 数字 1 | 字符串 "1.0" |
| 成功状态 | ok | success |
| error | code/message 对象 | 字符串 |
| 失败排名 | 不输出 ranked_skill_ids | 必须输出空数组 |
| 其他字段 | task_id、condition_id、simulated | 不允许额外字段 |
| method | mock | bm25/e5/rrf，仅接受真实方法 |

A 的案例 Schema 也更严格：要求 schema_version 且拒绝扩展；C 接受普通扩展，因此可以读取当前 A 案例，但不能把两份 Schema 当成完全相同。

**请 Fan 和 C 下一轮先一起确认这张差异表。** 本轮没有修改 A 的 Schema，也没有擅自更改已定的 C mock 合同。接真实检索时再落实约定，不能把现在的文件说成“评分器已经能读”。

## Serena：给 C 一个能独立跑的 BM25 例子

请提供 Python 函数及最小调用例子，写清：依赖怎么装、候选库怎么加载、怎么传 query/top_k、返回什么。排名返回候选库原始 skill_id，保持顺序、不要重复。
C 负责 Go/Python 适配；Serena 不需要为这次接入改用 Go、写 HTTP 服务或接 DeepSeek。

## 下一轮怎么接

先对齐预测格式，再由 C 包装 Serena 的 BM25 函数，用 Fan 的 5 条案例跑真实检索，最后交给 Fan 的评分器检查完整性和指标。该轮另写 Spec/Plan/Tasks，不在当前 mock PR 中夹带实现。

请至少一位同学 review 当前 PR 的输入边界、失败行为和运行步骤；有字段冲突直接在 Issue #2 讨论，不必等各自整个模块结束。
