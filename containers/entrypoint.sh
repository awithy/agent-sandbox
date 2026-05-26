#!/usr/bin/env bash
set -euo pipefail

SESSION="${AGENT_SANDBOX_TMUX_SESSION:-agent-sandbox}"

if [[ "$#" -gt 0 ]]; then
  exec "$@"
fi

mkdir -p "${PI_HOME:-$HOME/.pi}"
exec tmux new-session -A -s "$SESSION"
