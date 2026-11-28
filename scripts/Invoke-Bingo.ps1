param(
    [Parameter(Mandatory)] [string] $ConfigPath,
    [Parameter(Mandatory)] [string] $Python,
    [string] $DueTask = 'TrifectaBingoDue'
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$log = Join-Path (Split-Path -Parent $ConfigPath) 'reconcile.log'
Push-Location -LiteralPath $repo
try {
    $ErrorActionPreference = 'Continue'
    try {
        $result = & $Python -B -m bingo --config $ConfigPath reconcile 2>> $log
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = 'Stop'
    }
    if ($code -eq 75) { exit 0 }
    if ($code -ne 0) {
        Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) reconcile failed with exit $code"
        exit $code
    }
    $receipt = ($result -join [Environment]::NewLine) | ConvertFrom-Json
    $task = Get-ScheduledTask -TaskName $DueTask -ErrorAction SilentlyContinue
    $existing = $task.Triggers | Select-Object -First 1
    if ($receipt.nextDueUtc) {
        $target = [DateTimeOffset]::Parse($receipt.nextDueUtc)
        if ($target -le [DateTimeOffset]::UtcNow) { exit 0 }
        if (-not $existing -or [DateTimeOffset]::Parse($existing.StartBoundary) -ne $target) {
            $trigger = New-ScheduledTaskTrigger -Once -At $target.LocalDateTime
            $trigger.StartBoundary = $target.UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ')
            Set-ScheduledTask -TaskName $DueTask -Trigger $trigger | Out-Null
        }
        $task = Get-ScheduledTask -TaskName $DueTask
        if ($task.State -eq 'Disabled') { Enable-ScheduledTask -TaskName $DueTask | Out-Null }
    } elseif ($task -and $task.State -notin @('Disabled', 'Running')) {
        Disable-ScheduledTask -TaskName $DueTask | Out-Null
    }
} catch {
    Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) $($_.Exception.Message)"
    exit 1
} finally {
    Pop-Location
}
