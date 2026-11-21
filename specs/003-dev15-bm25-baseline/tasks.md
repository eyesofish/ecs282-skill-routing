# Tasks: 15 题 Query Only BM25 联调基线

**分支** `003-dev15-bm25-baseline` · **计划版本** `c927b2b`

[规格与验收标准](spec.md) · [实施计划](plan.md) · [移植来源](research.md) · [数据模型](data-model.md) · [命令合同与固定指纹](contracts/baseline-cli.md) · [复现指南](quickstart.md)

每项任务都有自己的 UT 命令和可观察的断言。新增行为先写测试，用小夹具看到预期失败，再实现并跑绿；显式标为 RED 的任务与其后对应的实现一起形成可提交的绿色版本。已有 C 测试随源文件复用。所有命令从仓库根目录执行，Python 单测按类或方法精确选择，执行时应看到实际测试项。临时目录、模拟子进程和合成答案可用于 UT；真实资产验收见 T015。

## 阶段 1　移植与命令入口

- [X] T001 [P] 从 C 快照 `16b4129e638844aa9356cdfcb933dd9e3b19053f` 按 [research.md](research.md) 的清单移入 `go.mod`、`go.sum`、`cmd/runner/`、`internal/runner/`、`contracts/embed.go`、`contracts/case.schema.json`、`tests/test_bm25_bridge.py` 和 `examples/cases.dev.jsonl`，保留 A 的 `contracts/v1/`。
  - **UT** `go test ./cmd/runner -run '^TestIdentifyBM25UsesActualCandidateAndTokenizerBytes$' -count=1 -v`。复用现有测试，断言记录的指纹来自实际候选与 tokenizer 字节。另跑桥接回归 `python -m unittest -v tests.test_bm25_bridge.BridgeTest`，检查单次初始化和单题失败后继续处理。
