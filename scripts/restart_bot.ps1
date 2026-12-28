# Update LazyHunt and restart its Task Scheduler task in one step (Windows).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\restart_bot.ps1 [-TaskName lazyhunt]
#
# 1. git pull --ff-only in this folder; if it fails, nothing else happens.
# 2. Ends the task, then kills whatever it left behind: the console running
#    the task's .bat (its window closes) and any bot.py of this folder.
#    Two bots on one Telegram token fight over the updates.
# 3. Starts the task again, which opens a fresh window.
param([string]$TaskName = "lazyhunt")

$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

Write-Host "Pulling the latest code..."
git pull --ff-only
if ($LASTEXITCODE -ne 0) {
    Write-Host "git pull failed: the bot was NOT restarted." -ForegroundColor Red
    exit 1
}

Write-Host "Stopping task $TaskName..."
schtasks /End /TN $TaskName | Out-Null

# What the task runs (its .bat), to find the console it opened.
$action = ""
try {
    $step = (Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop).Actions[0]
} catch {
    Write-Host "Task $TaskName not found." -ForegroundColor Red
    exit 1
}
$action = ([string]$step.Execute).Trim().Trim('"')
# "cmd.exe /c x.bat": the .bat is in the arguments; never match every cmd.exe.
if ((Split-Path -Leaf $action) -match '^(cmd|powershell|pwsh|wscript|cscript)(\.exe)?$') {
    $action = ([string]$step.Arguments).Trim()
}
# Only a full path is specific enough to find the task's console by.
if ($action -notmatch '\\') { $action = "" }

$leftovers = Get-CimInstance Win32_Process | Where-Object {
    $line = [string]$_.CommandLine
    $exe = [string]$_.ExecutablePath
    ($action -and $line -like "*$action*") -or
    ($line -like "*bot.py*" -and ($exe -like "$repo*" -or $line -like "*$repo*" -or $_.Name -eq "uv.exe"))
}
foreach ($p in $leftovers) {
    if ($p.ProcessId -eq $PID) { continue }
    taskkill /T /F /PID $p.ProcessId 2>$null | Out-Null
}
Start-Sleep -Seconds 2

Write-Host "Starting task $TaskName..."
schtasks /Run /TN $TaskName | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Could not start task $TaskName." -ForegroundColor Red
    exit 1
}
Write-Host "Done: code updated and bot restarted." -ForegroundColor Green
