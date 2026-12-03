# 项目导航：目录、文档与运行顺序

这份文档说明“每个东西放在哪里、为什么存在、应该先看什么、还缺什么”。
当前仍是 **Person B 的功能分支**，已同步 `main@a34eb9b` 中现有的 A/C 代码，
以准备 B → main 的 PR。C 的 PR #14 在隔离目录完成审查，尚未合入本分支。
B 的库仍可单独使用；固定实验快照与当前主线代码有不同用途。后续 #16/#19
也在隔离目录完成真实 E5/RRF 联调，本分支只纳入启动诊断的小修复及回归。

2026-11-24 更新：远程 main 已合入 #14，本分支尚未同步这次 main 更新。
#17 的历史评分器选择已修复并重验，#16 的 `cc8bfa0` 已完成独立复验，见
[本轮记录](reviews/person-b-followup-2026-11-24.md)。
[报告贡献文案](report/person-b-diagnostic-section.md) 对应 #24 和演示第 7/15/16 页；
方法及第7页可直接整合，正式结果和真实排名例子仍需 #21 的冻结产物。

## 1. 三个人各自负责什么

| 人员 | 负责内容 | 与 B 的交接 |
|---|---|---|
| A | 固定候选库、案例与历史、独立答案、评分实现 | B 使用 A 的候选库；预测交给 A 的评分器 |
| B | BM25、E5、RRF、查询 token 限制、缓存和检索基准 | 接收最终 query，返回原始技能 ID 和处理信息 |
| C | Query Only / Fixed Window / Query Rewriting、改写模型、Go 实验编排及 Go/Python 适配 | C 决定检索文本，再调用 B 的 Python 接口 |

B 不调用改写模型，也不根据答案、case/task ID 或 `gt/` 前缀排序。
答案只传给独立评分流程，不进入索引、查询或模型输入。

## 2. 目录这样分工

```text
ecs282-skill-routing/
├── README.md                 项目入口和阅读导航
├── requirements.txt          依赖声明，不是已安装的依赖包
├── skill_retrieval/           可供 C 导入的 Python 检索实现
├── cmd/runner/                C 的 Go 命令入口
├── internal/runner/           C 的策略、改写及 Go/Python 桥
├── contracts/v1/              A/B/C 共享案例、候选和预测合同
├── data/                      A 的清单、案例和标签；原始数据及候选库在本地生成
├── src/evaluation/            A 的严格评分器，标签只交给此流程
├── src/analysis/              A 的逐题配对分析
├── specs/                     C 的功能说明、复现入口和验收记录
├── scripts/                   准备资源、构建缓存、运行实验和整理结果的命令入口
├── examples/                  最小可运行调用例子
├── tests/                     自动化测试
│   └── fixtures/              明确标注的 4 条合成技能与 3 条测试查询
├── experiments/               固定版本、字段、token 和实验参数
├── reports/person_b/          可提交的精简机器可读验证/指标报告
├── docs/                      解释、合同、运行步骤和人工阅读的结果
├── .agents/                   已有代理技能配置，不属于检索运行逻辑
├── .specify/                  已有 Spec Kit 模板和工作流配置
├── .venv/                     本地 Python 环境，Git 忽略
├── .models/                   本地模型文件，Git 忽略
└── .cache/                    本地真实数据、向量、队友快照和完整运行输出，Git 忽略
```

这是适合当前模块规模的布局：库代码、执行脚本、示例、测试、实验配置和结果各有位置。
不需要为了目录统一而移动 Python 包或改动队友约定的入口。
从 main 同步的 `contracts/`、`data/`、Go 目录保留其原有职责与入口。
不能把 `.cache/teammates/` 中固定的历史快照当成最新团队代码。

### Python 文件各做什么

