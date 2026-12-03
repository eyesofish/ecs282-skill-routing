# T014: verify the compiled CLI, including its actual process exit codes.
# Requires PowerShell 7+, available on both GitHub-hosted runner platforms.
param(
    [Parameter(Mandatory = $true)][string]$RunnerPath,
    [Parameter(Mandatory = $true)][string]$OutputRoot
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# The injected failure must return 1; inspect it explicitly below.
$PSNativeCommandUseErrorActionPreference = $false

$RunnerPath = (Resolve-Path -LiteralPath $RunnerPath).Path
$inputPath = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../examples/cases.dev.jsonl')).Path
$inputHash = (Get-FileHash -LiteralPath $inputPath -Algorithm SHA256).Hash
$cases = @(Get-Content -LiteralPath $inputPath | Where-Object { $_.Trim() } | ForEach-Object { $_ | ConvertFrom-Json })
if ($cases.Count -ne 3) { throw 'The smoke fixture must contain exactly three cases.' }

# A fresh directory also makes repeated local runs safe for previous results.
New-Item -ItemType Directory -Path $OutputRoot -ErrorAction Stop | Out-Null
$OutputRoot = (Resolve-Path -LiteralPath $OutputRoot).Path

foreach ($failOnCall in @(0, 2)) {
    $runID = "ci-fail-$failOnCall"
    $outputPath = Join-Path $OutputRoot $runID
    $arguments = @('--input', $inputPath, '--output-dir', $outputPath,
        '--run-id', $runID, '--retriever', 'mock', '--mock-fail-on-call', "$failOnCall")
    & $RunnerPath @arguments
    $actualExitCode = $LASTEXITCODE
    $expectedExitCode = if ($failOnCall -eq 0) { 0 } else { 1 }
    if ($actualExitCode -ne $expectedExitCode) {
        throw "${runID}: exit $actualExitCode, expected $expectedExitCode."
    }

    $summary = Get-Content -LiteralPath (Join-Path $outputPath 'run_config.json') -Raw | ConvertFrom-Json
    $predictions = @(Get-Content -LiteralPath (Join-Path $outputPath 'predictions.jsonl') | ForEach-Object { $_ | ConvertFrom-Json })
    $expectedStatus = if ($failOnCall -eq 0) { 'completed' } else { 'completed_with_errors' }
    if ($summary.status -cne $expectedStatus -or $summary.total -ne 3 -or
        $summary.succeeded -ne (3 - $expectedExitCode) -or $summary.failed -ne $expectedExitCode -or
        $summary.simulated -ne $true -or $summary.method -cne 'mock' -or
        $summary.run_id -cne $runID -or $summary.input_sha256 -ine $inputHash) {
        throw "${runID}: incorrect summary."
    }
    if ($predictions.Count -ne 3) { throw "${runID}: missing predictions." }
    for ($i = 0; $i -lt 3; $i++) {
        $p = $predictions[$i]
        if ($p.case_id -cne $cases[$i].case_id -or $p.task_id -cne $cases[$i].task_id -or
            $p.run_id -cne $runID -or $p.simulated -ne $true -or $p.method -cne 'mock') {
            throw "${runID}: incorrect identity, order or mock marker at index $i."
        }
        if ($failOnCall -eq 2 -and $i -eq 1) {
            if ($p.status -cne 'error' -or $p.error.code -cne 'retrieval_failed' -or
                [string]::IsNullOrWhiteSpace($p.error.message) -or $p.PSObject.Properties['ranked_skill_ids']) {
                throw "${runID}: the second case must contain an error and no ranking."
            }
        } elseif ($p.status -cne 'ok' -or
            (($p.ranked_skill_ids -join ',') -cne 'demo/alpha,demo/beta,demo/gamma')) {
            throw "${runID}: expected a successful mock ranking at index $i."
        }
    }
    if (Test-Path -LiteralPath (Join-Path $outputPath 'run_config.json.tmp')) {
        throw "${runID}: completion left a temporary summary."
    }
    Write-Host "PASS ${runID}: exit=$actualExitCode status=$expectedStatus records=3"
}

if ((Get-FileHash -LiteralPath $inputPath -Algorithm SHA256).Hash -cne $inputHash) {
    throw 'The runner modified the input file.'
}
# Do not leak the expected failure's exit code to the Actions PowerShell wrapper.
$global:LASTEXITCODE = 0
