#!/usr/bin/env bash
# Run from a reviewed source tree as the runner user, with a writable install directory.
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/.." && pwd)
dest=${1:-/opt/opengym}
mkdir -p "$dest"
if [[ -e "$dest/.git" || -e "$dest/runner.py" || -e "$dest/.env" || -e "$dest/data" ]]; then
  echo "Choose a fresh deployment directory. Existing installations require a reviewed update." >&2
  exit 1
fi
install -m 600 "$root"/docker-compose{,.mcp}.yml "$dest/"
install -m 700 "$root/deploy/runner.py" "$dest/"
install -m 600 "$root/.env.example" "$dest/.env"
echo "Set ORIGIN and check WEB_PORT in $dest/.env before the first deployment."
