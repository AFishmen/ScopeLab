#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -x .venv/bin/python ]]; then
    printf '%s\n' '请先执行 bash install_linux.sh' >&2
    exit 1
fi
exec .venv/bin/python main.py "$@"