| 文件 | 用途 |
|---|---|
| `skill_retrieval/api.py` | C 优先使用的 `SkillSearch`：初始化一次，按 bm25/e5/rrf 检索 |
| `skill_retrieval/core.py` | 数据适配、共享查询政策、BM25、RRF 和排序规则 |
| `skill_retrieval/dense.py` | E5 编码、归一化、磁盘缓存与身份校验 |
| `skill_retrieval/cli.py` | 通用构建、单次检索和基准 CLI |
| `skill_retrieval/experiments.py` | 无答案 dev 输入检查、Query Only 预测生成 |
| `examples/person_b_search.py` | 用完整候选库调用 B 的最小 Python 示例 |

### 常用脚本怎么选

| 脚本 | 作用 |
|---|---|
| `scripts.project_python` | 使用项目虚拟环境，将运行时缓存/临时文件放在项目内，并启用 HF 离线模式 |
| `scripts.snapshot_teammates` | 从固定 Git 提交导出 A/C 所需文件；不合并分支 |
| `scripts.download_e5` | 根据预先保存的固定版本元数据下载选定模型文件；准备步骤见运行指南 |
| `scripts.build_full_cache` | 构建或复用完整 79,141 条 E5 缓存，并验证向量及对齐 |
| `scripts.run_stage1` | 5 条 Stage 1、真实 BM25、A 格式预测和 A 评分 |
| `scripts.run_dev_experiments` | 15 条 dev 的三种检索、A 评分及预热延迟基准 |
| `scripts.benchmark` | 对调用者提供的查询数组运行通用延迟基准 |
| `scripts.summarize_results` | 从已有本地验证产物提取精简报告；它不重新检索，也不重新评分 |
| `scripts.compare_rrf` | 冻结 E5 排名，并用原始基线代码对照 RRF 零分修复 |
| `scripts.local_elasticsearch` | 安装、启动、停止项目内的回环地址 ES 实验节点 |
| `scripts.compare_elasticsearch` | 复用冻结 E5，比较 Python/ES 关键词与对应融合 |
| `scripts.report_rrf_comparison`、`scripts.report_elasticsearch_comparison` | 整理 #6/#7 的实测精简报告和逐题分析 |

## 3. 本地资源放在哪里

以下目录由准备/运行步骤生成，不会随 Git 克隆提供：

| 路径 | 内容 |
|---|---|
| `.models/multilingual-e5-base/` | 固定提交的 E5 权重和 tokenizer/config |
| `.cache/teammates/a/`、`.cache/teammates/c/` | 固定 A/C 提交的只读式检查快照；评分器也从 A 快照运行 |
| `.cache/dataset/raw/` | A 脚本下载的原始固定版本分片 |
| `.cache/dataset/candidates.jsonl` | A 重建的完整候选库 |
| `.cache/full-e5/` | 全量向量矩阵和身份 manifest |
| `.cache/stage1-bm25/` | Stage 1 完整预测、查询审计和评分输出 |
| `.cache/full-dev/` | dev 完整预测、审计、逐次延迟样本和评分输出 |
| `.cache/issue6/`、`.cache/issue7/` | #6/#7 冻结控制组、完整预测和详细解释 |
| `.cache/elasticsearch/` | #7 专用 ES 发行包、JDK、索引、配置和日志；不参与普通检索依赖 |
| `.cache/review-2026-11-22/` | PR #13/#14 的隔离检出、完整测试日志及离线联调输出 |
| `.cache/review-pr16/` | PR #16/#19 的九组实跑、独立 B 排名、损坏缓存负例和修复验证 |

`reports/person_b/` 保存精简证据，便于 Git 审查；`.cache/` 保存运行所需的大文件和详细输出。
前者不能替代后者，也不能据精简报告“恢复”出完整向量缓存。

## 4. 文档应该按什么顺序看

