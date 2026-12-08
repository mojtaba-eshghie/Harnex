#!/usr/bin/env bash
# Reproduce the offline results of the paper (Linux, macOS, Git Bash).
#   ./reproduce.sh              quick: tests, the worked release example, RQ1 on 20 pairs      (~50 s)
#   ./reproduce.sh --smoke      tests and the worked release example only                     (~40 s)
#   ./reproduce.sh --full       tests, example, all offline experiments RQ1-RQ4, comparison   (~46 min)
#   ./reproduce.sh --timed      the timed experiments                                         (~96 min)
#   ./reproduce.sh --no-install ...   skip the pip install step (dependencies already installed)
# Needs Python 3.11 or newer (set PYTHON to choose the interpreter). Live case study: experiments/live/README.md.
set -euo pipefail
cd "$(dirname "$0")"

INSTALL=1
MODE=quick
for a in "$@"; do
  case "$a" in
    --no-install) INSTALL=0 ;;
    --smoke|--quick|--full|--timed) MODE="${a#--}" ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "ERROR: unknown option '$a' (see ./reproduce.sh --help)" >&2; exit 2 ;;
  esac
done

ok311() { "$@" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)' >/dev/null 2>&1; }
PY=()
if [ -n "${PYTHON:-}" ]; then
  if ! ok311 "$PYTHON"; then
    echo "ERROR: PYTHON=$PYTHON is not a Python 3.11 or newer interpreter." >&2
    exit 1
  fi
  PY=("$PYTHON")
else
  for c in python3.11 python3.12 python3.13 python3 python; do
    if command -v "$c" >/dev/null 2>&1 && ok311 "$c"; then PY=("$c"); break; fi
  done
  if [ ${#PY[@]} -eq 0 ] && command -v py >/dev/null 2>&1 && ok311 py -3.11; then PY=(py -3.11); fi  # Git Bash on Windows
fi
if [ ${#PY[@]} -eq 0 ]; then
  echo "ERROR: no Python 3.11 or newer found (tried python3.11, python3.12, python3.13, python3, python, py -3.11)." >&2
  echo "       Install Python 3.11 or set PYTHON=/path/to/python3.11 and run again." >&2
  exit 1
fi

echo "reproduce.sh: mode=$MODE, python=${PY[*]} ($("${PY[@]}" -c 'import platform; print(platform.python_version())'))"
if [ "$INSTALL" = 1 ]; then
  echo "installing the package and its test/experiment dependencies: ${PY[*]} -m pip install -e \".[test,experiments]\""
  if ! "${PY[@]}" -m pip install -q -e ".[test,experiments]"; then
    echo "ERROR: pip install failed. Use a virtual environment (python3.11 -m venv .venv && . .venv/bin/activate)" >&2
    echo "       or install the dependencies yourself and re-run with --no-install." >&2
    exit 1
  fi
fi
exec "${PY[@]}" run_all.py "$MODE"
