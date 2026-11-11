#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$script_dir"

if [[ -x "$script_dir/.venv/Scripts/python.exe" ]]; then
  python_cmd="$script_dir/.venv/Scripts/python.exe"
elif [[ -x "$script_dir/.venv/bin/python" ]]; then
  python_cmd="$script_dir/.venv/bin/python"
elif [[ -x "$script_dir/venv/Scripts/python.exe" ]]; then
  python_cmd="$script_dir/venv/Scripts/python.exe"
elif [[ -x "$script_dir/venv/bin/python" ]]; then
  python_cmd="$script_dir/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  python_cmd="$(command -v python3)"
else
  echo "Could not find a Python interpreter." >&2
  exit 1
fi

# Package launchers share this interpreter selection and forward their original arguments.
workflow="full"
case "${1:-}" in
  --legacy-video) workflow="video"; shift ;;
  --legacy-annotations) workflow="annotations"; shift ;;
esac
exec "$python_cmd" "$script_dir/main.py" "$workflow" "$@"
