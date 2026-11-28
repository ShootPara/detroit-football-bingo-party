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
    $privateDir = Split-Path -Parent $ConfigPath
    $request = Join-Path $privateDir 'rehearse.request'
    if (Test-Path -LiteralPath $request) {
        try {
            $report = & $Python -B -m bingo.rehearse $ConfigPath 2>> $log
            if ($LASTEXITCODE -ne 0) { throw 'Scheduled readiness rehearsal failed; see reconcile.log' }
            $report | Set-Content -LiteralPath (Join-Path $privateDir 'rehearsal.json') -Encoding UTF8
        } finally {
            Remove-Item -LiteralPath $request
        }
    }
    $receipt = ($result -join [Environment]::NewLine) | ConvertFrom-Json
    $scheduler = New-Object -ComObject 'Schedule.Service'
    $scheduler.Connect()
    $folder = $scheduler.GetFolder('\')
    $task = $folder.GetTask($DueTask)
    $definition = $task.Definition
    $trigger = $definition.Triggers.Item(1)
    if ($receipt.nextDueUtc) {
        $target = [DateTimeOffset]::Parse($receipt.nextDueUtc)
        if ($target -le [DateTimeOffset]::UtcNow) { exit 0 }
        if ([DateTimeOffset]::Parse($trigger.StartBoundary) -ne $target -or -not $task.Enabled) {
            $trigger.StartBoundary = $target.UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ')
            $definition.Settings.Enabled = $true
        } else { exit 0 }
    } elseif ($task.Enabled -and $task.State -ne 4) {
        $definition.Settings.Enabled = $false
    } else { exit 0 }
    # Update just the due task. Preserve its principal and existing descriptor.
    $updateWithoutAclChange = 0x04 -bor 0x10
    $logonS4U = 2
    $folder.RegisterTaskDefinition($DueTask, $definition, $updateWithoutAclChange, $definition.Principal.UserId, $null, $logonS4U, $null) | Out-Null
} catch {
    Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) $($_.Exception.Message)"
    exit 1
} finally {
    Pop-Location
}
