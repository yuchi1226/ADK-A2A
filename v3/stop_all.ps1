# Stop uvicorn processes started from this project's .venv
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
Get-CimInstance Win32_Process |
  Where-Object { $_.ExecutablePath -eq $py -and $_.CommandLine -match "uvicorn" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "stopped $($_.ProcessId)" }
