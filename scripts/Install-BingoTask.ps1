param(
    [Parameter(Mandatory)] [string] $ConfigPath,
    [Parameter(Mandatory)] [string] $Python,
    [string] $TaskUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
)

$ErrorActionPreference = 'Stop'
$config = (Resolve-Path -LiteralPath $ConfigPath).Path
$interpreter = (Resolve-Path -LiteralPath $Python).Path
$wrapper = Join-Path $PSScriptRoot 'Invoke-Bingo.ps1'
$repo = Split-Path -Parent $PSScriptRoot
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not [Security.Principal.WindowsPrincipal]::new($identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Windows requires an elevated PowerShell session to install the unattended tasks.'
}
$shell = (Get-Command powershell.exe).Source
$reconcileTask = 'TrifectaBingoReconcile'
$dueTask = 'TrifectaBingoDue'
$actionArgs = '-NoProfile -NonInteractive -File "{0}" -ConfigPath "{1}" -Python "{2}"' -f $wrapper, $config, $interpreter
$action = New-ScheduledTaskAction -Execute $shell -Argument $actionArgs -WorkingDirectory $repo
$principal = New-ScheduledTaskPrincipal -UserId $TaskUser -LogonType S4U -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
$repeating = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 5)
$atStartup = New-ScheduledTaskTrigger -AtStartup
Push-Location -LiteralPath $repo
try {
    $ErrorActionPreference = 'Continue'
    $json = & $interpreter -B -m bingo --config $config reconcile
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "Initial reconciliation failed with exit $code" }
    $nextDue = ($json -join [Environment]::NewLine | ConvertFrom-Json).nextDueUtc
} finally {
    $ErrorActionPreference = 'Stop'
    Pop-Location
}
$target = if ($nextDue) { [DateTimeOffset]::Parse($nextDue) } else { [DateTimeOffset]::Now.AddYears(1) }
$initialDue = New-ScheduledTaskTrigger -Once -At $target.LocalDateTime
$initialDue.StartBoundary = $target.UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ')

Register-ScheduledTask -TaskName $dueTask -Action $action -Trigger $initialDue -Principal $principal -Settings $settings -Description 'Generate the confirmed football bingo pack at its UTC due time' -Force | Out-Null
if (-not $nextDue) { Disable-ScheduledTask -TaskName $dueTask | Out-Null }
$scheduler = New-Object -ComObject 'Schedule.Service'
$scheduler.Connect()
$registered = $scheduler.GetFolder('\').GetTask($dueTask)
$taskSid = [Security.Principal.NTAccount]::new($TaskUser).Translate([Security.Principal.SecurityIdentifier]).Value
$security = $registered.GetSecurityDescriptor(4)
$readAce = "(A;;FR;;;$taskSid)"
$updateAce = "(A;;FRFWFX;;;$taskSid)"
if ($security.Contains($readAce)) { $security = $security.Replace($readAce, $updateAce) }
elseif (-not $security.Contains($updateAce)) { throw 'The due task principal does not have its expected access entry.' }
$registered.SetSecurityDescriptor($security, 0x10)
Register-ScheduledTask -TaskName $reconcileTask -Action $action -Trigger @($atStartup, $repeating) -Principal $principal -Settings $settings -Description 'Reconcile the local game schedule and static bingo release' -Force | Out-Null
Start-ScheduledTask -TaskName $reconcileTask
