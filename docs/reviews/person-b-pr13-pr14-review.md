# B 对 C 的 PR #13、#14 的独立审查

后续 Go E5/RRF、案例集入口和启动诊断修复见[下一轮审查](person-b-pr16-pr19-review.md)；
本文保留 #13/#14 当时的固定版本、范围和结果。

审查日期：2026-11-22（美国太平洋时间）。**在本次 B 接口、窗口和复用范围内，
未发现需要阻塞这两个版本的代码问题。**未向 GitHub 提交 approve、合并或评审评论。
PR #13 是已进入 main 的 003 → 004 评审窗口；PR #14 仍为待合入的独立改动。

## 固定版本与范围

| 对象 | 提交或身份 |
|---|---|
| PR #13 / main | `a34eb9b0a56b35fcd9f67cfde58b043277f56632` |
| PR #13 的比较基线 003 | `111fa36d8cfea811691c609e56f5e74df41364b7` |
| PR #14 | `5b5b6541e611001403f4fcaeccd522c47c6f7a15` |
| C 要求的 B 固定版本，含 PR #10 | `e37ffff7a6b27c256b023fd8f1659e0f7fb5248e` |
| A 严格评分器 | `e377ecedfa4442e8cb519034ae6ad0162ddf058e` |
| 数据集 | `pipizhao/SkillRouter-Eval-Core@20a03920e7f08d76b67af367350d25ef4468198e` |
| 候选库 | 79,141 唯一 ID；657,142,278 字节；SHA-256 `c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357` |
| E5 tokenizer | `intfloat/multilingual-e5-base@d128750597153bb5987e10b1c3493a34e5a4502a`，五个文件哈希与 C 的固定值一致 |
| 临时 dev105 | A 的 v3.3 案例，SHA-256 `1348ed1264bef05befcc1ef05897cebece7b1bd0c3bdb9650e194ea8d23b58ac` |

检索输入只包含请求文本或历史/改写文本。案例 ID 只用于配对；标签只传给 A 的评分子进程。
未读取 test 表现、重新生成历史、调用付费 API 或修改 C 的正式实现。

## PR #13：改写与 B 接口

- `RunWithRewriter` 将审计对象的同一个 `Query` 字符串交给 `Retrieve`，
  没有在改写失败后偷偷使用原查询。改写失败按案例记录，取消则停止运行。
- 审计区分 `rewrite.query` 与 B 的 `effective_query`。后者是按统一政策
  截断、解码后的文本，不能要求它与原始改写字符串逐字相同。
- Python 对照从保存的 `rewrite.query` 构造输入，按 `case_id` 比较恰好 20 个
  原始 ID 的顺序。单题失败、缺题、重复题和次序差异均有失败测试。
- 独立执行真实 Go Query Only → B Python → A 严格评分：15/15 成功，
  与 B 独立直调的 **300/300 个位置一致**。
- DeepSeek HTTP 行为在本机使用 Go 的环回测试服务验证；未重新请求真实供应商。
  C 原来的两次真实 DeepSeek 调用是 C 的既有证据，不冒充本次新实跑。

## PR #14：窗口与改写复用

- 当前请求原文位于最前；从最近历史向前选择，再按原时间顺序拼接。
  每次用 B 的完整 `prepare_query` 检查，256 包含 `query: `、角色标记和特殊 token。
- 裁剪最老保留消息时使用 E5 原文 offsets，并重新核算拼接文本。当前请求自身
  已占满预算时不加入历史；超长请求交给 B 采用与 Query Only 相同的右截断。
- 额外使用真实 tokenizer 做 **28 组检查**，包含 255/256/257 精确边界、
  中英文、`≤`、组合字符、emoji、空历史和超长历史。这里使用小型技能夹具，
  仅验证边界和 API，不把它算作全库效果实验。
- 全库三种策略的 **315/315 条审计**，逐条与真实 B tokenizer 重新准备得到的
  生效文本、截断前后计数和标记一致。
- 复用入口核对案例内容哈希、B 提交、tokenizer 文件哈希、完整候选哈希、模型/
  提示设置及案例覆盖。忽略旧机器路径，但保留内容身份检查；随后独立重算全部排名。
- 现有失败测试覆盖错误案例/模型/tokenizer 身份、非法 top20、漏题/重复、
  单题排名差异，以及在前置校验失败时跳过新增 API 调用。

| 完整 79,141 候选库验证 | 实际结果 |
|---|---|
| Query Only，经真实 Go → Python 运行 | 105/105 成功，严格评分完整 |
| Fixed Window，经真实 Go → Python 运行 | 105/105 成功，严格评分完整 |
| 冻结的真实 DeepSeek 改写，由 Python 独立复验 | 105/105 成功，严格评分完整；2,100/2,100 个位置相同 |
| 无历史 Fixed Window 与 Query Only | 15/15 查询审计及 300/300 个排名位置相同 |
| 当前请求占用超过 256 token | 49/105，窗口保留当前请求，交由 B 右截断 |
| 新增供应商 API 调用 | 0；复用 C 已保存的 105 条改写 |