- [X] T002 [P] 在 `scripts/integration/run_dev15_bm25.py` 接受合同的四个路径参数，解析绝对路径，独占创建运行根目录并保留尚未创建的 `runner/` 子路径供 C 使用。测试放在 `tests/test_dev15_bm25.py`。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.WorkspaceTests`。含空格的路径解析正确；空的新根目录可用；现存目录即使为空也拒绝；预置的哨兵文件内容不变。

## 阶段 2　两路检索共用的输入预检

- [X] T003 在 `scripts/integration/run_dev15_bm25.py` 按固定 SHA-256 验证案例文件原始字节，再确认 15 个唯一 `case_id`，全部为 `split=dev`、`condition_id=no-history`、`history=[]`。核对 A 的评分代码、v1 合同及 dev gold 的版本归属；答案内容仅由评分器解析。新增 `tests/test_dev15_bm25.py` 的题集测试。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.CohortTests`。正式案例应通过。删去一题或替换一个题号应触发固定题集检查。另用合成案例分别引入重复题号、`split=test`、错误的 `condition_id` 和非空历史，每个反例都须命中相应的语义检查。修改 A 的评分文件应触发版本检查。
- [X] T004 在 `scripts/integration/run_dev15_bm25.py` 按[资产合同](contracts/baseline-cli.md)核对 Hard 库条数、字节指纹与原始 ID，B 提交 `e37ffff` 及 `skill_retrieval/` 状态，五个 tokenizer 文件的固定指纹。预检结果供两路调用和最终证据使用。测试放在 `tests/test_dev15_bm25.py`。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.AssetTests`。用小库分别测试条数不符、行序互换、重复 ID、空字符串 ID 和非字符串 ID。测 ID 规则时让夹具字节与测试摘要匹配，确保断言命中 ID 错误。另测缺文件、tokenizer 内容变化、多出 `added_tokens.json`、B 提交错误或包被改动均失败。五个文件正确且仅增加下载工具缓存元数据时应通过。

## 阶段 3　US1 可评分的真实预测（P1，最小可用交付）

**独立验收**　用 C 产生预测，直接交 A 严格评分。要求成功 15/15，每题 20 个不同的库内 ID，报告含四项有限指标。此阶段可独立验证 SC-001、SC-003。

- [X] T005 [US1] 先在 `tests/test_dev15_bm25.py` 写 C 调用与 A 评分的合同 UT。使用临时目录、可控的子进程返回值和本轮输出文件，分别改变退出码、输出身份及报告字段。
  - **UT（RED）** `python -m unittest -v tests.test_dev15_bm25.RunnerStageTests tests.test_dev15_bm25.StrictScoreTests`。至少让“C 输出标为模拟”和“A 退出 0 但只收到 14 份预测”分别暴露缺失行为。T006、T007 分别跑绿这两组测试。
- [X] T006 [US1] 在 `scripts/integration/run_dev15_bm25.py` 从集成仓库构建 C，在临时构建路径启动可执行文件；按合同传入新 `runner/`、本次 ID、当前解释器、原始案例和固定资产。读取实际发布的 `predictions.jsonl`、`query-audit.jsonl`、`run_config.json`。核对方法、策略、top 20、运行与输入身份、池大小、完成状态及 `simulated=false`。保留 C 已发布的失败行。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.RunnerStageTests`。捕获参数列表，检查含空格路径保持单个参数、gold 路径未传给检索。覆盖正确完成、构建失败、部分失败和缺摘要；退出 0 配上其他运行的摘要也应失败。
- [X] T007 [US1] 在 `scripts/integration/run_dev15_bm25.py` 调用主线 `src/evaluation/evaluate_predictions.py` 对应的模块入口，传 C 实际落盘的预测、独立 gold、同一 Hard 库和 `--incomplete-policy error`，保存原样 `evaluation.json`。检查退出码、运行身份、`complete`、`validation_errors`、全部计数和四项有限指标。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.StrictScoreTests`。正确报告通过；逐项改变 run ID、策略、方法、严格策略、成功或异常计数、任一指标为缺失/NaN/Inf，或进程失败且无报告，均判失败。补合成预测反例，覆盖重复题、19 个 ID、重复 ID、库外 ID 及合法错误行（空排名、非空原因），验证 A 的完整性结果。

## 阶段 4　US2 独立直调与排名对照（P1）

**独立验收**　倒序保存 15 行参考文件应得 15 个题对、300 个位置、零差异；只交换一题第 19、20 名，必须指出题号、第 19 名及两侧 ID。

- [X] T008 [P] [US2] 在 `scripts/integration/reference_bm25.py` 实现 B 直调；先在 `tests/test_dev15_bm25_reference.py` 写接口 UT。独立进程从选定 B 检出调用一次 `SkillSearch.from_paths(..., cache_dir=None)`，每题以原始 `current_request` 调 `search(..., method="bm25", top_k=20)`，按原顺序写 `reference.jsonl`。记录失败题号并保留可用参考行。
  - **UT** `python -m unittest -v tests.test_dev15_bm25_reference.DirectReferenceTests`。用记录调用的假检索对象断言初始化一次，收到预检使用的候选路径、模型路径、固定 revision 和 `cache_dir=None`。逐题检查请求原文（含换行和 Unicode）、`method="bm25"` 和 `top_k=20`。每行输出只有 `case_id` 和 `ranked_skill_ids`。中间一题报错时能识别准确题号并保留后续成功行，全程不读 C 的预测、审计或 gold。
- [X] T009 [US2] 在 `tests/test_dev15_bm25.py` 先定义文件结构和顺序比较的两组 UT。构造包含 15 个合成题号、每题 20 个合法 ID 的两份独立 JSONL，以及只改变一处的坏输入。
  - **UT（RED）** `python -m unittest -v tests.test_dev15_bm25.RankingRecordTests tests.test_dev15_bm25.PositionComparisonTests`。固定缺一题时的覆盖数为 14/280；固定末两名交换时的差异位置数为 2，首处名次为 19。T010、T011 实现后复跑。
- [X] T010 [US2] 在 `scripts/integration/run_dev15_bm25.py` 解析本轮落盘的 C 预测和参考文件，分别验证合法行、预期题集、出现次数、20 个唯一的库内非空字符串及其大小写。形成可比较题对前先检查重复，保存缺题、多题、非法行的诊断。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.RankingRecordTests`。向 C 和参考分别注入重复题号、额外题号、19/21 项、重复或库外 ID、坏 JSON，逐项断言失败。C 的错误行也应使核验失败。小库同时含 `Skill-A` 和 `skill-a` 时，两者应作为不同的原始 ID 保留。参考缺一题时准确点名，其余 14 个有效题对仍能比较。
- [X] T011 [US2] 在 `scripts/integration/run_dev15_bm25.py` 按题号逐位比较 T010 的有效题对，保存合同规定的 `parity.json`。对不同名次的每一题保留首处差异；同时保留结构错误和真实覆盖数。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.PositionComparisonTests`。文件行序相反仍为 15/300、差异 0；交换一题末两名后为 15/300、差异 2，首处为 19。缺一题时即使 280 个已比位置全同，状态仍为 `failed`。

## 阶段 5　US3 一条命令与独立复跑（P2）

**独立验收**　使用[复现指南](quickstart.md)的命令运行，读 `result.json` 中独立的排名和评分结论。换新目录复跑，按题号比较两轮的有序 ID 和四项指标。

- [X] T012 [US3] 在 `tests/test_dev15_bm25.py` 先用临时文件与受控子进程定义整条命令的 UT，分别断言阶段调用顺序、可执行的后续检查、最终状态和证据发布。
  - **UT（RED）** `python -m unittest -v tests.test_dev15_bm25.OrchestrationTests tests.test_dev15_bm25.PublicationTests`。关键反例为评分通过但排名失败，以及写最终摘要时发生故障。T013、T014 分别使相应测试通过。
- [X] T013 [US3] 在 `scripts/integration/run_dev15_bm25.py` 接通外层 CLI：依次运行预检、C 和独立 B 进程，合并两项独立核验。C 退出后才加载参考索引。有本轮预测即尝试 A 评分；部分参考仍进入排名对照。无前置文件时标明 `not_run` 及原因。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.OrchestrationTests`。覆盖五阶段全通过、预检失败未启动检索、C 部分失败已发布预测、参考缺题仍评分、C 完全无预测，以及“评分通过而排名失败”。对最后一项，在合成夹具中交换两个非相关 ID，确认四项指标不变且总体失败。
- [X] T014 [US3] 在 `scripts/integration/run_dev15_bm25.py` 最后原子发布 `result.json`。保存独立运行 ID、五个阶段的 `passed/failed/not_run`、原因、相对证据路径及代码/数据/tokenizer/依赖版本。只有本轮五项通过且结果发布成功才返回 0。
  - **UT** `python -m unittest -v tests.test_dev15_bm25.PublicationTests`。逐项改变一个阶段为失败或未运行，断言非零并保留已得到的证据；注入写盘或重命名失败，目录内不能遗留成功摘要；两个不同目录分配不同运行 ID，第二轮不能引用第一轮的产物。

