#!/usr/bin/env bash
# Run on your computer: copies the code to the server and installs or updates Hugo there.
#   make deploy HOST=ubuntu@1.2.3.4 [KEY=~/Downloads/server.key]
# Files git ignores (.env, data, workspace) are never copied.
set -euo pipefail
cd "$(dirname "$0")/../.."
host="${1:?usage: push.sh user@server [ssh-key]}"
ssh_opts=()
if [ -n "${2:-}" ]; then ssh_opts=(-i "$2"); fi

echo "Copying the code to $host ..."
git ls-files -co --exclude-standard -z \
  | while IFS= read -r -d '' f; do if [ -f "$f" ]; then printf '%s\0' "$f"; fi; done \
  | COPYFILE_DISABLE=1 tar --null -T - -czf - \
  | ssh ${ssh_opts[@]+"${ssh_opts[@]}"} "$host" \
      'set -e; mkdir -p ~/hugo; cd ~/hugo; rm -rf backend frontend mcp_servers config infra; tar -xzf -'
ssh -t ${ssh_opts[@]+"${ssh_opts[@]}"} "$host" 'sudo bash ~/hugo/infra/deploy/install.sh'
