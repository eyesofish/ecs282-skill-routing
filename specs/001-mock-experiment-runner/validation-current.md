# 本轮验证记录：本地模拟实验运行器

**最新状态**：T001～T016 已完成，38 个顶层测试、170 个子测试通过；[PR #4](https://github.com/eyesofish/ecs282-skill-routing/pull/4) 与 [Issue 交接](https://github.com/eyesofish/ecs282-skill-routing/issues/2#issuecomment-6886778753) 已发布，尚未合并。最新完整验收见本页末尾。下面保留实际执行历史，不把早期状态当成当前结果。

## T001：旧测试基线

- 时间：2026-11-14 23:44 UTC。
- 工作目录：`D:\Github\ecs282\ecs282-skill-routing`。
- 分支：`feature/query-rewriting`。
- HEAD：`cd2e878882c1d61422339659c5e066745a2ca8c3`。
- 工具链：`go version go1.27.4 windows/amd64`；go.mod 的兼容目标为 Go 1.22。
- 状态：工作区不干净；Go 实现、测试、go.mod 和多份设计文档尚未提交，因此以上 HEAD 不能单独代表本次被测代码。

执行命令：

```powershell
go version
go test ./... -count=1 -v
```

`-count=1` 强制实际执行测试，不使用上次的成功结果缓存。

结果：退出码 0；两个包的 12 个顶层测试全部通过，包含输入校验的 15 个子测试。

| 包 | 顶层测试数 | 结果 |
| --- | --- | --- |
| cmd/runner | 4 | PASS |
| internal/runner | 8 | PASS |

现有测试覆盖：正常 mock 输出、已有目录保护、单条失败后继续、坏输入拒绝、CLI 参数、请求隔离、结果关联、无效排名、返回切片复制与取消等。通过这些旧测试不代表本轮新需求全部完成。

## T001 检查时发现的差距

- 输入层仍调用 DisallowUnknownFields，普通未知字段会被拒绝；Case 没有完整原始快照。未知字段保留及往返尚未实现，也尚未写新测试观察 Red。
- Schema 依赖、嵌入与执行、精确字段投影、重复 JSON 对象键检查仍待任务落实。
- CLI 的答案字段旧测试使用了缺少必需字段的案例；只能证明该输入被拒绝，不能单独证明“完整合法案例增加答案字段”会被正确拒绝。T008/T013 将补齐这类覆盖。
- 摘要目前直接写到最终文件；临时文件发布及可控写入/关闭失败检查仍待 T010/T011。

## 本次证据

原始日志、运行前 Git 状态与六个 Go/依赖文件的 SHA256 已保存在本机：

`D:\Github\ecs282\work\baseline-20261114-234409\`

- go-test.txt：完整测试输出。
- git-status.txt：运行前未提交改动清单。
- source-hashes.json：go.mod、main.go/main_test.go、runner.go/runner_test.go、mock.go 的内容校验值。

运行后核对以上六个文件内容未变。本次只完成 T001，记录基线并更新任务进度；T002～T016 未执行，未修改业务代码或测试。

## T002 与 T003 第一条测试：已观察 Red

时间：2026-11-14 23:49 UTC。分支和 HEAD 与上述基线相同，新增文件仍在本地工作区。

新增文件：

- `internal/runner/testdata/case-with-note.jsonl`：最小合法案例加一个 source_note。
- `internal/runner/testdata/case-with-extras.jsonl`：含 history 扩展、嵌套值、null、大整数的后续测试样例。
- `internal/runner/testdata/README.md`：说明手写来源和用途。
- `internal/runner/cases_test.go`：TestCasePreservesUnknownFieldRoundTrip。

样例检查：两条新案例及 examples 中三条现有案例，共 5 条，通过 Python Draft202012Validator 的共享 Schema 检查；另检查 UTF-8/无 BOM、对象键不重复、大小限制、约定 Unicode 非空白、case_id 唯一及同 task 不跨 split。现有三条案例的 ID 与 examples/README.md 的来源描述对应；未重新下载上游数据。Go 依赖未增加。

单独运行第一条新测试：

```powershell
go test ./internal/runner -run '^TestCasePreservesUnknownFieldRoundTrip$' -count=1 -v
```

实际结果：退出码 1，错误如下：

```text
LoadCases must accept ordinary source_note: line 1: json: unknown field "source_note"
```

测试先从同一案例中删除 source_note，确认基础案例可以正常加载；再加载原始带备注案例，失败发生在接收普通扩展这一行为上，不是编译或其他必需字段错误。

测试后半段要求 json.Marshal 同一 Case 后，source_note 存在、仍是字符串且值不变。这些断言已写好，但当前在加载阶段就失败，尚未执行到它们；不能称为已证明往返保留。

再次执行 `go test ./... -count=1 -v`：原有 12 个顶层测试及 15 个输入子测试继续通过，唯一失败为新往返测试。整个测试套件当前为 Red，不标为全部通过。gofmt 已用于新增测试文件。

证据目录：`D:\Github\ecs282\work\red-20261114-234903\`，其中 first-red.txt 为单测输出，all-tests.txt 为完整测试输出。运行后核对基线中的六个旧代码/依赖文件内容未变。

进度：T002 完成；T003 只完成第一条失败测试，其他测试尚未补齐，不打完成勾。业务实现未改，尚未进入 Green；按本次教学范围保留失败现场，未提交或推送这个 Red 状态。

## T003～T009：按 Contract / Invariant / Failure Mode 补测试并实现

执行时间：2026-11-15 UTC（本地 America/Los_Angeles 为 2026-11-14）。工作分支与 HEAD 未变，代码仍在未提交工作区。

先补输入正向/负向测试及 CLI 普通扩展测试，再运行旧实现。expanded-red.txt 记录实际行为失败：普通扩展被拒绝、仅大写必需键被接受、重复键未拒绝、嵌套禁止键无法准确定位。已有的整批拒绝、1 MiB 边界和 Reader 故障检查通过，不虚构 Red。测试编写时出现过缺失括号的编译错误，修复后才记录上述行为 Red。

实现：

- 新增 contracts/embed.go，嵌入唯一共享 Schema，sync.OnceValues 只编译一次并禁用后备加载。
- 固定 jsonschema/v6 v6.0.3，间接依赖 x/text v0.14.0；go.sum 记录校验值。初次下载依赖使用网络，没有调用模型 API。
- 新增 cases.go，包含重复键 token 检查、Schema 执行、精确已知字段投影、Unicode 非空白与跨案例规则，以及自有完整快照。
- Case 字段改为包内只读状态，提供访问方法；History 和 MarshalJSON 返回副本，调用方不能修改内部快照。Run 与旧测试相应适配，保留原有行为断言。
- cmd/runner/main.go 与 mock.go 未修改。加强 main_test.go：合法案例加扩展应正常运行；禁止答案字段测试不再依赖缺失必需字段。

最终执行：

```powershell
go test ./... -count=1 -json
go vet ./...
go build -o D:/Github/ecs282/work/loadcases-green-20261115-001121/runner.exe ./cmd/runner
```

结果：25 个顶层测试、111 个子测试全部通过，0 失败；go vet、构建与改动 Go 文件的 gofmt 检查通过。contracts 包通过输入层测试间接执行，不另写重复库实现的测试。仍以 Go 1.27.4 实测；Go 1.22 为源码兼容目标，本轮没有安装该工具链重新验证。

在仓库外、不含运行时 Schema 文件的证据目录直接运行编译后的程序：

| 场景 | 退出码 | 摘要 |
| --- | --- | --- |
| 三条开发案例 | 0 | completed，3 成功、0 失败 |
| 一条带嵌套扩展和大整数的案例 | 0 | completed，1 成功、0 失败 |
| 三条案例，故意让第二次检索失败 | 1 | completed_with_errors，2 成功、1 失败 |

这些模拟运行未配置或调用外部检索/模型；未断开机器网络，因此不把它描述为断网测试。

最后自检追加半条 JSON 与 Reader 故障同时返回的案例，实际发现原始 I/O 错误被 JSON 的 unexpected EOF 掩盖（partial-read-red.txt）。输入层改为在解析记录前检查 Scanner 已收到的读取故障。之后重新执行完整测试、go vet、构建与三个模拟场景；仍为 25 个顶层测试、111 个子测试通过。最终演示文件名带 final- 前缀。

证据目录：`D:\Github\ecs282\work\loadcases-green-20261115-001121\`。包含修改前文件备份、expanded-red.txt、first-green-attempt.txt、final-tests.jsonl、smoke-results.json、可执行文件及各演示输出。每组测试与三问的对应关系见 [input-test-review.md](input-test-review.md)。

剩余限制：输出摘要的临时文件发布和可控文件故障测试仍待 T010/T011；T012～T016 的完整异常回归、验收与发布也未完成。所有测试通过只代表当前已写的测试通过，不等于全部 Spec 验收完成。本次未提交、推送或合并实现。

## T010/T011：文件故障与完成摘要发布

执行时间：2026-11-15 UTC（本地 America/Los_Angeles 为 2026-11-14）。仍在 feature/query-rewriting，代码尚未提交或推送。

先将文件助手从 main.go 抽到 output.go，增加包内 outputOps 的 create/publish 注入点与 runCLIWithOutput 入口。此时保持直接写最终摘要的旧行为，运行 `go test ./... -count=1` 通过，确认抽取未改变已有行为。

随后新增 output_test.go，执行：

```powershell
go test ./cmd/runner -run '^TestOutput' -count=1 -v
```

output-red.txt 记录实际失败：预测/摘要短写仍报告成功、摘要关闭失败仍留下正式摘要、输出阶段取消未阻止发布、缺少临时摘要发布步骤，以及同时发生写入/关闭错误时丢失关闭原因。不是编译错误，也没有人为破坏旧实现。

实现改为预测成功写入并关闭后，写 run_config.json.tmp，成功关闭后再改名为 run_config.json。输出助手检查 context 和短写，始终 Close，使用 errors.Join 保留写入、关闭及取消原因。失败明确打印 Run incomplete，不删除部分文件。

取消以发布前的协作式检查为准；成功改名后视为已完成，不因之后的取消返回“未完成”。已有目录保护继续在 CLI 创建结果目录时执行。

最终验证：

- 输出专项：5 个测试函数、17 个子测试通过，包括 9 类文件故障、2 种完成状态、6 个取消位置，以及发布后取消和双重错误。
- `go test ./... -count=1 -json`：30 个顶层测试、128 个子测试通过，0 失败。
- `go vet ./...`、构建、修改文件的 gofmt 检查通过。
- 编译后的程序处理三条正常案例：退出 0，completed，3 成功；第二次检索故意失败：退出 1，completed_with_errors，2 成功、1 失败。两种情况都没有遗留 .tmp 摘要。
- 再次使用已有结果目录：退出 1，预测与摘要的 SHA256 均未改变。

证据目录：`D:\Github\ecs282\work\output-tdd-20261115-002639\`。包含修改前备份、output-red.txt、output-green.txt、full-tests.jsonl、smoke-results.json、编译产物及演示输出。三问对应表见 [output-test-review.md](output-test-review.md)。

T010/T011 已完成。T012/T013 的完整异常流程回归与 T014～T016 的最终验收、文档交付、实现 PR 仍未完成；不把本次通过等同于整个 C 模块完成。


## T012～T015：完整验收（2026-11-15 UTC / 本地 11 月 14 日）

本次范围仍是 C 的模拟运行器。运行环境 Windows amd64 / Go 1.27.4。

### 测试先行与实现

T012 先补第二条返回无效排名、带部分 ID 的错误、处理中取消等测试。已有正确行为直接通过，记为回归，没有人为制造 Red。
补测“错误文字全为空白”后实际失败：原实现直接保存 err.Error()，违反失败原因非空的合同。随后只增加兜底错误文字，测试转绿；Retriever 及共享格式不变。
T013 先把 mock 构造提取为包内可注入工厂，确认旧测试通过，再增加计数 fake。CLI 仍只允许显式 mock，没有增加用户可选后端。

### 完整检查与演示

| 命令 / 场景 | 实际结果 |
| --- | --- |
| gofmt -l cmd contracts internal | 无输出 |
| go test ./... -count=1 -json | 38 个顶层测试、170 个子测试，0 失败 |
| go vet ./... | 通过 |
| go build -o bin/runner.exe ./cmd/runner | 通过 |
| 三条样例，编译后的 exe | 退出 0；3/0；completed |
| 第二条故障，编译后的 exe | 退出 1；2/1；completed_with_errors；第三条继续 |
| top_k=0，编译后的 exe | 退出 2，无新目录 |
| 完整合法案例后追加坏 JSON，编译后的 exe | 退出 1，无新目录，输入不变 |
| 重用旧结果目录，编译后的 exe | 退出 1，预测与摘要 SHA256 均不变 |
| 32 MiB − 1、恰好 32 MiB、32 MiB + 1 | 前两者成功；后者拒绝且零检索调用 |
| 依赖准备后的模拟运行 | 仓库外执行 exe，关闭 GOPROXY/GOSUMDB，HTTP(S) 代理不可达且未传模型密钥，正常/故障流程均符合预期 |
| A 的第一轮案例读取 | d4f8ed1 的 5 条无答案案例全部通过 C 输入并完成 mock；不读取 gold，不评分 |

CLI 零调用测试还比较运行前后整个临时目录的文件哈希与目录列表，覆盖坏输入、参数错误、旧目录/文件、不可用输入和预取消，不只看返回码。
输出故障测试覆盖创建、部分写入、短写、关闭、摘要发布和取消；保留已有“完成发布后发生取消仍算完成”的规则。

### SC-001～SC-009 对应

| 验收 | 实际覆盖位置 |
| --- | --- |
| SC-001 | TestRunIsolatesRequestAndPreservesIdentity；TestCLIAcceptsExtrasAndPreservesRunMetadata；正常 exe 演示 |
| SC-002 | TestRunSecondFailureKeepsOrderAndContinues；TestCLIFailurePreservesAllCases；第二条故障 exe 演示 |
| SC-003 | cases_test.go 的字段/编码/行大小/重复键/跨案例检查；TestCLIRejectsWholeInputBeforeAnyRetrieval；TestCLIFileSizeBoundary |
| SC-004 | TestRunIsolatesRequestAndPreservesIdentity；TestCaseExactKeysAndRequestIsolation |
| SC-005 | 内嵌 Schema + mock 固定数据；上述不使用外部服务的 exe 演示 |
| SC-006 | TestCLIParameterExitCodesAndZeroCalls；TestCLIRejectsExistingOutputAndUnreadableInput；编译后精确退出码 |
| SC-007 | TestRunSecondFailureKeepsOrderAndContinues；TestCLIInvalidRankingIsCountedAndProcessingContinues |
| SC-008 | output_test.go 的 5 组故障/取消测试；TestRunCancellationDuringRetrievalStopsBeforeThirdCase；TestCLICancellationBeforeAndDuringRetrieval |
| SC-009 | TestCasePreservesUnknownFieldRoundTrip；扩展值、历史扩展、快照与查询隔离测试 |

### 证据、版本与限制

本轮本地原始日志目录：`D:\Github\ecs282\work\runner-finish-20261115`。
包含 t012-regression.txt、t013-regression.txt、empty-error-red.txt、full-tests.jsonl、smoke-green/smoke-results.json。
工作区初次验收仍显示 cd2e878 / code_dirty=true，不能用旧 HEAD 代替本次代码；后续已提交代码的验证单独登记在下节。

未单独验证 Go 1.22、Linux/macOS、操作系统级断网或人工 Ctrl+C；context 取消有自动测试。未测掉电持久化，不承诺 fsync/crash recovery。没有性能指标或实际模型质量结论。
A 的当前案例可读，但预测格式与 C mock 不同，详见 [交接差异表](../../docs/C_HANDOFF.md)。真实 BM25、Go/Python 通信、正式评分交接和 DeepSeek 改写均待下一功能。

## 干净检出复验与可追溯版本

- 实现提交：`31768f5`；同步 origin/main 后为 `eb45916`。
- 首次干净检出发现 Windows core.autocrlf 把 Go 源码变成 CRLF，导致 gofmt 报告差异。新增 `.gitattributes` 固定 Go 文件、go.mod/go.sum 为 LF，提交 `b26374a2d99ef2c4d76775cb089910e44280e25a`。未改业务规则。
- 在新 worktree `D:\Github\ecs282\work\verify-c-mock-lf` 检出 b26374a，gofmt 无输出、38 个顶层测试和 170 个子测试通过、go vet 与构建通过。此前依赖下载及 go mod verify 也通过。
- 在仓库外目录运行该干净构建，正常 3/0 退出 0、第二条故障 2/1 退出 1、参数错误退出 2、坏输入和旧目录退出 1；输入/旧文件不变。A 的 5 条案例完成 mock。正式摘要记录上述完整 revision，`code_dirty=false`。
- README / quickstart / C_HANDOFF 的正常、故障和 go run 命令已实际运行；预期故障命令的退出 1 单独核对，未将其误记为验收失败。
- 记录在同一证据目录的 `clean-final-tests.jsonl` 与 `smoke-clean/smoke-results.json`。之后交接文档提交不改变上述被测 Go 源码、Schema 或 go.mod/go.sum。
- 初次提交时只完成本地验收，未包含工作区中的 `.github/` 配置；后续用户确认该配置已完成本地与语法检查，并要求补入同一个实现 PR，见下节。


## T016：实现 PR 与交接

- [实现 PR #4](https://github.com/eyesofish/ecs282-skill-routing/pull/4) 已发布到 main 的待审 PR，当前不合并；已请求 Fan-1988 与 serena-0 review。
- [Issue #2 交接消息](https://github.com/eyesofish/ecs282-skill-routing/issues/2#issuecomment-6886778753) 已发出并读回核对：确认收到 Fan 的 5 条案例，列出预测格式差异；请 Serena 提供 BM25 函数、依赖与调用例子，C 负责适配。
- 早期文档草稿 PR #3 已由 #4 接替并关闭；长期分工 Issue #2 保持开启。
- T001～T016 全部打勾代表本轮模拟实现、验收及交接完成，不代表团队 review 已完成，也不代表真实检索或整个 C 模块完成。

## CI 配置补入 PR #4

用户已确认本地检查与 CI 配置语法检查通过。本次将 `.github/workflows/go-ci.yml`、`.github/scripts/smoke-runner.ps1` 和说明一并补入实现 PR #4；未修改业务实现或共享接口。
矩阵为 Ubuntu + Go 1.22.x、Windows + Go stable，执行格式、依赖、测试、vet、编译以及编译程序的成功/故障冒烟检查。已通过 GitHub API 确认 checkout@v7 和 setup-go@v7 标签可用。
配置提交前尚未在 GitHub Actions 实际运行；远端结果以本页后续记录及 PR Checks 为准。本地检查通过不能代替远端结果。

### GitHub Actions 实跑结果

2026-11-15 UTC，[运行 43659867461](https://github.com/eyesofish/ecs282-skill-routing/actions/runs/43659867461) 在提交 `78ad8af5b4a69ceea2f81fd6f66d9ee048fcc461` 上完成，整体 success：

| 检查 | 实际 Go / 平台 | 结果 |
| --- | --- | --- |
| Go checks (ubuntu-latest, 1.22.x) | go1.22.12 linux/amd64 | 全部通过，50 秒 |
| Go checks (windows-latest, stable) | go1.27.4 windows/amd64 | 全部通过，1 分 32 秒 |

两组均通过 gofmt、依赖下载/校验、go test、go vet、构建和编译程序冒烟。远端日志分别记录 `PASS ci-fail-0: exit=0 status=completed records=3` 与 `PASS ci-fail-2: exit=1 status=completed_with_errors records=3`。
因此，前面“未验证 Go 1.22 / Linux”的限制已由本次实跑补齐；macOS、操作系统级断网、人工 Ctrl+C、掉电恢复及真实模块联调仍未验证。后续文档提交以 PR Checks 对应的新运行状态为准，不能拿本次成功代替后续提交的结果。
