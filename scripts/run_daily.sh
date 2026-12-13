#!/usr/bin/env sh
# Daily jobpilot run for cron (Linux/macOS). Example crontab line (08:00 every day):
#   0 8 * * * /path/to/Job-Sends/scripts/run_daily.sh
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
echo "===== $(date -Iseconds) run-all =====" >> logs/scheduled.log
.venv/bin/python -m jobpilot run-all --send >> logs/scheduled.log 2>&1
