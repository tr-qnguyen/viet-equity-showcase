# Installs the Viet Equity data-foundation task for the CURRENT Windows user (no administrator rights needed).
# Runs `foundation_scheduler.py run-due` every hour and 5 minutes after logon; a start missed while the computer
# was off runs when it is back (StartWhenAvailable). Least privilege, only while you are logged on, no stored password.
#   powershell -ExecutionPolicy Bypass -File scripts\foundation_task_install.ps1 [-Db data\foundation\pilot.db]
param([string]$Db = "data\foundation\pilot.db", [string]$TaskName = "VietEquity Foundation")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$dbPath = Join-Path $root $Db
if (-not (Test-Path $dbPath)) { throw "store $dbPath not found: create it first (foundation_update.py init + load-config)" }
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$python = Join-Path $root ".venv\Scripts\python.exe"
$xml = Join-Path $root "logs\foundation\task.xml"
New-Item -ItemType Directory -Force (Split-Path $xml) | Out-Null
& $python -B src\foundation_scheduler.py task-xml --db $dbPath --out $xml --user "$env:USERDOMAIN\$env:USERNAME" --python $pythonw
if ($LASTEXITCODE -ne 0) { throw "task-xml failed" }
schtasks /Create /TN $TaskName /XML $xml /F
if ($LASTEXITCODE -ne 0) { throw "schtasks /Create failed" }
schtasks /Query /TN $TaskName /V /FO LIST | Select-String "TaskName|Status|Next Run Time|Run As User|Logon Mode"
