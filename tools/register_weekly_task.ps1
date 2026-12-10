# Register (or remove / inspect) the weekly Veritas watchlist task.
# Pure ASCII on purpose: a .ps1 with non-ASCII text can be mis-read by Windows PowerShell 5.1.
param(
    [switch]$Remove,
    [switch]$Status
)

$ErrorActionPreference = 'Stop'
$name = 'Veritas_Weekly_Watchlist'
$root = Split-Path -Parent $PSScriptRoot
$py   = 'C:\Users\zhangjing\.workbuddy\binaries\python\envs\jp_course\Scripts\python.exe'

if ($Status) {
    Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue |
        Format-List TaskName, State
    Get-ScheduledTaskInfo -TaskName $name -ErrorAction SilentlyContinue |
        Format-List LastRunTime, LastTaskResult, NextRunTime
    exit 0
}

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed scheduled task: $name"
    exit 0
}

if (-not (Test-Path $py)) {
    Write-Host "ERROR: python not found at $py"
    exit 2
}

$action = New-ScheduledTaskAction -Execute $py -Argument 'run_watchlist.py' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Friday -At ([datetime]::Today.AddHours(7))
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Veritas weekly watchlist: 3 questions, every Friday 07:00' -Force | Out-Null

Write-Host "OK. Task registered: $name"
Write-Host "  Runs      : every Friday 07:00 (missed runs start as soon as the PC is on)"
Write-Host "  Command   : $py run_watchlist.py"
Write-Host "  Work dir  : $root"
Write-Host " "
Write-Host "Check it   : double-click this file again with the -Status argument,"
Write-Host "             or run:  powershell -File tools\register_weekly_task.ps1 -Status"
Write-Host "Remove it  : powershell -File tools\register_weekly_task.ps1 -Remove"
Write-Host " "
Write-Host "Tip: it only runs when you are logged on. If the PC is off on Friday,"
Write-Host "     Windows starts the task right after you log in."
