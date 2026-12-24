#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ -x ".venv/bin/python" ]; then
  exec .venv/bin/python pr_worker.py "$@"
fi
exec python3 pr_worker.py "$@"
