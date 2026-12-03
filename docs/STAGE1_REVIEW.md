# Stage 1 检索链路与故障基线

这份记录跟踪 Stage 1 的 `query_only` + `bm25` 路径。五题复验始于 `integration/stage1-bm25` 的 `16b4129`，修复移植到 `main` 的 `427c594`。主分支的多种检索策略共用 Python 进程管理代码。本页的输入、产物与评分数据均对应 Query Only BM25。

## 从一条请求追到评分

1. **读入整批案例。** 用户运行 `runner --retriever bm25`。CLI 读取最多 32 MiB 的 JSONL，`LoadCases` 按行校验嵌入的 schema、编号、数据划分和保留的答案字段。每条记录上限为 1 MiB。整批通过后，CLI 用一次 `os.Mkdir` 独占新输出目录，再启动检索器。[命令入口](../cmd/runner/main.go) · [案例加载](../internal/runner/cases.go) · [输入契约](../contracts/case.schema.json)
2. **让 Python 对当前请求做检索。** `RunWithStrategy → runWithQueries → PythonRetriever.Retrieve → exchange`。Go 用 stdin/stdout 上的 UTF-8 JSONL 发送 `request_id`（进程内序号）、`query`（原样的 `current_request`）、`method` 和 `top_k`。桥接程序启动时用 `SkillSearch.from_paths` 加载一次索引，此后每行调用 `SkillSearch.request`。Go 校验响应编号、排名和审计字段，再把排名关联回输入的 `case_id`。历史、案例编号和 gold 均不进入检索查询。[逐例调度](../internal/runner/runner.go) · [Go 适配器](../internal/runner/bm25.go) · [Python 桥](../internal/runner/bm25_bridge.py)
3. **发布结果并交接。** 子进程正常关闭后，CLI 写 A 评分器使用的 v1 `predictions.jsonl` 和记录实际查询、截断、耗时的 `query-audit.jsonl`。这两个文件均成功关闭后，才把临时摘要重命名为 `run_config.json`。A 单独运行 `src.evaluation.evaluate_predictions`，用案例、gold、候选库和预测生成 `evaluation.json`。[文件发布](../cmd/runner/output.go) · [评分命令及输入约定](evaluation.md)

另一条入口是同一个 CLI 的 `--retriever mock`。它经过相同的案例校验、逐例调度和摘要发布，`MockRetriever.Retrieve` 在 Go 进程内返回固定 demo ID。它的预测带 `simulated: true`，用于检查管道和退出码。[模拟后端](../internal/runner/mock.go)

## 入口与外部依赖

| 边界 | 依赖及配置 | 失效时的可观察结果 |
| --- | --- | --- |
| 命令行与 CI | CLI 要求输入、新输出目录、运行编号和显式后端。仓库自动化由目标为 main 的 PR、main 的 push 或手动触发。此分支未发现 HTTP 路由、消息消费者、定时任务或数据库。 | 参数错误退出 2。非法输入退出 1，在占用输出目录前结束。 |
| Go 构建与输入校验 | Go 1.22+，`jsonschema/v6` v6.0.3，间接依赖 `x/text` v0.14.0。schema 随二进制嵌入，首次获取 Go 模块需要模块缓存或网络。 | 输入不满足 schema 或批次约束时，整批拒绝。[模块清单](../go.mod) · [schema 加载器](../contracts/embed.go) |
| Python 检索进程 | 显式指定 Python、B 的 `skill_retrieval` checkout、候选 JSONL 和本地 E5 tokenizer。固定 B 版本的依赖包括 NumPy、PyTorch、Transformers 和 SentencePiece。桥设置 Hugging Face 离线模式。首次握手与每条交换各有超时，默认两分钟。 | 初始化失败或会话失效时整批中止。有效的逐例错误会写入该案例，下一条继续。管道失效后不会自动重试，重新运行需指定新输出目录。[BM25 环境与运行示例](../specs/003-dev15-bm25-baseline/quickstart.md) |
| 文件与版本记录 | `--output-dir` 是互斥边界，`run_id` 是结果标签。摘要记录输入、候选及 tokenizer 文件哈希。有本地 Git checkout 时也尝试记录 B 的修订和修改状态。 | 两个调用选同一目录时只有一个能开始检索。同一 `run_id` 仍可用于不同目录。Git 元数据可能缺省。[资源指纹](../cmd/runner/bm25_identity.go) |
| 评分器 | A 的 Python 环境和严格评分器单独安装。gold 仅在该阶段读取。 | 应同时检查运行摘要的失败数和评分器的完整性结果。仅凭预测文件存在无法判断运行是否完成。[评分器的完整性检查](evaluation.md) |

