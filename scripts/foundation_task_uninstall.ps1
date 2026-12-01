# Removes the Viet Equity data-foundation task. Data, logs and the store are not touched.
#   powershell -ExecutionPolicy Bypass -File scripts\foundation_task_uninstall.ps1
param([string]$TaskName = "VietEquity Foundation")
schtasks /Query /TN $TaskName 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { "task '$TaskName' is not installed"; exit 0 }
schtasks /Delete /TN $TaskName /F
