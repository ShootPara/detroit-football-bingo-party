param(
    [Parameter(Mandatory)] [string] $ConfigPath,
    [Parameter(Mandatory)] [string] $Python
)

$ErrorActionPreference = 'Stop'
$config = (Resolve-Path -LiteralPath $ConfigPath).Path
$interpreter = (Resolve-Path -LiteralPath $Python).Path
$wrapper = Join-Path $PSScriptRoot 'Invoke-Bingo.ps1'
$repo = Split-Path -Parent $PSScriptRoot
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$shell = (Get-Command powershell.exe).Source
$reconcileTask = 'TrifectaBingoReconcile'
$dueTask = 'TrifectaBingoDue'
$actionArgs = '-NoProfile -NonInteractive -File "{0}" -ConfigPath "{1}" -Python "{2}"' -f $wrapper, $config, $interpreter
$action = New-ScheduledTaskAction -Execute $shell -Argument $actionArgs -WorkingDirectory $repo
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
$repeating = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 5)
$atStartup = New-ScheduledTaskTrigger -AtStartup
$initialDue = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddYears(1))

Register-ScheduledTask -TaskName $dueTask -Action $action -Trigger $initialDue -Principal $principal -Settings $settings -Description 'Generate the confirmed football bingo pack at its UTC due time' -Force | Out-Null
Disable-ScheduledTask -TaskName $dueTask | Out-Null
Register-ScheduledTask -TaskName $reconcileTask -Action $action -Trigger @($atStartup, $repeating) -Principal $principal -Settings $settings -Description 'Reconcile the local game schedule and static bingo release' -Force | Out-Null
Start-ScheduledTask -TaskName $reconcileTask