在运行时代码中，Python 桥的 `except Exception` 会返回原请求编号、错误码和非空消息。Go 会验证这些字段。检索路径从 CLI 参数取得，此次检查未发现硬编码的账户密钥或开发机绝对路径。tokenizer 修订号和 256 token 的截断约束对应双方约定的实验版本。[桥接与异常处理](../internal/runner/bm25_bridge.py) · [响应校验](../internal/runner/bm25.go)

## 出错后应该看到什么

| 故障或输入 | CLI 退出码 | 文件和后续案例 |
| --- | --- | --- |
| 空批次、重复 `case_id`、超长记录、损坏的 Unicode 转义 | 1 | 整批拒绝，检索调用为零，新输出目录尚未创建。 |
| BM25 返回可解析且与请求编号一致的业务错误 | 1 | 后续案例继续。所有案例都有预测和审计行，失败的排名为 `[]`，最终摘要为 `completed_with_errors`。 |
| 子进程崩溃、响应超时或编号错配 | 1 | 会话终止并回收子进程，当前批次的预测、审计和完成摘要均不发布。已占用的目录可以保留。 |
| 文件短写、关闭文件失败或在摘要发布前取消 | 1 | 目录中可能有部分文件。缺少最终 `run_config.json` 表示运行未完成。 |
| 所有案例成功且文件均发布 | 0 | 最终摘要为 `completed`。摘要成功发布之后收到取消，结果仍然有效。 |

## 红黄绿审查记录

| 级别 | 故障假设与证据 | 处理 |
| --- | --- | --- |
| 🔴 已修复 | 第一条排名成功后，若第二条使 Python 退出或超时，旧代码把已关闭会话的错误也计作普通案例失败，仍会产生一份完成摘要。 | 保留会话失败原因，向调用方返回批次错误。CLI 回归要求退出 1，且该批次的三个输出文件均不存在。[端到端故障测试](../cmd/runner/bm25_test.go) |
| 🔴 已修复 | 输入文件字节可以是合法 UTF-8，JSON 字符串中却含有未配对的 UTF-16 转义。Go 解码时会把它换成 `�`，检索文本或案例编号在读入时已经改变。 | 加载阶段报告行号和字节位置，整批拒绝。测试同时保留合法代理对、字面反斜杠和真正的替换字符。[输入回归](../internal/runner/cases_test.go) |
| 🟢 已验证 | 十个并发调用用相同参数争抢一个输出目录，九个在检索前退出，一个写完全部三条。预测、审计或摘要写入失败时，完成标记保持缺失。 | 并发测试与文件故障测试进入现有 Go 套件。[输出回归](../cmd/runner/output_test.go) |
| 🟡 待办 | Go 接收 worker 响应时一直读到换行。时间有上限，每条响应占用的内存没有协议上限。 | 与检索端约定最大响应字节数，再为超限响应补上中止用例。[响应读取](../internal/runner/bm25.go) |

CI 在 Ubuntu、Windows 运行 Python 桥和 Go 集成测试、`gofmt`、`go vet`、构建及编译产物的成功和失败冒烟检查。Ubuntu 的 Go 测试启用 `-race`。故障用例在真实子进程中加载小型测试后端，日常检查无需准备完整候选库。[工作流](../.github/workflows/go-ci.yml) · [本地重现命令](../.github/README.md)

## Stage 1 五题复验

- 在修复前版本上运行新的故障用例，第二条请求崩溃和超时均让旧 CLI 报告「3 条已处理，1 条成功、2 条失败」。未配对的 Unicode 转义也被旧加载器接受。
- 修复后的 Go 全套测试在 Windows（Go 1.27.4）和 WSL Ubuntu（Go 1.22.12）均通过 `-race`。两个平台的 Python 桥测试通过。Windows 上另起十个独立的 CLI 进程争用同一目录，得到一份三条预测的完整结果，另九个进程退出 1。
- 使用 B 的 `ab3cc194` 和 A 的 `4066ef79` 离线重跑固定的五个 dev 案例。79,141 个候选中，每题前 20 名与既有 Python 直接调用基线逐位相同。严格评分器收到五条有效预测，错误、缺失、无效和意外记录均为零。Hit@1 和 Hit@5 均为 0.6000，MRR@20 为 0.6515，NDCG@10 为 0.5522。[预测文件契约](../contracts/v1/prediction.schema.json)
