# ECS 282 — Skill Routing

研究长对话中的技能检索，以及查询改写对检索效果的影响。当前分支
`feat/skill-retrieval` 提供 Person B 的 BM25、multilingual E5 和 RRF 检索模块。

## 从哪里开始

| 你想了解什么 | 文档 |
|---|---|
| 项目分工、目录用途、运行顺序、还有什么没完成 | [项目导航](docs/PROJECT_GUIDE.md) |
| 首次安装、准备数据和模型、构建缓存、运行实验 | [运行指南](docs/retrieval-usage.md) |
| C 如何调用 B，以及 A/C 合同的区别 | [B 交接说明](docs/B_HANDOFF.md) |
| 输入输出、256-token 规则、排序和缓存身份 | [检索合同](docs/skill-retrieval.md) |
| 实际全库验证、dev 指标和延迟 | [全库结果](docs/person-b-full-results.md) |

## 已完成与尚待对接

已在 A 的固定版本 **79,141 条候选库**上构建并验证完整 E5 缓存，
通过 32 项测试，完成 Stage 1 和 15 条 dev 的 Python 检索→A 评分闭环。
当前结果是 **dev 集的 Query Only**，不代表完整历史实验。

在已核对的 A/C 版本中，C 的正式 Go/Python 适配与改写实现、A 的正式固定
历史案例仍待提供；Go 调用尚未验证。版本号和证据见交接说明。

## 已准备好本地资源时

以下命令在仓库根目录运行，要求项目 `.venv/`、E5 模型和完整数据/缓存已准备好：

```sh
.venv/bin/python -B -m scripts.project_python -m examples.person_b_search \
  --method rrf --query 'Calculate mass from a mesh and material density'
```

首次克隆请先按[运行指南](docs/retrieval-usage.md)准备资源。
Git 中只保存代码、文档、合成小样例、实验配置和精简报告；
依赖包、模型、真实数据、向量缓存及临时预测均留在被忽略的本地目录。
