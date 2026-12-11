#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
scope_python="${PYTHON312:-python3.12}"
"$scope_python" -c 'import sys; assert sys.version_info[:2] == (3, 12), "Python 3.12 required"'
"$scope_python" -m venv .venv
requirements=requirements.txt
if [[ "${1:-}" == "--dev" ]]; then
    requirements=requirements-dev.txt
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r "$requirements"
.venv/bin/python -m pip check
printf '%s\n' '启动方式  bash start_linux.sh'
