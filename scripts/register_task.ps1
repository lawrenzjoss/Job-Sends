# Registers a Windows scheduled task that runs jobpilot every day.
# Usage (PowerShell, from the project folder):
#   powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 08:00
# Remove it again with:
#   Unregister-ScheduledTask -TaskName jobpilot-daily -Confirm:$false
param(
    [string]$Time = "08:00",
    [string]$TaskName = "jobpilot-daily"
)
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "scripts\run_daily.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
# Runs only while you are logged in: PDF conversion uses Microsoft Word, which needs your session.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "jobpilot: find, score and tailor jobs; ask for approval" -Force
Write-Host "Registered '$TaskName' daily at $Time. Logs: $root\logs\scheduled.log"
