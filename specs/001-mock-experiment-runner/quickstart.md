# 实现后的验收指南

本页对应已通过验收的 C 模拟运行器。完整结果见 [validation-current.md](validation-current.md)。
命令在实现分支 `feature/query-rewriting` 的仓库根目录运行；早期文档草稿 PR #3 不含 Go 程序。
示例只跑 mock，不调用真实检索或模型、不评分。

## 1. 准备

在 VS Code 打开 ecs282-skill-routing 仓库根目录。准备 Go 1.22 或更新版本；
本地测试版本为 Windows amd64 / Go 1.27.4；[CI](../../.github/README.md) 已在 Linux amd64 / Go 1.22.12 和 Windows amd64 / Go 1.27.4 实跑通过。
Schema 库版本已固定在 go.mod/go.sum。

```powershell
go version
go mod download
```

依赖准备好后，模拟运行和验收可离线完成，无需 Python、GPU 或模型密钥。

## 2. 第一条 TDD 练习

TestCasePreservesUnknownFieldRoundTrip 已新增并执行，可用以下命令重现：

```powershell
go test ./internal/runner -run '^TestCasePreservesUnknownFieldRoundTrip$' -count=1
```

输入是完整合法案例加 source_note。测试先要求读取成功，再要求重新序列化后字段和值还在。
旧实现实际因拒绝未知字段而失败；修改后当前测试已通过。
仅删除严格开关但丢失字段，仍无法通过后半段保留断言。

历史消息扩展、大整数/嵌套值/null、答案字段隔离等测试也已补齐，见 [三问与测试对应表](input-test-review.md)。

## 3. 完整回归

```powershell
go test ./...
go vet ./...
gofmt -l cmd contracts internal
go build -o bin/runner.exe ./cmd/runner
```

测试覆盖 SC-001～SC-009 的位置见验证记录。gofmt 命令应无输出。

## 4. 正常模拟运行

每次使用新的输出目录：

```powershell
./bin/runner.exe --input examples/cases.dev.jsonl --output-dir runs/plan-ok-01 --run-id plan-ok-01 --retriever mock
$LASTEXITCODE
Get-Content runs/plan-ok-01/predictions.jsonl
Get-Content runs/plan-ok-01/run_config.json
```

预期退出 0，三条模拟记录，3 成功、0 失败，completed。返回的是 demo ID，不是检索质量结果。

## 5. 第二条检索失败

```powershell
./bin/runner.exe --input examples/cases.dev.jsonl --output-dir runs/plan-error-01 --run-id plan-error-01 --retriever mock --mock-fail-on-call 2
$LASTEXITCODE
Get-Content runs/plan-error-01/predictions.jsonl
Get-Content runs/plan-error-01/run_config.json
```

预期仍有三条记录，第二条包含错误、第三条正常；2 成功、1 失败，
completed_with_errors，退出 1。这是预期演示故障，不是测试套件失败。
参数错误退出 2，输入/文件/取消失败退出 1；`go run` 会包装非零退出码，核对具体值应使用上述 exe。
如果没有正式 run_config.json，该目录就是未完成的运行，不能拿部分预测当完整结果。

## 6. 输入合同与未知字段

以一条完整合法案例为基础，每次只改变一项：

| 修改 | 预期 |
| --- | --- |
| 增加 source_note，或在 history 消息中增加普通元数据 | 接受；往返测试证明保留，检索请求不变 |
| 增加超过 JavaScript 安全整数范围的未知整数或嵌套对象 | 接受；值没有因 float64 转换而变化 |
| 增加 skill_names / gt_skill_ids / core_gt_ids / relevance / answer，包括藏在未知对象里 | 整批拒绝，指出字段；不创建结果目录 |
| 删除 current_request，或改成 null / 非字符串 / 全空白 | 整批拒绝 |
| 保留 current_request 并另加 CURRENT_REQUEST | 只使用精确的小写键，扩展值保留 |
| 重复对象键、重复 case_id、同一 task_id 跨 dev/test | 整批拒绝，并有可定位原因 |
| 输出目录已存在 | 退出失败，旧文件不变 |

往返保留属于输入层测试；预测文件本来就不要求包含未知字段。
取消和写入/关闭失败用可控故障测试验证“未完成、无完成摘要”，不通过填满磁盘来测试。对应测试已通过，可运行：

```powershell
go test ./cmd/runner -run '^TestOutput' -count=1 -v
```

完整说明见 [输出三问与测试对应表](output-test-review.md)。成功运行后只有正式 run_config.json；失败可能留下 run_config.json.tmp，后者不是完成标记。

## 本轮设计验证

输入保留、失败继续、取消和文件故障、精确退出码与大小边界均已验证。
38 个顶层测试、170 个子测试通过；执行记录见 [validation-current.md](validation-current.md)。
历史 validation.md 保留。这次完成的是 C 的模拟运行器；Python 检索适配、正式评分交接、DeepSeek 改写另开功能。

## 7. 依赖准备后的离线演示

已经完成下载和编译后，直接运行 exe 即可，不需要 Go 工具链或模型账户在运行时参与。
程序内嵌 Schema，不读取远程 Schema。验收曾在仓库外目录、GOPROXY/GOSUMDB 关闭、HTTP(S) 代理不可达且未传模型密钥的子进程里运行成功。
这不是操作系统级断网测试；完整联网隔离、macOS 和实际 Ctrl+C 信号未作人工验收，context 取消已由自动测试覆盖。Linux 和 Windows 的自动验收已在 GitHub Actions 通过。
