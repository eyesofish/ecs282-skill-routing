# 本地怎么开发

## 你现在有了什么

- Go：编译、运行、测试工具。本机已安装官方 go1.27.4 Windows amd64 归档，校验 SHA256 后解压到用户目录。
- Spec Kit：已经在本仓库 `.agents/skills` 与 `.specify` 中配置好。
- C 第一版：用真实请求样例与模拟检索，练习文件读取、接口和错误处理。

Go 安装在当前用户的 LocalAppData/Programs/Go/go1.27.4/go，bin 已加入用户 PATH。
没有更改机器级 PATH，也没有要求管理员安装。新电脑按 [Go 官方指南](https://go.dev/doc/install) 安装。
若当前 VS Code 继承了旧 PATH，需要完全退出重新打开。
也可以只在当前 PowerShell 会话刷新 PATH：

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
go version
```

在 ecs282-skill-routing 目录运行 README 的命令。上一级 ecs282 不是这个 Go module 的根目录。

## 这次 Spec Kit 做了什么

本次是在当前 Codex 对话中读取仓库的 speckit-* 技能并执行其流程，
使用了仓库内的模板解析、功能目录创建、前置检查与任务模板脚本。
不是在 PowerShell 中运行名为 `$speckit-specify` 的程序。

| 步骤 | 你可以打开的文件 | 大白话 |
| --- | --- | --- |
| constitution | `.specify/memory/constitution.md` | 规则草案：不带答案、不把模拟当实验、不覆盖结果 |
| specify | `specs/001-mock-experiment-runner/spec.md` | 第一版做什么，怎样算做完 |
| clarify | 同目录 `checklists/requirements.md` | 本轮已有上下文足够，没有额外问题 |
| plan | 同目录 `plan.md`、`research.md`、`contracts/cli.md` | Go 怎样组织，文件怎样交接 |
| tasks | 同目录 `tasks.md` | 写测试、写代码、运行检查的清单 |
| implement | `cmd/runner`、`internal/runner` | 最终实现 |

团队规则仍是草案，不表示 A/B 已正式确认。C 的模拟实现已通过验收，交付状态见 [交接说明](C_HANDOFF.md)。
真正 Git 分支仍为 feature/query-rewriting；001-mock-experiment-runner 是规格目录名。
Spec Kit 的 feature.json 是本机指向当前规格的文件，已经由其 gitignore 排除。

## 下次怎样用

在此仓库目录启动 Codex 对话。先说明你要新增的具体行为，例如：

```text
$speckit-specify
给实验运行器接入 B 提供的 Python 检索程序。
读取 B 的实际调用示例，保持现有预测格式；模拟和真实运行必须可区分。
先写需求规格。
```

需求清楚后再在 Codex 对话中使用 `$speckit-clarify`、`$speckit-plan`、
`$speckit-tasks`、`$speckit-implement`。技术方案写进 plan，需求写进 spec。
如果当前客户端没有发现这些技能，可明确让它读取 `.agents/skills/speckit-*/SKILL.md`，
或者在仓库目录重新启动 Codex 会话；不要把这些提示当 PowerShell 命令输入。

当前这一轮已完成 Spec → Plan → Tasks → 实现与验收；下一轮从明确一个新需求开始，不重复生成旧的 tasks。
先亲自运行 README 的演示，再读 mock.go 和 Run 函数。
接真实检索、调用 DeepSeek API 做查询改写、并发与断点续跑都属于后续功能，逐个添加。

## 本轮怎样验证

在仓库根目录运行 `go mod download`，再执行 `go test ./...`、`go vet ./...`。
Schema 校验使用 go.mod 固定的 jsonschema/v6；第一次准备依赖需要网络，准备后 mock 不访问外部服务。
本地验收环境是 Windows amd64 / Go 1.27.4；GitHub Actions 也已通过 Linux amd64 / Go 1.22.12 和 Windows amd64 / Go 1.27.4。配置和运行记录见 [CI 说明](../.github/README.md)。

编译命令为 `go build -o bin/runner.exe ./cmd/runner`；在 PowerShell 中用 `./bin/runner.exe` 运行。
精确退出码看 `$LASTEXITCODE`：成功 0、处理完但有错误 1、输入/文件/取消失败 1、参数错误 2。
`go run` 会包装程序的非零退出码，因此判断具体值要用编译后的程序。
完整成功、故障命令及输出解释见 [quickstart](../specs/001-mock-experiment-runner/quickstart.md)。
