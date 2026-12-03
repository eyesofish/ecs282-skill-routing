# B 对 C 密集检索与案例集入口的审查

2026-11-22（美国太平洋时间）。本轮补齐此前未验证的 **Go → E5/RRF**，
并审查 PR #19 的案例集和改写复用入口。排名、token 审计及缓存拒绝行为通过；
发现一项已有的启动失败诊断竞态，已在 B 集成分支修复并补回归，同时附给 C
固定分支的可应用补丁。C 的远程分支未改动。

**2026-11-24 后续复验：** C 已在 #16 的 `cc8bfa0` 同步该修复和回归。
新提交的 170 项 Python 测试、Go 测试/vet、两种真实损坏缓存负例均通过，
详见[后续记录](person-b-followup-2026-11-24.md)。以下保留原固定提交的审查证据，
其中“C 尚需同步”的状态描述属于原审查时间点。

## 固定版本与真实运行

| 对象 | 版本 |
|---|---|
| C PR #16 | `a5523d0f1ac8b4042b271b6af271cfcc4b43f8c5` |
| C PR #19 | `8b9e883a2e41340785ed20072548000e31577dfc` |
| #16 使用的 B | `e37ffff7a6b27c256b023fd8f1659e0f7fb5248e` |
| #19 使用的 B | `b3264f56bee20537396282cdf2df6d1f2d12f3c2`；两版 `skill_retrieval` 源码完全相同 |
| 评分器 | A 的 `e377ecedfa4442e8cb519034ae6ad0162ddf058e`，未重写指标 |
| 候选库 | 79,141 个唯一原始 ID；SHA-256 `c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357` |
| 模型/tokenizer | `intfloat/multilingual-e5-base@d128750597153bb5987e10b1c3493a34e5a4502a` |
| 临时 dev105 | v3.3，SHA-256 `1348ed1264bef05befcc1ef05897cebece7b1bd0c3bdb9650e194ea8d23b58ac` |

分别运行两个版本的生产 Go/案例集驱动。每个版本都覆盖
`query_only / fixed_window / query_rewriting` × `bm25 / e5 / rrf`：

| 验证 | PR #16 | PR #19 |
|---|---:|---:|
| 真实 Go 预测文件 | 9 | 9 |
| 每份严格评分成功/预期 | 105/105 | 105/105 |
| 独立 Python B 核对的预测 | 945/945 | 945/945 |
| 完全相同的排名位置 | 18,900/18,900 | 18,900/18,900 |
| 生效文本、前后 token 数、截断标记、候选数量 | 全部一致 | 全部一致 |
| 新增付费 API 调用 | 0 | 0 |

18 份评分报告都完整，error/missing/invalid/unexpected 为 0，
`validation_errors=[]`。两个驱动之间的 945 条有序 top20 也完全相同。
原始改写在三种方法间保持逐字相同；窗口原文也逐题跨方法核对。
两轮结束时全量缓存 manifest 字节、矩阵大小和修改时间均未变化。

这些是 **15 个 dev 任务 × 7 条件的临时历史联调**，不是正式历史或 test 效果。
正确答案只交给 A 评分子进程，不进入 B、窗口、改写或独立排名参考进程。
本轮不发布临时历史上的效果结论，也不把联调耗时作为新延迟基准。

## 实现核对

- C 把方法名原样传给 B，没有另写 E5 或融合算法。B 的 RRF 每路 top100、
  `1/(60+rank)`、一基 rank 和正分词法过滤继续生效。
- C 从缓存清单取设备、批大小和线程数。最终由 B 检查完整候选内容/顺序、
  ID 指纹、实际模型文件及编码设置、矩阵大小和 SHA-256；没有仅凭目录存在就复用。
- 同一份真实原始改写按 case_id 配对，验证源配置、案例文件摘要、模型/提示设置、
  原始响应和全部案例覆盖。重放不会重新请求供应商，也不会把 B 解码后的文本
  误当成原始查询再编码。
- #19 的离线模式逐案例检查同一个来源；源码及单测确认 live 模式先完成六组本地
  检查，再采集一次改写供三路复用。live 分支本轮只跑模拟测试，没有调用付费 API。
- PR #19 与 #16 的 Go/桥源码相同；新增的是 Python 案例集编排。
  #19 在新的 B 合并提交上也能记录并校验资产身份，未要求回退整个工作分支。

## [P2，已修复] C-STARTUP-EOF：协议先关闭，缓存根因可能被截断

