# Start 4 uvicorn services with the project .venv. Usage: .\run_all.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw ".venv not found. Create it first (see README)." }

# Load .env
if (Test-Path ".env") {
  foreach ($line in Get-Content ".env") {
    if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
    $parts = $line -split '=', 2
    [Environment]::SetEnvironmentVariable($parts[0].Trim(), $parts[1].Trim(), 'Process')
  }
}
$env:PYTHONPATH = $PSScriptRoot
$env:PYTHONUTF8 = "1"
New-Item -ItemType Directory -Force -Path "logs" | Out-Null

function Start-Svc($module, $port) {
  Start-Process -FilePath $py -WindowStyle Minimized `
    -ArgumentList "-m", "uvicorn", "$($module):a2a_app", "--host", "0.0.0.0", "--port", "$port" `
    -RedirectStandardError "logs\$port.log" -RedirectStandardOutput "logs\$port.out.log"
  Write-Host "started $module on port $port"
}

Start-Svc "billing_agent.agent" 8001
Start-Svc "appointment_agent.agent" 8002
Start-Svc "tech_support_agent.agent" 8003
Start-Sleep -Seconds 3
Start-Svc "coordinator_agent.agent" 8000
Write-Host "Ready: http://localhost:8000/.well-known/agent-card.json"
