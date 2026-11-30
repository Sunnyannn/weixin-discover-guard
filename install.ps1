[CmdletBinding()]
param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$taskName = 'WeixinDiscoverGuard'
$envDir = Join-Path $root '.venv'
$venvPython = Join-Path $envDir 'Scripts\python.exe'
$venvPythonw = Join-Path $envDir 'Scripts\pythonw.exe'
$watchdog = Join-Path $root 'watchdog.py'

if ($root.StartsWith('\\')) { throw 'Use a local folder for the guard.' }
$account = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$existing = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions[0].Execute -ine $venvPythonw -or
    !$existing.Actions[0].Arguments.Contains($watchdog))) {
    throw "An existing task named $taskName points elsewhere. Stop and unregister it before replacing it."
}

if (!(Test-Path -LiteralPath $venvPython)) {
    & $Python -m venv $envDir
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the local Python environment.' }
}
& $venvPython -m pip install -r (Join-Path $root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install dependencies.' }
if (!(Test-Path -LiteralPath (Join-Path $root '.local\profile.json')) -or
    !(Test-Path -LiteralPath (Join-Path $root '.local\menu-text.png'))) {
    & $venvPython -X utf8 (Join-Path $root 'calibrate.py')
    if ($LASTEXITCODE -ne 0) { throw 'Calibration did not complete.' }
}

$action = New-ScheduledTaskAction -Execute $venvPythonw -Argument ('-X utf8 "{0}"' -f $watchdog) -WorkingDirectory $root
$logon = New-ScheduledTaskTrigger -AtLogOn -User $account
$check = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$check.Repetition.StopAtDurationEnd = $false
$principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $action -Trigger @($logon,$check) -Principal $principal -Settings $settings -Description 'Local Weixin Discover menu click guard for the current Windows account.' -Force | Out-Null
Start-ScheduledTask -TaskName $taskName -TaskPath '\'
Write-Output "Started $taskName. Logs: $root\.local"