| 文档 | 解决的问题 | 定位 |
|---|---|---|
| [运行指南](retrieval-usage.md) | 新环境如何安装、准备数据/模型、构建和运行 | 当前操作步骤 |
| [B 交接说明](B_HANDOFF.md) | C 怎样调用、A/C 合同如何区别、依赖谁继续完成 | 当前团队交接 |
| [检索合同](skill-retrieval.md) | 字段、输入输出、256-token、并列排序和缓存规则 | 当前技术约定 |
| [全库结果](person-b-full-results.md) | 全量验证、15 条 dev 指标、延迟及限制 | 当前正式 B 基线 |
| [历史小样例报告](retrieval-validation.md) | 早期接通模型时检查了什么 | 历史记录，不作为正式全库结果 |
| [固定实验配置](../experiments/person_b_v2.json) | 本次测量使用了哪些版本和参数 | 复现参数记录 |
| [精简报告目录](../reports/person_b/) | 查看完整性、缓存、各方法指标的 JSON 证据 | 机器可读证据 |
| [RRF 修复对照](issue6-rrf-comparison.md) | 零分项为什么不能参与融合、15 题是否改变 | #6 验收证据 |
| [ES 关键词对照](issue7-elasticsearch-comparison.md) | 更换关键词实现后哪些题前进/退后 | #7 独立实验，不替换正式 BM25 |
| [C 接口审查](reviews/person-b-pr13-pr14-review.md) | #13/#14 审查结论、真实 Go/BM25、窗口与改写复用验证 | 当前集成状态与适用范围 |
| [密集检索及案例集审查](reviews/person-b-pr16-pr19-review.md) | Go E5/RRF、两轮九组逐位对照，以及已修复的启动诊断问题 | 最新交接和剩余团队事项 |

阅读顺序：先看本导航；需要运行时看运行指南，需要接入时看交接说明，
需要核对规则时看合同，需要引用数字时看全库结果和对应 JSON。

## 5. 运行顺序与当前状态

首次准备顺序是：项目虚拟环境 → 固定 E5 模型 → A/C 固定快照 →
A 候选库重建与校验 → 全量 E5 缓存 → 测试 → Stage 1 → dev 比较。
命令和资源版本统一以[运行指南](retrieval-usage.md)为准。

当前已有本地资源时，单次检索可以直接运行：

```sh
.venv/bin/python -B -m scripts.project_python -m examples.person_b_search \
  --method rrf --query 'Calculate mass from a mesh and material density'
```

实际已完成：79,141 条候选及全量 E5 缓存校验、原交付 32 项测试、Stage 1 5/5，
以及 dev 的 bm25/e5/rrf 各 15/15 的 Python 检索和 A 评分闭环。
跟进 #6/#7 及队友 PR #10 后，B 当前 47 项测试全部通过，无跳过；RRF 修复的 15 题对照无变化，ES 固定配置的
四组对照均为 15/15 完整，实际指标及逐题变化见对应报告。
结果仅对应 **dev + Query Only**，不代表完整历史实验或 test 集效果。

2026-11-22 已独立验证 C 的真实 Go → Python BM25：#13 的 15 题、300 个名次
与 B 直调一致；#14 的三种策略各 105/105 通过严格评分，冻结改写的 2,100 个
名次与 B 直调一致。15 条无历史案例的窗口查询及全部 300 个位置与 Query Only
一致。105 例来自临时历史，只作为开发验证，本轮没有新增 API 调用。

后续完成 #16 和 #19 各自九组真实 Go 检索，每轮 945 条预测、18,900 个位置
及审计均与 B 独立直调一致；每组严格评分 105/105。Go E5/RRF 已实际验证。
启动失败可能丢失缓存根因的问题已在 B 集成分支修复，C 可同步相同补丁。

最终整仓 Python 3.11 测试为 183 通过、7 个真实 E5 测试按环境跳过；这 7 项
已在原 Python 3.9 模型环境通过。当前 Go 测试和 vet 通过；#16/#19 的 Python
测试分别为 169/169、178/178，无跳过。

B 的 [PR #17](https://github.com/eyesofish/ecs282-skill-routing/pull/17) 已创建。
下一步由团队评审合并，C 按依赖推进 #14/#16/#19。A 的 #11 仍需冻结正式
历史配置和案例，诊断配对分析还需 A/C 支持 `dependent-*` 条件。
之后才能进行正式历史实验；临时 dev 结果不能替代正式 test 结论。

后续改动若影响字段、token 政策、文本构造或模型设置，应同步更新合同和配置，
重新校验对应缓存与实验；更换 dev 之外的数据不能沿用本次效果结论。
