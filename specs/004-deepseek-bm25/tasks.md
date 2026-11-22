# 004 实现与测试

- [X] T001 接入 Go HTTP 客户端，固定提示与参数，识别超时、限流、空响应及未完成的改写。UT 为 `go test ./internal/runner -run '^TestDeepSeek' -count=1`。
- [X] T002 加入 `query_rewriting` 策略，把成功改写送入 B，单题失败时保存错误和可用审计。UT 为 `go test ./internal/runner -run 'TestRunRewrites|TestRunStopsAfterCancellationDuringRewrite|TestExcludeDeepSeekKey' -count=1`。
- [X] T003 接通 Go CLI 参数和输出。用模拟 HTTP 与真实 Python 进程桥核对改写、检索、预测及凭据隔离。UT 为 `go test ./cmd/runner -run '^TestDeepSeekCLI' -count=1`。
- [X] T004 建立固定两条历史的联调命令，保存改写并独立核对 40 个名次及 A 的严格评分。UT 为 `python -m unittest -v tests.test_deepseek_smoke`，涵盖调换名次、部分失败、模型不符及缺少密钥。
- [X] T005 完成真实服务验收。使用 [quickstart.md](quickstart.md) 的命令发起两次改写，记录 HTTP 结果、用量、排名对照与评分完整性。回归用例为 `python -m unittest discover -s tests -p 'test_dev15_bm25*.py' -v`，并在无密钥的进程中重新运行 003 全量基线。[实测记录](validation.md)
