# Tasks：C 的本地模拟实验运行器

**日期**：2026-11-14。**状态**：T001～T016 已完成；[实现 PR #4](https://github.com/eyesofish/ecs282-skill-routing/pull/4) 已提交，[Issue #2 已交接](https://github.com/eyesofish/ecs282-skill-routing/issues/2#issuecomment-6886778753)。等待至少一位同学 review 后再合入 main。

**依据**：[spec.md](spec.md)、[plan.md](plan.md)、[data-model.md](data-model.md)、[research.md](research.md)、[案例合同](contracts/cases.md)、[CLI 合同](contracts/cli.md)、[开发规则](../../.specify/memory/constitution.md)。

只安排 C 的本次功能：读取案例 → 检查 → 模拟检索 → 保存结果。A 的数据清理和评分、B 的检索算法，以及 C 后续的真实检索接入和 DeepSeek 改写，都不在本轮任务里。

现有代码已经实现了一部分行为，继续复用。旧清单的勾选不代表新需求已通过；本轮按实际验证逐项打勾。旧 validation.md 保留，新结果见 [validation-current.md](validation-current.md)。

## 怎么看、怎么做

- 每项都有验证方式；不要求“一项任务对应一个 UT”。一个行为可能需要 UT 和 CLI 集成测试，准备样例或更新文档则用文件检查、实际运行来验证。
- 新增或修正核心行为：先写测试、实际看见因目标行为失败，再做最小修改，最后整理代码。编译错误不算行为测试的 Red。
- 已有行为的测试若直接通过，记录为回归验证，不故意破坏代码制造 Red。缺少覆盖时补测试。
- [US1]、[US2] 对应 spec 的两个用户故事；[P] 表示满足前置条件后，可与下文指定的另一项并行，并非所有 [P] 都能同时开工。
- 默认由 C 顺序执行。未来若请人或 agent 帮忙，先明确文件归属；写同一文件的任务顺序做。
- 所有路径相对仓库根目录。任务完成时记录验证命令和结果，再打勾；未执行的命令不写“通过”。

## Phase 1：Setup——确认起点

- [x] T001 检查 `go.mod`、`cmd/runner/main.go`、`internal/runner/runner.go` 和现有测试；运行 `go version`、`go test ./...`，在 `specs/001-mock-experiment-runner/validation-current.md` 记录分支、提交、未提交改动及基线结果。验收：明确哪些是现有行为、哪些尚未实现；基线失败先定位，不把它混成本轮新增测试的 Red。不为此准备工作额外写 UT。

## Phase 2：Foundational——准备共同使用的样例

- [x] T002 在 `internal/runner/testdata/case-with-extras.jsonl` 准备完整合法的案例（含普通备注、history 消息扩展、嵌套值和大整数），在 `internal/runner/testdata/README.md` 说明用途；核对 `examples/cases.dev.jsonl` 的三条开发样例及 `examples/README.md` 的来源。依赖 T001。验收：对照 `contracts/case.schema.json` 与案例合同检查，无五个禁止答案键；后续非法输入由合法案例只改一项得到，不依赖缺字段碰巧失败。此处只准备数据，不修改加载器。

T002 实际另准备了 `internal/runner/testdata/case-with-note.jsonl`：只比最小合法案例多一个 source_note，供第一条 TDD 练习使用；复杂扩展样例留给后续测试。

## Phase 3：US1——一次处理几条请求（P1，首个可演示版本）

**目标**：普通扩展字段能接收并保留；三条有效案例能生成模拟结果和摘要。

**独立验收**：无需 A/B 或模型，处理三条案例得到三条有序、明确标为模拟的记录和 3 成功、0 失败的摘要；同一案例重新序列化仍保留扩展；检索只收到原始 current_request 和 topK。

### 先写测试

- [x] T003 [P] [US1] 在 `internal/runner/cases_test.go` 先写并单独运行 `TestCasePreservesUnknownFieldRoundTrip`：完整合法案例增加 source_note，经 LoadCases、json.Marshal 后字段和值仍在。再覆盖顶层/history/嵌套扩展、大整数、null、多行缓冲区复用、返回字节不能修改内部快照，以及 current_request 与 CURRENT_REQUEST 同时存在时只读前者。依赖 T002；可与 T004 并行。验收：记录第一条测试实际失败的原因，其余新增断言可编译且能指出具体行为；不把数值转成 float64 后再比较精度。
- [x] T004 [P] [US1] 在 `cmd/runner/main_test.go` 补齐三条正常案例（含普通扩展）的 CLI 集成测试，检查预测顺序、约定标识、mock 标记、排名数量、摘要统计、原始输入 SHA256、参数、代码版本字段和 UTC 时间；额外字段不自动进入预测。依赖 T002；可与 T003 并行。验收：新增扩展案例在旧实现上因拒绝扩展而失败，原有已通过行为作为回归保留；code_revision 无法获知时允许已有 unknown 表示，code_dirty 无法确定时为 null。

T003～T009 进度：本次把同一个输入入口的正向与负向测试一起补齐，先观察 Red，再执行 Schema、只读快照和精确键名实现；最终回归通过。原先依赖图仍说明功能依赖，但 T008 的测试编写提前与 T003 一起进行，T006/T009 的实现作为同一组完成。完整证据见 validation-current.md，三问与测试对应见 [input-test-review.md](input-test-review.md)。

### 再实现并接通

- [x] T005 [US1] 在 `go.mod`、`go.sum` 固定 `github.com/santhosh-tekuri/jsonschema/v6 v6.0.3`，在 `contracts/embed.go` 嵌入同目录 case.schema.json；注册资源后 UseLoader(nil)，只编译一次，不另复制 Schema。依赖 T003、T004。验收：依赖可解析、包可构建；后续输入测试实际经过这份 Schema。允许此时下载依赖，模拟运行不访问远程 Schema；不为依赖声明本身强行新增 UT。
- [x] T006 [US1] 在 `internal/runner/cases.go` 实现 Schema 校验、精确键名的已知字段视图、复制且只读的完整案例快照与同一 Case 的重新序列化；从 `internal/runner/runner.go` 移出对应输入逻辑，必要时适配现有测试的案例构造。依赖 T005。遵守“其他普通字段：接受并保留”和“current_request：必需、非空白字符串，正文不修改”；Schema 数字用 json.Number，不能再次用忽略大小写的整对象 struct 解码覆盖已知字段。验收：T003 的全部断言通过，旧输入校验不放宽；保留 JSON 值，不要求字节格式相同。
- [x] T007 [US1] 在 `internal/runner/runner_test.go` 用 recording retriever 先补齐查询隔离与结果关联断言，再按需要适配 `internal/runner/runner.go`、`cmd/runner/main.go`；保留 `internal/runner/mock.go` 的固定 demo 池及现有 Retriever 边界。依赖 T006。验收：只传 current_request 与 topK，历史、ID、快照、扩展均不进入检索；预测保留 schema_version=1、strategy=query_only、method=mock、simulated=true；mock 返回前 min(top_k,3) 项，T004 与现有回归均通过。

**检查点**：完成 T007 后可以演示 US1，但还不能宣布本轮功能全部完成。

## Phase 4：US2——失败也留下清楚的记录（P2）

**目标**：坏输入整批拒绝；单条检索失败继续；取消或写盘失败不伪装成完整运行；旧结果不被覆盖。

**独立验收**：坏输入时零检索、零新结果、输入不变；第二条检索失败后第三条照常处理；取消或文件失败时非零退出且无有效完成摘要；已有目录内容保持不变。

### 输入这一组：测试 → 实现

- [x] T008 [P] [US2] 在 `internal/runner/cases_test.go` 补齐非法输入的表驱动测试，以完整合法案例每次只改一项：缺失/null/类型错误/全 Unicode 空白、非法枚举、空或损坏文件、UTF-8、行大小边界、重复键（含转义后同名及嵌套键）、重复 case_id、同一 task_id 跨 dev/test、只有大写已知键；五个禁止键分别覆盖根、history、嵌套对象和数组内对象，普通字符串含这些单词则允许。依赖 T007；可与 T010 并行。逐项约束原文及边界见下表。验收：错误可定位到物理行/字段/案例，整批失败不返回可继续运行的部分案例；文件头 BOM、空行兼容仍有正例。
- [x] T009 [US2] 在 `internal/runner/cases.go` 落实或修正 UTF-8/1 MiB 行限制、转换为 map 前的重复键 token 检查、Schema 错误定位、Unicode 非空白和跨案例检查；保持 `internal/runner/runner.go` 的调用约定。依赖 T008；可与 T011 并行，但不与 T012 同改 runner 文件。验收：T008 与 T003 同时通过，禁止键规则来自共享 Schema，不另维护一份 Go 名单；不修补、不跳过输入。

### 输出这一组：测试 → 实现

- [x] T010 [P] [US2] 在 `cmd/runner/output_test.go` 编写可控文件故障测试，覆盖预测和摘要的创建/写入/关闭失败、摘要发布失败及输出阶段取消。必要时先把 `cmd/runner/main.go` 的文件助手等行为不变地抽到 `cmd/runner/output.go`，增加包内最小函数注入点，并确认旧测试仍通过；之后针对尚未实现的完成标记规则观察失败。依赖 T007；可与 T008/T009 并行。验收：失败不留下有效完成摘要，保留部分文件供排查；不用填满磁盘或只靠操作系统权限碰运气。测试编译失败不算 Red。
- [x] T011 [US2] 在 `cmd/runner/output.go`、`cmd/runner/main.go` 实现“预测成功写入并关闭 → 同目录临时摘要成功写入并关闭 → 发布 run_config.json”，传播创建/写入/关闭/发布错误并检查取消。依赖 T010；可与 T009 并行。验收：T010 通过，失败非零退出、不发布完成摘要；保持独占创建结果目录，不删除或覆盖旧输出。不增加通用文件系统框架。

T010/T011 进度：文件助手先做行为不变的抽取；故障测试实际观察 Red 后，实现临时摘要发布、短写检查、协作式取消与错误保留，专项及完整回归通过。三问对应见 [output-test-review.md](output-test-review.md)，实际日志见 validation-current.md。

### 汇合后验证完整失败流程

- [x] T012 [US2] 在 `internal/runner/runner_test.go` 核对并补齐第二条检索失败、空排名/空 ID/重复 ID/超过 topK、调用前与处理中取消的回归；有缺口先写失败断言，再最小修改 `internal/runner/runner.go`。依赖 T009。验收：单条失败有 error.code/message 且不带成功排名，后续继续且顺序不变；取消停止，保留既有返回切片复制行为。已有通过的规则不重写。
- [x] T013 [US2] 在 `cmd/runner/main_test.go` 补齐整批拒绝、32 MiB 文件边界、空白 run_id、非正 topK、未选 mock/未知模式或参数、负故障次数、已有目录和取消/文件失败的 CLI 集成检查；需要时为 `cmd/runner/main.go` 增加包内最小可替换检索入口，用计数 fake 证明预检失败时调用为 0。依赖 T009、T011、T012。验收：坏输入/旧目录时输入和旧文件字节不变、无新结果；全部成功为 completed/退出 0，全部处理且有失败为 completed_with_errors/退出 1，参数错误退出 2，其他运行失败退出 1；失败场景不被误报为 completed。

T008 必须覆盖的字段约束（引自 data-model.md；结构规则执行共享 Schema）：

| 字段/范围 | 原文约束 |
| --- | --- |
| case_id | 必需、非空白字符串，文件内唯一 |
| task_id | 必需、非空白字符串；同任务不能跨 dev/test |
| split | 必需，dev 或 test |
| condition_id | 必需、非空白字符串 |
| current_request | 必需、非空白字符串，正文不修改 |
| history | 必需数组，允许 []，不接受缺失或 null |
| history.role | 必需，user 或 assistant |
| history.content | 必需、非空白字符串 |
| 编码与边界 | UTF-8、每条物理行不超过 1 MiB、文件不超过 32 MiB；单行一个对象；兼容文件头 BOM 和空行。 |
| 答案键 | 禁止键为 skill_names、gt_skill_ids、core_gt_ids、relevance、answer，区分大小写。 |

行上限由 T008/T009 验证，文件上限由 T013 验证；测试包含恰好上限和超过上限，扩展字段计入。Unicode 空白集合以 [案例合同](contracts/cases.md) 为准，检查不修改文本。

## Phase 5：Polish——验收与交付

- [x] T014 对本轮改动执行 gofmt 检查、`go test ./...`、`go vet ./...`、`go build -o bin/runner.exe ./cmd/runner`，运行 `specs/001-mock-experiment-runner/quickstart.md` 的成功和第二条失败演示；依赖已下载后检查演示无需外部服务。依赖 T013。把命令、真实结果、代码版本与 SC-001～SC-009 覆盖位置写进 `specs/001-mock-experiment-runner/validation-current.md`；用编译后的 exe 核对精确退出码，不能拿 go run 的包装退出码代替。验收：全部检查通过，未测项目明确列出，不覆盖历史 validation.md。
- [x] T015 根据已完成实现更新 `README.md`、`docs/LOCAL_DEVELOPMENT.md`、`specs/001-mock-experiment-runner/quickstart.md` 与该目录 `contracts/cases.md` 的实现状态；核对 `docs/C_HANDOFF.md` 的操作步骤。依赖 T014。验收：在 C 实现分支按文档可运行，路径和命令正确，说明这是 mock、不评分；文档检查和演示足够，不额外造 UT。只有本轮全部验证通过后才更新 spec/plan 的实现状态。
- [x] T016 按 `docs/C_HANDOFF.md` 准备 C 的实现 PR，明确包含哪些任务、运行命令、验证结果、限制，并在 GitHub Issue #2 更新实际进度及下一次对接事项。依赖 T015。验收：PR 链接和提交版本可访问，A 知道交案例给谁、B 知道交检索函数和示例给谁；不把演示排名交给 A 算正式指标，不把本功能完成写成整个 C 完成。按 `docs/DEVELOPMENT_WORKFLOW.md` 等至少一位同学 review 后再合入 main；不等待 A/B 全部模块开发完才发起交接。

## 依赖与并行

```text
T001 → T002 → (T003 与 T004 可并行) → T005 → T006 → T007 [US1 可演示]
                                                       ↓
                         ┌─ T008 → T009 → T012 ─────────┐
                         └─ T010 → T011 ────────────────┤
                                                        ↓
                                      T013 → T014 → T015 → T016
```

US2 在 US1 的稳定输入/编排接口上补失败行为，不能无视这个依赖。US2 的验收可单独运行，但使用同一个运行器。

**US1 并行例子**：T002 完成后，一人只改 cases_test.go（T003），另一人只改 main_test.go（T004）。都使用现有 LoadCases/runCLI 入口；测试汇合后再改输入实现。不在测试还变动时同时修改它依赖的函数接口。

**US2 并行例子**：T007 完成后，输入组负责 cases.go/cases_test.go 及必要的 runner.go 调整（T008→T009），输出组负责 output.go/output_test.go/main.go（T010→T011）。若发现必须改对方文件，先结束并行、明确归属，再继续；T012 不与 T009 同改 runner.go。T013 在两组汇合后做。

## 验收对应关系

| Spec | 主要任务 | 验证方式 |
| --- | --- | --- |
| SC-001 | T004、T007、T014 | 编排 UT + CLI 文件集成 + 演示 |
| SC-002 | T012、T013、T014 | 故障 fake + CLI 集成 |
| SC-003 | T008、T009、T013 | 输入 UT/合同检查 + 零调用及无新输出检查 |
| SC-004 | T007 | recording retriever UT |
| SC-005 | T014 | 准备依赖后的离线模拟演示 |
| SC-006 | T013 | CLI 参数/旧目录集成 |
| SC-007 | T012、T013 | 无效排名 UT + 失败统计集成 |
| SC-008 | T010～T014 | 可控文件故障、context 取消 + CLI 集成 |
| SC-009 | T003、T006、T007 | 未知字段往返和输入隔离 UT |

## 实施顺序与提交

第一次练习从 T001、T002、T003 开始，先一起看一条测试为什么失败，再进入实现。最初按教学节奏逐项执行；用户随后设置 goal，明确授权自动完成 T012～T016 并提交交接。

T001～T007 是首个可演示版本；T008～T014 补齐可靠性并验收；T015～T016 交接。一个 PR 可以包含多个相关任务，测试与最小实现通常一起提交为可用版本，不要求每个任务一个 PR。范围小、能独立验收时可以提前合并，不必等整个 C 模块做完。

本轮 16 项：准备 2 项、US1 5 项、US2 6 项、验收交付 3 项。拆分的目的，是让每一步可理解、可检查；并行只在确实互不阻塞时使用。
