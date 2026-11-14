# Implementation Plan：本地模拟实验运行器

**实际 Git 分支**：`feature/query-rewriting`
**功能目录**：`001-mock-experiment-runner`
**日期**：2026-11-14
**依据**：[spec.md](spec.md)
**状态**：本轮设计与 tasks 已整理，尚未修改实现或执行本轮 TDD。

## Summary

这轮把 C 的“读取案例 → 检查 → 模拟检索 → 保存”设计清楚。保留现有 Go 编排和 mock，修改输入层以支持普通未知字段的接受、保留及重新序列化，同时继续拒绝已知答案字段和不合法案例。

案例使用 JSONL；共享 JSON Schema 定义字段合同，Go 校验库执行合同。未知数据保存在只读案例快照中，业务只读取明确的已知字段。当前调用在同一个 Go 进程内，不接 Python、DeepSeek、真实检索或评分器。

建议先读本页的“程序分工”“输入处理”“测试安排”，具体字段和取舍分别见 [data-model.md](data-model.md) 与 [research.md](research.md)。

## Technical Context

| 项目 | 本轮选择 |
| --- | --- |
| Language/Version | Go 1.22 兼容目标；本机已安装 Go 1.27.4 |
| Primary Dependencies | 标准库；计划固定 jsonschema/v6 v6.0.3，尚未修改 go.mod/go.sum |
| Storage | UTF-8 JSONL 案例/预测、JSON 运行摘要；无数据库 |
| Schema | Draft 2020-12，单一源文件为根目录 contracts/case.schema.json |
| Testing | Go testing；输入单测、编排单测、CLI 文件验收；Schema 合同检查 |
| Target Platform | 首先 Windows amd64；使用平台无关路径处理 |
| Project Type | 命令行程序；同步、顺序处理 |
| Performance Goals | 处理三条开发样例；没有预设吞吐量或延迟指标，不以校验性能为本轮优化目标 |
| Constraints | 输入最多 32 MiB、单行最多 1 MiB；演示运行离线，无模型/GPU/密钥依赖 |
| Scope | C 的 Query Only + 显式 mock；不代表整个 C 模块已完成 |

## 程序分工

| 部分 | 负责什么 | 不接收什么 |
| --- | --- | --- |
| cmd/runner | 参数、文件大小、输出目录、完成摘要、退出码 | 不决定如何改写或检索 |
| 输入加载层 | 编码与对象检查、Schema、保留原始案例、已知字段视图、跨案例校验 | 不修补输入 |
| Run | 按输入顺序调用检索器，关联结果并记录单条失败 | 不读取未知字段作为查询 |
| mock | 返回固定演示排名，或在指定调用次序报错 | 不接收 Case、历史、任务编号或答案 |

`Retriever.Retrieve(context, query, topK)` 保持现有边界。mock 与正式候选库无关，继续使用 demo ID。

## 输入处理

1. CLI 限制整个文件大小；LoadCases 逐行检查 UTF-8、行大小和单个 JSON 对象。
2. 转换成 map 前，以 token 扫描拒绝各层重复对象键；按解码后的键名比较。
3. 用共享 Schema 校验必需字段、类型、枚举、禁止答案键。校验使用 json.Number，不先把数字转换成 float64。
4. 从精确名称的键提取已知字段，检查全空白；复制原始行作为只读快照。业务不能按忽略大小写的 struct 解码规则重新解释整条输入。
5. 检查 case_id 唯一、同一 task_id 不跨 dev/test。任何一条不合格，返回整批错误，不检索、不创建本次结果目录。
6. 全部通过后运行。重新序列化同一 Case 使用快照，保留顶层、history 消息及嵌套扩展；不自动把这些内容写进预测。

`current_request` 仅检查非空白，不自动 trim 或改写正文。文件头 BOM 和空行作为既有读取兼容项保留；A 正常交付仍是一行一个对象、无 BOM 的文件。

共享 Schema 通过未来的 `contracts/embed.go` 编入程序；启动时编译一次并禁用后备 Schema 加载。第一次安装 Go 依赖可联网，演示运行不联网。

## 错误和输出

| 情况 | 行为 |
| --- | --- |
| 参数、输入不合格或输出目录已存在 | 检索前退出；旧文件与输入不变 |
| 某条模拟检索失败或排名无效 | 该条记录 error，继续后续案例 |
| 取消、创建/写入/关闭文件失败 | 停止并报告未完成，不发布完成摘要 |
| 全部成功 | predictions.jsonl + run_config.json，status=completed，退出 0 |
| 全部处理完但有失败 | 同样保留每条记录，status=completed_with_errors，退出 1 |

结果目录独占创建。预测文件写入并成功关闭后，摘要写到同目录临时文件，成功关闭后再发布为 run_config.json；发布失败按未完成处理。消费者只认可可解析且状态完整的摘要。保留部分文件供排查，不自动删除或覆盖旧结果。

