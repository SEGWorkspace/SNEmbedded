#!/usr/bin/env bash
# ProAnaly launcher (Linux / macOS). No arguments starts the desktop app; arguments go to the CLI,
# e.g. ./run.sh analyze path/to/project -o reports
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv && . .venv/bin/activate && pip install --upgrade pip && pip install -r requirements.txt
else
  . .venv/bin/activate
fi
exec python -m proanaly "$@"
