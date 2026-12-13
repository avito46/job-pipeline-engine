param(
    [string]$TaskName = "AutonomousJobEngine",
    [string]$MorningTime = "10:00",
    [string]$EveningTime = "18:00",
    [string]$PythonExe = "python",
    [switch]$Unregister
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$RunnerScript = Join-Path $PSScriptRoot "run_local_pipeline.ps1"

if ($Unregister) {
    foreach ($suffix in @("Morning", "Evening")) {
        $fullName = "${TaskName}_${suffix}"
        schtasks.exe /Delete /TN $fullName /F 2>$null | Out-Null
        Write-Host "Removed scheduled task (if present): $fullName"
    }
    exit 0
}

if (-not (Test-Path $RunnerScript)) {
    throw "Runner script not found: $RunnerScript"
}

$action = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunnerScript`" -PythonExe `"$PythonExe`""

$schedules = @(
    @{ Name = "${TaskName}_Morning"; Time = $MorningTime },
    @{ Name = "${TaskName}_Evening"; Time = $EveningTime }
)

foreach ($item in $schedules) {
    schtasks.exe /Create /TN $item.Name /TR $action /SC DAILY /ST $item.Time /F
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to register scheduled task $($item.Name)"
    }
    Write-Host "Registered Windows Task Scheduler job '$($item.Name)' daily at $($item.Time)"
}

Write-Host ""
Write-Host "Verify with: schtasks /Query /TN ${TaskName}_Morning /V /FO LIST"
Write-Host "Run manually: powershell -File `"$RunnerScript`""