位置：[C 桥关闭协议的作用域](https://github.com/eyesofish/ecs282-skill-routing/blob/a5523d0f1ac8b4042b271b6af271cfcc4b43f8c5/internal/runner/bm25_bridge.py#L108)
以及 [Go 收到 EOF 后立即 abort](https://github.com/eyesofish/ecs282-skill-routing/blob/a5523d0f1ac8b4042b271b6af271cfcc4b43f8c5/internal/runner/bm25.go#L273)。
这是 main 中已存在的诊断竞态，本轮在真实 E5 缓存负例上复现，并非 #16 改坏了排序。

实际构造两种被忽略的损坏缓存夹具，不改正常全量缓存：

1. 清单的 ID 指纹改为错误值，矩阵只链接正常文件。RRF 启动拒绝，退出码 1。
2. 保留正确清单，矩阵文件为空。E5 启动拒绝，退出码 1；本次 stderr 仅保留
   `Traceback ... line 114` 和 `e5 initialization failed: initialize e5 worker: EOF`，
   B 的 `cache matrix is incomplete or corrupt` 根因丢失。

两种情况均未发布完成报告，没有自动重建或回退。原因是 `serve` 抛出异常后先退出
协议文件的 with 作用域，Go 从协议看到 EOF 随即 kill；Python 外层还没来得及打印完
traceback。用户因此难以区分模型缺失、缓存身份错误或矩阵损坏。

本轮采用[最小修复](patches/pr16-startup-diagnostics.patch)：在协议仍打开时
打印初始化异常到 stderr，再以 1 退出。成功协议、检索响应及超时规则不变。
同等修复及回归已纳入 B 集成分支，C 的 #16/#19 可应用附件或后续同步。
没有直接修改 main 或 C 的远程分支，也没有改动共享协议、C 的策略或改写逻辑。

补丁采用零上下文；在 #16 或 #19 检出中可执行：

```sh
git apply --unidiff-zero --check /path/to/pr16-startup-diagnostics.patch
git apply --unidiff-zero /path/to/pr16-startup-diagnostics.patch
python -B -m unittest -v tests.test_bm25_bridge
go test ./... -count=1
```

隔离副本已验证：

- 新回归在原代码失败：模拟 Go 在协议 EOF 后立即终止 worker，根因缺失。
- 补丁后三个桥测试全通过；PR #16 的完整 Python 测试加回归后为 **170/170**，
  PR #19 加回归后为 **179/179**，Go 全套也通过。
- 用补丁编译的真实 Go CLI，再试两种真实损坏缓存，均退出 1，并完整保留各自
  CacheError；未发布完成报告、未修改正常或损坏夹具来伪造成功。

当前 B 集成分支的根因显示问题已修复；C 的原始固定提交仍需同步这项小修复。

## 测试、环境与复现

| 检查 | 结果 |
|---|---|
| PR #16 Python | 169/169，无跳过 |
| PR #19 Python | 178/178，无跳过 |
| 两个固定提交的 Go 测试 | 均通过 |
| 共享 Go 源码的 vet / gofmt | 通过 / 无输出 |
| 隔离修复提案 | Python #16 170/170、#19 179/179、Go 通过；真实损坏缓存 2/2 根因完整 |
| 最终 B 集成分支 | Python 190 项中 183 通过、7 项 E5 按环境跳过；Go 测试和 vet 通过。7 项 E5 已在原模型环境通过，B 检索包源码未变化 |

沿用上一轮的 macOS 26.5.1 / arm64、Go 1.22.12、原 B Python 3.9.6 模型环境
和轻量 Python 3.11.18 协调器。没有新增模型或依赖下载。Go 在本机使用
`GOFLAGS='-ldflags=-linkmode=external'`；所有缓存及临时输出在项目内。

由于两个 Python 环境分开，驱动中显式选择原 B worker；独立参考使用另一个
3.9 进程直接调用 B 的 Python API，再让 C 的原比较函数逐位核对。
只适配解释器选择和参考进程边界，不改案例、文本、缓存或评分。
这不是宣称单环境 CLI 在本机原样执行。常规单环境的标准入口为：

- [006 的九组复现命令](https://github.com/eyesofish/ecs282-skill-routing/blob/a5523d0f1ac8b4042b271b6af271cfcc4b43f8c5/specs/006-dev105-retrieval/quickstart.md)
- [007 的 dev 离线命令](https://github.com/eyesofish/ecs282-skill-routing/blob/8b9e883a2e41340785ed20072548000e31577dfc/specs/007-cohort-runner/quickstart.md)

本机完整日志、18 份预测/审计/评分、独立参考、负例和修复副本位于
`.cache/review-pr16/`；精简证据见
[c-dense-review.json](../../reports/person_b/c-dense-review.json)。
完整原始查询、排名、模型和向量缓存均不作为本轮新增提交。

## 尚需队友完成

1. C 同步 B 中已验证的诊断修复，按依赖调整目标分支并推进 #14 → #16 → #19；
   本轮未合并这些 PR。#13 是已入 main 功能的审查窗口；旧 #4 的关闭/整理由 C 决定。
2. A 的 #11 冻结正式历史及生成配置，之后才进行正式主测试和诊断实验。
3. A/C 为诊断集配对分析确认 `dependent-no-history` / `dependent-related-*` 条件。
   当前 A 分析器使用 `no-history` 和 `^(related|unrelated)-(\d+)$`，C 的 #19 文档也
   明确列出此依赖。B 不代改正式评分或分析接口。
4. B 的 PR #17 等待团队评审。代码、全量资源验证、基线实验和当前可用 C 联调
   已交付；合并、正式数据生成和付费调用不在本轮执行范围内。
