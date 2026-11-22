# DeepSeek 查询改写与 BM25 联调

从 `004-deepseek-bm25` 分支的仓库根目录运行。先按 [003 的一次性准备步骤](../003-dev15-bm25-baseline/quickstart.md#一次性准备)准备 Python 环境、固定 B 检出、Hard 候选库和本地 tokenizer。两种策略可共用这些资产。DeepSeek 的密钥由发起命令的进程从 `DEEPSEEK_API_KEY` 环境变量读取。

如果 Windows 已经保存了用户级密钥，而当前 PowerShell 在保存密钥之前启动，可以在该窗口执行这行命令：

```powershell
$env:DEEPSEEK_API_KEY = [Environment]::GetEnvironmentVariable('DEEPSEEK_API_KEY', 'User')
```

## 运行两条带历史的 dev 案例

```sh
python scripts/integration/run_deepseek_smoke.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --output-dir ../rewrite-runs/first
```

命令为同一道系外行星题分别选取相关和无关的 500-token 档历史。C 对每条案例请求一次改写，再用 B 检索。默认使用 `deepseek-flash`、关闭思考模式、温度 0、最多生成 128 tokens。API 调用按实际 token 用量计费，`--rewrite-model` 可以指定要记录和测试的模型。每次实跑使用一个新目录。[DeepSeek 官方模型与计费说明](https://api-docs.deepseek.com/quick_start/pricing/)

| 本轮文件 | 检查内容 |
|---|---|
| `runner/query-audit.jsonl` | 每个案例的 `rewrite.query`、请求及返回模型、提示版本、请求时间、用量和耗时，以及 B 实际生效的查询。 |
| `runner/predictions.jsonl` | C 交给 A 的前 20 个原始技能 ID。 |
| `rewrites.jsonl`、`reference.jsonl`、`parity.json` | 同一份改写交给 B 独立检索。两条案例总计 40 个位置，均应相同。 |
| `evaluation.json`、`result.json` | A 的原始严格评分报告，以及预检、C、参考检索、排名对照和评分的结果。 |

## 复核已有改写

首次真实联调的 HTTP 状态、用量和 40 个名次的核验结果见[实测记录](validation.md)。

在仓库根目录执行下面的命令，可用已保存的文本重新生成参考排名。这一步完全在本地执行。将 `--output` 指向尚未存在的文件。

```sh
python scripts/integration/reference_bm25.py --retrieval-repo ../bm25-retrieval --model-dir ../bm25-assets/model --candidates ../bm25-assets/candidates.jsonl --cases ../rewrite-runs/first/rewrites.jsonl --output ../rewrite-runs/replayed-reference.jsonl
```

程序也支持直接从 Go CLI 运行经过校验的案例文件。在原 BM25 参数上设置 `--strategy query_rewriting`，并按需传入 `--rewrite-model` 和 `--rewrite-timeout`。每题分别保留改写阶段与检索阶段的错误和审计记录。使用 `--strategy query_only` 时仍可以离线运行原基线。
