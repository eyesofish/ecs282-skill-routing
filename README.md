# ecs282-skill-routing

ECS 282 三人课程项目：研究对话历史如何影响 skill 检索。

当前已有 C 的第一版 Go 实验运行器。它读取三条真实任务，调用模拟检索器，
把每条结果保存下来。还没有接入 A 的正式数据/评分程序、B 的真实检索或查询改写模型。
后续查询改写计划由 Go 调用 DeepSeek API，不要求本地部署生成模型。

## 先跑一次

在 VS Code 中打开本仓库，从仓库根目录运行。需要 Go 1.22 或更新版本，
首次下载已固定版本的 Go 依赖；模拟运行无需 Python、模型、GPU 或密钥。

```powershell
go version
go mod download
go test ./...
go run ./cmd/runner --input examples/cases.dev.jsonl --output-dir runs/my-first-run --run-id my-first-run --retriever mock
```

正常会显示 `Processed 3 cases: 3 succeeded, 0 failed.`。
`runs/my-first-run` 中有：

- `predictions.jsonl`：一行一个任务的模拟排名。
- `run_config.json`：本次参数、输入校验值、代码版本与成功/失败数量。

```powershell
Get-Content runs/my-first-run/predictions.jsonl
Get-Content runs/my-first-run/run_config.json
```

每条都有 `simulated: true`、`method: mock`，返回相同的 demo ID 是正常现象。
这证明读取、调用、保存接通了，不表示 skill 检索成功，不能用这些结果算实验分数。
第二次运行请换一个输出目录，程序会拒绝覆盖已有结果。

Go 刚安装后，如果终端仍提示找不到 go，请完全退出并重新打开 VS Code。
安装说明与 Spec Kit 的使用见 [本地开发说明](docs/LOCAL_DEVELOPMENT.md)。

## 故意让第二条失败

```powershell
go run ./cmd/runner --input examples/cases.dev.jsonl --output-dir runs/my-error-run --run-id my-error-run --retriever mock --mock-fail-on-call 2
```

这次应得到 2 条成功、1 条失败，三条结果都保留，程序退出非零。
配置中的状态为 `completed_with_errors`。没有有效完成摘要的目录不能当完整运行。

## 从哪里读代码

1. [模拟检索器](internal/runner/mock.go)：最短；看到它如何返回固定列表。
2. [输入检查](internal/runner/cases.go)：LoadCases 校验整批输入，Case 保留普通扩展字段。
3. [运行流程](internal/runner/runner.go)：Run 逐条调用，关联案例，记录失败并继续。
4. [命令入口](cmd/runner/main.go)和[结果保存](cmd/runner/output.go)：参数、文件、退出码及完成摘要。
5. 同目录的 `_test.go`：展示正常情况和容易出错的情况。

未来接 B 时，增加一个实现 Retriever 接口的适配器。
接口只接收 query 和 topK，因此不需要把历史或答案传给 B。
当前 CLI 只开放 mock；真实后端和标记变更需要另开开发任务。

## 协作与 Spec Kit

- [第一轮分工 Issue #2](https://github.com/eyesofish/ecs282-skill-routing/issues/2)
- [接口讨论稿](docs/INTERFACES_DRAFT.md)
- [当前功能规格](specs/001-mock-experiment-runner/spec.md)
- [任务清单](specs/001-mock-experiment-runner/tasks.md)
- [当前验收结果](specs/001-mock-experiment-runner/validation-current.md)
- [Linux / Windows CI 检查与本地重现](.github/README.md)
- [完整运行与验收步骤](specs/001-mock-experiment-runner/quickstart.md)
- [给 Fan / Serena 的交接说明](docs/C_HANDOFF.md)
- [样例来源](examples/README.md)
