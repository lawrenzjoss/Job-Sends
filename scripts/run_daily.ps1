# Daily jobpilot run for Windows Task Scheduler.
# Processes your Telegram taps, emails jobs you already approved (unless DRY_RUN=true),
# then fetches, scores, tailors and sends new approval requests.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
New-Item -ItemType Directory -Force (Join-Path $root "logs") | Out-Null
$log = Join-Path $root "logs\scheduled.log"
"===== $(Get-Date -Format s) run-all =====" | Out-File -Append -Encoding utf8 $log
& $python -m jobpilot run-all --send *>> $log
exit $LASTEXITCODE
