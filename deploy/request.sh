#!/usr/bin/env bash
# Dispatch from the developer machine. Only the private controller owns a runner.
set -euo pipefail
repo=${OPENGYM_DEPLOY_REPO:-oransim/opengym-deploy}
release=${1:-$(git rev-parse HEAD)}
if [[ $release != rollback && ! $release =~ ^[a-f0-9]{40}$ ]]; then
  echo 'Usage: deploy/request.sh [full-main-sha|rollback]' >&2
  exit 2
fi
if [[ $(gh repo view "$repo" --json visibility --jq .visibility) != PRIVATE ]]; then
  echo 'Deployment requires a private controller repository.' >&2
  exit 1
fi
gh workflow run production.yml --repo "$repo" --ref main -f "release=$release"
echo "Requested $release. Follow https://github.com/$repo/actions/workflows/production.yml"
