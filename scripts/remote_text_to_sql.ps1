[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RemoteHost,

    [Parameter(Mandatory = $true)]
    [string]$RemoteProjectPath,

    [string]$RemoteNetwork = "simple-chat-tempate_default",
    [string]$BaseUrl = "http://simplechat-frontend",
    [string]$RemoteEnvFile = "",
    [string]$CommitMessage = "Update knowledge and remote Text-to-SQL E2E runner",
    [string[]]$CaseId = @(),
    [string]$LocalResultsDir = "artifacts/text_to_sql",
    [switch]$Push,
    [switch]$SkipDeploy,
    [switch]$SkipTest,
    [switch]$NoCache
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot

if ([string]::IsNullOrWhiteSpace($RemoteEnvFile)) {
    $RemoteEnvFile = "$RemoteProjectPath/.env.text-to-sql-e2e"
}

function Require-Command([string]$Name) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Required command not found: $Name"
    }
}

function Invoke-Checked([string]$FilePath, [string[]]$Arguments) {
    Write-Host "> $FilePath $($Arguments -join ' ')" -ForegroundColor DarkGray
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $($LASTEXITCODE): $FilePath"
    }
}

function Invoke-Remote([string]$Command) {
    Write-Host "> ssh $RemoteHost $Command" -ForegroundColor DarkGray
    & ssh $RemoteHost $Command
    if ($LASTEXITCODE -ne 0) {
        throw "Remote command failed with exit code $LASTEXITCODE"
    }
}

Require-Command "git"
Require-Command "ssh"
Require-Command "scp"

$repoRoot = (Resolve-Path ".").Path
$trackedPaths = @(
    "backend/Knowledge",
    "docs/text_to_sql_qa_test_cases.md",
    "tests/Dockerfile",
    "tests/requirements.txt",
    "tests/run_text_to_sql.py",
    "tests/README.md",
    "scripts/remote_text_to_sql.ps1"
)

Write-Host "Local repository: $repoRoot" -ForegroundColor Cyan
Write-Host ("Remote project:   {0}:{1}" -f $RemoteHost, $RemoteProjectPath) -ForegroundColor Cyan
Write-Host "Remote network:   $RemoteNetwork" -ForegroundColor Cyan
Write-Host "Base URL:         $BaseUrl" -ForegroundColor Cyan
Write-Host ""

Write-Host "Current worktree:" -ForegroundColor Yellow
git status --short

if (-not $Push) {
    Write-Host ""
    Write-Warning "Push is disabled. Use -Push after reviewing the staged paths."
}

if ($Push) {
    Write-Host "Staging only intended paths..." -ForegroundColor Yellow
    Invoke-Checked "git" (@("add", "--") + $trackedPaths)

    Write-Host "Staged changes:" -ForegroundColor Yellow
    git diff --cached --stat
    if (-not (git diff --cached --quiet)) {
        Invoke-Checked "git" @("commit", "-m", $CommitMessage)
    } else {
        Write-Host "No staged changes to commit." -ForegroundColor Yellow
    }

    Invoke-Checked "git" @("push")
}

if (-not $SkipDeploy) {
    Invoke-Remote "cd '$RemoteProjectPath' && git pull --ff-only && docker compose build && docker compose up -d --remove-orphans && docker compose ps"
    $testBuildArgs = "docker build"
    if ($NoCache) {
        $testBuildArgs += " --no-cache"
    }
    $testBuildArgs += " -f tests/Dockerfile -t heranchat-text-to-sql-e2e ."
    Invoke-Remote "cd '$RemoteProjectPath' && $testBuildArgs"
}

if (-not $SkipTest) {
    if (-not (Test-Path -LiteralPath $LocalResultsDir)) {
        New-Item -ItemType Directory -Force -Path $LocalResultsDir | Out-Null
    }

    $caseArgs = ""
    foreach ($id in $CaseId) {
        $caseArgs += " --case '$id'"
    }

    $testCommand = "cd '$RemoteProjectPath' && mkdir -p artifacts/text_to_sql && docker run --rm --network '$RemoteNetwork' --env-file '$RemoteEnvFile' -e BASE_URL='$BaseUrl' -e RESULTS_DIR=/results -v '$RemoteProjectPath/artifacts/text_to_sql:/results' heranchat-text-to-sql-e2e$caseArgs"
    Write-Host "Running remote E2E test..." -ForegroundColor Yellow
    & ssh $RemoteHost $testCommand
    $testExitCode = $LASTEXITCODE

    $artifactPath = (& ssh $RemoteHost "cd '$RemoteProjectPath' && ls -1t artifacts/text_to_sql/text_to_sql_*.json 2>/dev/null | head -n 1").Trim()
    if (-not [string]::IsNullOrWhiteSpace($artifactPath)) {
        Write-Host "Copying result artifact: $artifactPath" -ForegroundColor Yellow
        $scpSource = "{0}:{1}/{2}" -f $RemoteHost, $RemoteProjectPath, $artifactPath
        Invoke-Checked "scp" @($scpSource, $LocalResultsDir)
    } else {
        Write-Warning "No result artifact was found on the remote host."
    }

    if ($testExitCode -ne 0) {
        throw "Remote E2E runner returned exit code $testExitCode. The artifact was copied if available."
    }
}

Write-Host ""
Write-Host "Automation completed." -ForegroundColor Green
