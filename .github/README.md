# C 模拟运行器的 CI

对应 Spec Kit 的 T014 验收任务。配置文件是 [go-ci.yml](workflows/go-ci.yml)。
配置随 [C 实现 PR #4](https://github.com/eyesofish/ecs282-skill-routing/pull/4) 交付，依赖同一 PR 中的 Go 实现、go.mod/go.sum、Schema、测试及 examples。

[首次 GitHub Actions 实跑](https://github.com/eyesofish/ecs282-skill-routing/actions/runs/43659867461)已通过：Linux amd64 / Go 1.22.12、Windows amd64 / Go 1.27.4。对应提交 78ad8af；后续提交以 PR Checks 为准。

## 什么时候运行

- 向 main 提交 PR，或给该 PR 推送新提交。
- 合并后 main 更新。
- 配置进入默认分支后，也可在 Actions 页面手动运行。

每次运行检查两组环境：Ubuntu + Go 1.22.x（当前最低兼容目标），Windows + Go stable。
固定的检查名是 `Go checks (ubuntu-latest, 1.22.x)` 和 `Go checks (windows-latest, stable)`。
将来修改 go.mod 的最低版本时，同步修改 CI 矩阵。

## 检查内容

1. gofmt 格式检查，只报告问题，不自动修改代码。
2. 下载并校验依赖。
3. `go test ./... -count=1 -timeout=2m`，包括 UT 和文件集成测试。
4. `go vet ./...` 与编译。
5. 用编译产物跑三条样例：正常时退出 0；第二条故意失败时退出 1，第三条继续。
   同时核对逐条结果、模拟标记、摘要、输入哈希及输入未被修改。

依赖下载需要联网；测试不需要 Python、GPU、模型密钥或真实检索服务，也不计算正式指标。
后续 A/B 的测试和跨模块联调需要各自接入，当前绿色结果只证明 C 的这些检查通过。

## 本地重现

在仓库根目录运行；smoke 脚本使用 PowerShell 7+（`pwsh`）。

```powershell
go test ./... -count=1 -timeout=2m
go vet ./...
$ciTemp = Join-Path ([System.IO.Path]::GetTempPath()) ('ecs282-ci-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $ciTemp | Out-Null
go build -o "$ciTemp/runner.exe" ./cmd/runner
pwsh -NoProfile -File .github/scripts/smoke-runner.ps1 -RunnerPath "$ciTemp/runner.exe" -OutputRoot "$ciTemp/smoke"
```

脚本保留临时目录里的结果供检查；每次使用新目录。Linux 上二进制也沿用 runner.exe 文件名，仍是 Linux 可执行文件。

## 合并约定

PR 的两个检查都通过，并由另一位同学 review 后合并。CI 不自动处理冲突，也不自动合并。
此配置不会修改 GitHub 分支保护设置；如果要强制禁止未通过检查的合并，需要在仓库设置中另行启用 required checks。
