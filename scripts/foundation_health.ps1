# Scheduler health: every job (last success, failures, due / blocked), the task state and the last run-log entry.
#   powershell -ExecutionPolicy Bypass -File scripts\foundation_health.ps1 [-Db data\foundation\pilot.db]
param([string]$Db = "data\foundation\pilot.db", [string]$TaskName = "VietEquity Foundation")
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
& (Join-Path $root ".venv\Scripts\python.exe") -B src\foundation_scheduler.py status --db (Join-Path $root $Db)
$code = $LASTEXITCODE
schtasks /Query /TN $TaskName /V /FO LIST 2>$null | Select-String "Status|Last Run Time|Last Result|Next Run Time"
$log = Join-Path $root "logs\foundation\runs.jsonl"
if (Test-Path $log) { "last run: " + (Get-Content $log -Tail 1).Substring(0, [Math]::Min(400, (Get-Content $log -Tail 1).Length)) }
"health exit code: $code (0 ok, 1 overdue / failing, 2 blocked)"
exit $code