输出包含既有运行编号、案例编号、任务编号、条件、策略、模拟方法、排名或错误。具体字段见 [数据结构](data-model.md) 和 [CLI 合同](contracts/cli.md)。

## Project Structure

下列带“计划新增”的实现文件尚不存在；本轮只交付设计文件和 Schema。

```text
contracts/
  case.schema.json                 # 本轮新增的共享可执行合同
  embed.go                         # 计划新增：将合同嵌入 Go 二进制
cmd/runner/
  main.go, main_test.go             # 保留 CLI；适配输入与摘要发布
  output.go, output_test.go         # 计划新增：文件助手与可控故障验证
internal/runner/
  runner.go, runner_test.go         # 保留编排与结果规则
  cases.go, cases_test.go           # 计划新增：输入层及往返测试
  mock.go                          # 保留固定演示检索
  testdata/                        # 计划新增：完整合法的扩展字段测试样例
specs/001-mock-experiment-runner/
  spec.md, plan.md, research.md, tasks.md
  data-model.md, quickstart.md
  contracts/cli.md, contracts/cases.md
```

输入相关类型和逻辑可以从 runner.go 移到 cases.go；这是同一 package 内的整理，不创建服务或额外业务层。Schema 是单一源文件，文档只链接它，不再保存一份运行时副本。

文件助手可从 main.go 抽到 output.go，以包内最小函数注入点控制创建、写入、关闭和发布失败；CLI 测试可替换检索入口以计数。先确认行为不变，再为新规则写失败测试。不引入通用文件系统框架。

## 测试安排：从验收例子推导

| Spec 验收 | 测试层次和观察点 |
| --- | --- |
| SC-001 | 编排单测检查顺序、标识、演示排名；CLI 验证三条结果与摘要 |
| SC-002 | fake 检索器令第二条失败，检查第三条继续；CLI 故障演示 |
| SC-003 | 合同和跨案例单测；完整合法案例只增加一个错误，检查原因、位置、整批返回失败；CLI 不创建输出 |
| SC-004 | recording retriever 观察只收到原始 current_request 和 topK |
| SC-005 | 依赖已准备后离线运行三条演示，不使用 A/B 服务或模型 |
| SC-006 | CLI 参数、未知模式和已有目录检查 |
| SC-007 | fake 返回空、重复或超量排名，检查单条失败与后续继续 |
| SC-008 | context 取消、可控写入/关闭故障，检查未完成与无完成摘要 |
| SC-009 | Case 解码再编码的未知字段往返测试；扩展内容不改变检索请求 |

第一轮 TDD 就做 `TestCasePreservesUnknownFieldRoundTrip`：
合法案例增加 source_note → LoadCases → json.Marshal 同一 Case → 检查字段和值仍存在。
当前代码预计在解码时失败；实现阶段先实际运行并确认 Red，再修改输入层，然后重跑相关测试并整理代码。本轮没有编写、执行这条测试，不能把预期失败当作已观察的 Red。

之后覆盖 history 消息扩展、大整数/嵌套 JSON/null、已知键的大小写旁路、重复对象键及五个答案键。旧答案测试要使用完整合法案例，避免仅因缺字段而“碰巧通过”。不对模型质量做单元测试，本轮也不调用模型。

## 现有实现与新设计的差异

- DisallowUnknownFields 仍拒绝普通扩展，Case/Message 尚不保存原始数据。
- 答案字段目前依赖“全部未知字段拒绝”，需要由共享 Schema 单独表达。
- 依赖、Schema 嵌入、精确字段投影及重复对象键检查尚未落实。
- [tasks.md](tasks.md) 已按本次设计重建，所有项尚未执行。2026-11-13 的 validation.md 继续保留；新执行结果另写 validation-current.md，不把旧验证当作本次完成证据。

## Constitution Check

依据工作草案 [Constitution](../../.specify/memory/constitution.md)。设计前和设计后均核对：

- 通过：A 清理数据、B 检索、C 编排的职责保持；共享合同在草稿 PR / Issue 中征求反馈。
- 通过：输入快照不进入检索；禁止答案键与明确的查询白名单共同约束。
- 通过：mock 显式选择、结果标明模拟、不输出实验分数。
- 通过：先为新增行为观察失败测试，再实现；不伪造已完成验证。
- 通过：输入/代码/参数可追溯；不覆盖已有结果，失败记录不消失。
- 通过：本轮不接真实模型、Python 服务或评分器。

工作草案和共享接口尚未获得 A/B 全部确认；这里的“通过”是 C 本轮设计自检。

## Complexity Tracking

无 Constitution 例外。新增一个 Schema 校验库和一个嵌入合同的包，理由见研究 D2；本轮不增加数据库、并发池或 RPC 服务。