三份 A 报告均为 `complete=true`，收到、成功及预期均为 105；
error/missing/invalid/unexpected 均为 0，`validation_errors=[]`。
105 是 15 个任务 × 7 条件，来自临时历史，**不是 105 道独立任务或正式历史实验**。
本审查报告不将其检索效果作为正式研究结果。

## 测试与环境

| 检查 | 实际结果 |
|---|---|
| B 固定版本，原模型环境 | 47/47 通过，含 7 项真实 E5，无跳过 |
| PR #13 Python | 142/142 通过，无跳过 |
| PR #14 Python | 159/159 通过，无跳过 |
| 两个 PR 的 `go test ./... -count=1`、`go vet ./...` | 均通过 |
| PR #14 的 `gofmt -l cmd contracts internal` | 无输出 |
| B 同步 main 后的 Python 3.11 整仓测试 | 189 项中 182 通过，7 项真实 E5 按环境跳过；这 7 项在上面的 B 模型环境已通过 |
| 新进程复用全量 E5 缓存 | 79,141 × 768，全部有限且归一化；禁用技能编码后成功加载，三种方法均返回合法、唯一的 top20 |

本机为 macOS 26.5.1 / arm64。Go 1.22.12 及其缓存都位于项目 `.cache/`。
该 Go 的默认内部链接产物在此 macOS 被 dyld 拒绝；设置
`GOFLAGS='-ldflags=-linkmode=external'` 后正常。环回 HTTP 测试需要允许本地监听，
不是访问 DeepSeek。没有修改 Go 模块、工作流或 C 的源码。

C 的文档明确要求 Python 3.11/3.12；最初用原 B Python 3.9 跑 C 测试的导入错误
属于环境不匹配。复跑使用项目 `.venv/review-py311/` 的 Python 3.11.18、
jsonschema 4.25.1；整仓无模型测试另用 NumPy 2.0.2。
真实 B worker 仍使用原 `.venv/bin/python`（3.9.6）及其模型依赖。
两个环境没有被混装；没有在 3.11 环境下载另一套 PyTorch 或模型。

由于本机采用双 Python，完整联调使用 C 的生产 Go CLI 显式指定 B 的 3.9 worker，
再在 3.11 侧调用 C 的原校验、配对和 A 评分函数。只让校验器期待实际指定的
worker 路径；未修改冻结文本、排序或评分逻辑。**没有声称 C 的单环境“一条命令”
在此双环境中原样执行过。**

## 复现入口与证据

常规单环境复跑使用 C 文档要求的 Python 3.11/3.12，并安装 A/B 依赖：

```sh
git worktree add --detach .cache/c-review13 a34eb9b0a56b35fcd9f67cfde58b043277f56632
git worktree add --detach .cache/c-review14 5b5b6541e611001403f4fcaeccd522c47c6f7a15
git worktree add --detach .cache/b-frozen e37ffff7a6b27c256b023fd8f1659e0f7fb5248e
```

在各 C 检出中运行 `python -B -m unittest discover -s tests -v`、
`go test ./... -count=1` 和 `go vet ./...`。Go 的桥测试应设置
`BM25_TEST_PYTHON` 为实际 worker 的绝对路径。
复跑无跳过的 A 文件回归还需候选库位于该检出的 `data/processed/candidates.jsonl`、
原始分片位于 `data/raw/eval_core/`，可链接已有本地资产。

- [003 的标准 Query Only 入口](../../specs/003-dev15-bm25-baseline/quickstart.md)：
  `scripts/integration/run_dev15_bm25.py`，输出新的目录。
- [005 的离线入口（固定 PR #14）](https://github.com/eyesofish/ecs282-skill-routing/blob/5b5b6541e611001403f4fcaeccd522c47c6f7a15/specs/005-fixed-window-bm25/quickstart.md)：
  `scripts/integration/run_dev105_bm25.py --retrieval-repo ... --model-dir ... --candidates ...`
  加 `--rewrite-run specs/005-fixed-window-bm25/dev-replay --output-dir ...`。
  全部资源和输出路径可放入项目 `.cache/`，无需 API 密钥。

本机分步命令、隔离检出、测试日志、完整预测/审计、三份严格评分和 105 行
`paired.csv` 均在被忽略的 `.cache/review-2026-11-22/`；精简证据为
[c-interface-review.json](../../reports/person_b/c-interface-review.json)。
完整候选、模型、Go/Python 依赖和向量缓存均不随 PR 提交。

## 交付顺序与外部依赖

B 分支接收 PR #10，并同步 main 中的 A/C 代码；README 保留共同入口，
忽略规则允许 `reports/person_b/` 的精简证据，其余本地报告和大资产继续忽略。
B 的检索源码及固定基线设置未改；创建 B → main 的 PR 供团队评审，不直接合并。
PR #14 和新出现的 #15 / PR #16 仍由 C 推进，**本轮没有审查 Go E5/RRF**。
正式历史实验仍依赖 A 的 #11；不能把开发闭环通过写成正式历史结果。
