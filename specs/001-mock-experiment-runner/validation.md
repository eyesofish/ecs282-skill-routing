# 验证记录

环境：Windows amd64，官方 Go 1.27.4；本地日期 2026-11-13。

## 环境安装
- 官方下载元数据选择稳定版 go1.27.4.windows-amd64.zip。
- 实际 SHA256 与官方值一致：178ab98950ac69ab25069307dc6ade79f3816e414cce95b4da166a115cde1e7e。
- 解压到用户 LocalAppData/Programs/Go/go1.27.4/go，bin 加入用户 PATH。
- go version 输出 go version go1.27.4 windows/amd64。

## Spec Kit 执行记录
- 使用本地 resolve-template.ps1 解析 constitution-template 和 spec-template。
- 使用 create-new-feature.ps1 创建 001-mock-experiment-runner 目录和本机 feature 指针。
- 使用 check-prerequisites.ps1 -Json -PathsOnly 完成 clarify 路径检查；无关键歧义需要追问。
- 使用 setup-plan.ps1、setup-tasks.ps1 取得本项目生效模板。
- 按 speckit-plan 研究步骤执行一次独立只读设计检查，结果写入 research.md。
- check-prerequisites.ps1 -Json -RequireTasks -IncludeTasks 通过。
- requirements.md 的 12 项需求检查全部通过；无扩展 hooks 文件。
- Git 分支保持 feature/query-rewriting；脚本返回的 feature 名不是切换分支的证明。

## Red → Green
先写核心与 CLI 测试，使用 not implemented 占位实现运行 go test ./...。
测试实际失败：输入加载、结果输出、请求隔离、单条失败、取消及替换行为均未实现。
随后实现并 gofmt，go test ./... 两个包全部通过；go vet ./... 通过。

测试覆盖未知/答案字段、损坏 JSON、尾随对象、UTF-8、空历史、单行上限、
重复 case_id、跨 split、Query Only 的历史隔离、错误排名、单条失败、
返回切片复用、模拟标记、参数、输出文件与禁止覆盖。

## 实际运行
构建：go build -o bin/runner.exe ./cmd/runner，成功。

正常运行：
```powershell
./bin/runner.exe --input examples/cases.dev.jsonl --output-dir runs/verified-demo --run-id verified-demo --retriever mock
```
退出 0；3 条输出均有 simulated=true/method=mock，摘要 3 成功/0 失败。
摘要记录了输入 SHA256、源码 commit、code_dirty=true 和 Go 版本。

故障演示：
```powershell
./bin/runner.exe --input examples/cases.dev.jsonl --output-dir runs/verified-failure --run-id verified-failure --retriever mock --mock-fail-on-call 2
```
退出 1；3 条案例均保留，2 成功/1 失败；摘要为 completed_with_errors。

结果和二进制在 runs/、bin/，已加入 gitignore。它们是模拟验证，非检索效果实验。

## 当前边界
尚未接 A/B 实现、Qwen、评分器或 HTTP/Python 适配。
无真实候选池 membership 验证；模拟池只包含 demo ID。
全部样例先读入内存，因此限制为 32 MiB 输入；当前仅供小规模本地开发。
用户既有 PRD 和接口草案保留；没有提交、推送或部署。
