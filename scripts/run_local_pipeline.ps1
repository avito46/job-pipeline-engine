param(
    [string]$PythonExe = "python",
    [switch]$DryRun,
    [switch]$RecheckLinkedIn,
    [switch]$SkipGitPush
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

# Load .env variables into process environment if .env exists
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $key = $parts[0].Trim()
            $val = $parts[1].Trim().Trim('"').Trim("'")
            [System.Environment]::SetEnvironmentVariable($key, $val, "Process")
        }
    }
}

if ($DryRun) {
    $env:DRY_RUN = "true"
}

Write-Host "[$(Get-Date -Format o)] Running Autonomous Job Engine..."
if ($RecheckLinkedIn) {
    & $PythonExe -u -m src.main --recheck-linkedin
} else {
    & $PythonExe -u -m src.main
}
if ($LASTEXITCODE -ne 0) {
    throw "Pipeline failed with exit code $LASTEXITCODE"
}

if (-not $SkipGitPush -and (Test-Path (Join-Path $RepoRoot ".git"))) {
    git add data/jobs.db docs/index.html
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) {
        git commit -m "chore: local run update jobs.db and filter board [skip ci]"
        $hasOrigin = git remote | Select-String -Pattern "^origin$" -Quiet
        if ($hasOrigin) {
            git push
        } else {
            Write-Host "No 'origin' remote configured; skipped git push."
        }
    } else {
        Write-Host "No database or Filter Board changes to commit."
    }
}