## 阶段 6　交付与全量验收

- [ ] T015 按 `specs/003-dev15-bm25-baseline/quickstart.md` 从干净检出复验命令，按实测同步指南，并在 `specs/003-dev15-bm25-baseline/validation.md` 记录代码版本、命令、UT 结果、两次全量运行的证据位置及实际核验结果。
  - **UT** 在 `tests/test_dev15_bm25.py` 新增复跑 UT，运行 `python -m unittest -v tests.test_dev15_bm25.ReproductionTests`。用同一份小夹具、两个临时目录和模拟后端走公开命令入口两次；断言题号、有序 ID 和指标相同，运行 ID 不同，首轮文件字节未被改写。第三次指定已用目录必须失败。
  - **集成验收** Windows 和 Linux（含 WSL）运行 `go test ./... -count=1`、`python -m unittest -v tests.test_bm25_bridge`、`python -m unittest discover -s tests -p 'test_dev15_bm25*.py' -v`。在跑 Go 桥集成用例的环境中令 `BM25_TEST_PYTHON` 指向实际解释器，核对用例确实执行。将实测命令写入 `quickstart.md`，确认指南中的发现命令同时执行主测试文件和 B 直调测试文件。
  - **真实数据验收** 用文档命令在两个新目录执行，至少一次来自另一份干净检出。使用相同依赖、真实 B 接口及 79,141 条固定候选。逐轮检查 15/15、300/300、差异 0、A 四项有限指标和退出码 0；跨轮比较每题有序 ID 及四项值。记录实际失败或阻塞的环节，真实验收通过后再勾选本项。

## 依赖、并行与交付顺序

| 工作 | 依赖与并行方式 |
|---|---|
| 公共基础 | T001 和 T002 分别修改 Go 运行器与 Python 入口，可同时开始。T003、T004 依次扩充 T002 的预检和同一测试文件。 |
| US1 | 公共基础 → T005 → T006、T007。C 调用与 A 判定可独立验证；两项共用入口与测试文件，按序落地。第一份可演示交付为 C 的 15 题预测和 A 严格评分。 |
| US2 | 公共基础 → T008；T009 → T010 → T011。T008 拥有独立的参考脚本与测试文件，可与 US1 或本阶段的对照器并行。T009 至 T011 和 US1 修改公共文件，错开编辑。 |
| US3 | 两条 P1 路径就绪 → T012 → T013 → T014。US3 可以独立用模拟进程验收；其真实运行需要前两条路径。共享文件按序编辑，准备干净检出和资产可同时进行。 |
| 交付 | T014 → T015。跨平台单元/桥测试可并行；两次全量复跑各自保留证据。 |

**验收追溯**　SC-001、SC-003 由 T003–T007 覆盖；SC-002 由 T008–T011 覆盖；SC-004 由 T002、T012–T015 覆盖。T015 在正式资产上复核四项标准。
