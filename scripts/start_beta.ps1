# Closed beta: read-only API + built frontend on port 5173, behind the sign-in gateway on port 5174.
# AI drafts come from draft_v10 (the project default ANALYSIS_DIR is NOT changed).
# Usage (repo root):  powershell -ExecutionPolicy Bypass -File scripts\start_beta.ps1
# Point the tunnel at http://127.0.0.1:5174 (the sign-in gateway), NEVER at 5173:
#     a NAMED tunnel with Cloudflare Access, see docs/archive/beta_tunnel_guide_20261126.md (no quick tunnel)
# Each tester signs in on the welcome page with an own account:  .venv\Scripts\python.exe scripts\beta_gateway.py add-user <name>
# Stop: powershell -ExecutionPolicy Bypass -File scripts\start_beta.ps1 -Stop
param([switch]$Stop, [switch]$NoBuild)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$usersFile = Join-Path $root "logs\beta_users.json"   # testers (scrypt hashes); passwords in logs\beta_password_<name>.txt

if ($Stop) {
    # Stopped by PORT, not by a saved process id: an id kept from an earlier run can belong to an unrelated program by now.
    # `npm run preview` also leaves a node child behind. Whatever listens on these three ports is stopped.
    Get-NetTCPConnection -State Listen -LocalPort 5173, 5174, 8000 -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    "stopped"
    return
}

$busy = Get-NetTCPConnection -State Listen -LocalPort 5173, 5174, 8000 -ErrorAction SilentlyContinue
if ($busy) { throw "Port(s) $((($busy | Select-Object -ExpandProperty LocalPort -Unique) -join ', ')) already in use: run with -Stop first." }

if (-not $NoBuild) {
    Push-Location frontend
    npm run build
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "frontend build failed" }
    Pop-Location
}

if (-not (Test-Path $usersFile)) {
    throw "No testers yet: run  .venv\Scripts\python.exe scriptseta_gateway.py add-user <name>  for each tester first."
}

$env:VIET_ANALYSIS_DIR = "reports/analysis/draft_v10_20261125"
$env:PYTHONIOENCODING = "utf-8"
$env:VIET_WARM_CACHE = "1"
$api = Start-Process -PassThru -WindowStyle Hidden -FilePath ".venv\Scripts\python.exe" `
    -ArgumentList "-m", "uvicorn", "--app-dir", "src", "viet_api:app", "--host", "127.0.0.1", "--port", "8000" `
    -RedirectStandardOutput "scratch_work\beta_api.log" -RedirectStandardError "scratch_work\beta_api.err"
$web = Start-Process -PassThru -WindowStyle Hidden -FilePath "cmd.exe" `
    -ArgumentList "/c", "cd frontend && npm run preview" `
    -RedirectStandardOutput "scratch_work\beta_web.log" -RedirectStandardError "scratch_work\beta_web.err"
$gate = Start-Process -PassThru -WindowStyle Hidden -FilePath ".venv\Scripts\python.exe" `
    -ArgumentList "scripts\beta_gateway.py" `
    -RedirectStandardOutput "scratch_work\beta_gate.log" -RedirectStandardError "scratch_work\beta_gate.err"
Start-Sleep -Seconds 8
try {
    $h = Invoke-RestMethod "http://127.0.0.1:5173/api/v1/health"
    "OK: app http://127.0.0.1:5173 (api health: $($h.status), companies: $($h.universe)); gateway http://127.0.0.1:5174 (sign in on /welcome)"
} catch { "NOT READY: see scratch_work\beta_api.err / beta_web.err / beta_gate.err" }
