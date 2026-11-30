# Go 运行器的 CI

向 `main` 提交或更新 PR、推送到 `main` 时会触发双平台检查。工作流进入默认分支后也可手动运行。[工作流配置](workflows/go-ci.yml)

| 环境 | Go 测试命令 |
| --- | --- |
| Ubuntu，Go 1.22.x | `go test -race -count=1 -timeout=3m ./...` |
| Windows，Go stable | `go test -count=1 -timeout=3m ./...` |

两组环境都检查 Go 格式与依赖，运行 Python 桥测试和 `go vet`，并编译 CLI。冒烟测试使用三条样例，验证成功批次以状态码 0 退出，第二条检索失败的批次以状态码 1 退出且保留第三条结果。[冒烟测试](scripts/smoke-runner.ps1)

## 本地复验

在仓库根目录用 PowerShell 7 运行。桥测试使用 Python 3 标准库及本地测试后端。Ubuntu 的竞态检测需要可用的 C 编译器。

```powershell
$env:BM25_TEST_PYTHON = (Get-Command python -CommandType Application | Select-Object -First 1).Source
& $env:BM25_TEST_PYTHON -B -m unittest discover -s tests -p test_bm25_bridge.py -v
$testFlags = @('-count=1', '-timeout=3m')
if ($IsLinux) { $testFlags += '-race' }
go test @testFlags ./...
go vet ./...
$ciTemp = New-Item -ItemType Directory -Path (Join-Path ([System.IO.Path]::GetTempPath()) ('ecs282-ci-' + [guid]::NewGuid().ToString('N')))
go build -o "$ciTemp/runner.exe" ./cmd/runner
./.github/scripts/smoke-runner.ps1 -RunnerPath "$ciTemp/runner.exe" -OutputRoot "$ciTemp/smoke"
```
