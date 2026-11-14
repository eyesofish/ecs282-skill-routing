# 实现后的验收指南

本页说明后续实现完成后怎样验证设计。当前阶段只有文档与 Schema 更新，
未知字段保留仍未实现；本轮没有运行下面的 Go 验收，也没有观察到本次 TDD 的 Red/Green。
文档草稿 PR 不包含 Go 实现，命令需在具备实现和 examples 的 C 工作分支运行。

## 1. 准备

在 VS Code 打开 ecs282-skill-routing 仓库根目录。准备 Go 1.22 或更新版本；
本机已安装 1.27.4。后续实现会固定 Schema 库版本并提交 go.mod/go.sum。

```powershell
go version
go mod download
```

依赖准备好后，模拟运行和验收可离线完成，无需 Python、GPU 或模型密钥。

## 2. 第一条 TDD 练习

实现阶段先新增 TestCasePreservesUnknownFieldRoundTrip，再执行：

```powershell
go test ./internal/runner -run '^TestCasePreservesUnknownFieldRoundTrip$' -count=1
```

输入是完整合法案例加 source_note。测试先要求读取成功，再要求重新序列化后字段和值还在。
在当前实现上，预期因拒绝未知字段而失败；必须实际观察错误原因后再修改实现。
只删除严格开关但丢失字段，也不能通过此测试。

最小实现通过后，再增加历史消息扩展、大整数/嵌套值/null、答案字段隔离等相关测试。

## 3. 完整回归

```powershell
go test ./...
go vet ./...
```

测试应覆盖 [plan 的验收对应表](plan.md#测试安排从验收例子推导)，不能仅凭旧测试全绿认定新规则已完成。

## 4. 正常模拟运行

每次使用新的输出目录：

```powershell
go run ./cmd/runner --input examples/cases.dev.jsonl --output-dir runs/plan-ok-01 --run-id plan-ok-01 --retriever mock
Get-Content runs/plan-ok-01/predictions.jsonl
Get-Content runs/plan-ok-01/run_config.json
```

预期三条模拟记录，3 成功、0 失败，completed。返回的是 demo ID，不是检索质量结果。

## 5. 第二条检索失败

```powershell
go run ./cmd/runner --input examples/cases.dev.jsonl --output-dir runs/plan-error-01 --run-id plan-error-01 --retriever mock --mock-fail-on-call 2
```

预期仍有三条记录，第二条包含错误、第三条正常；2 成功、1 失败，
completed_with_errors，命令非零退出。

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
取消和写入/关闭失败用可控故障测试验证“未完成、无完成摘要”，不通过填满磁盘来测试。

## 本轮设计验证

本轮只核对文档、共享 Schema 及设计验收例子。Go 实现与测试文件保持原样；
后续验证结果另行记录，不覆盖 2026-11-13 的历史验证记录。