#!/usr/bin/env bash
set -euo pipefail
if [[ "${GITHUB_REPOSITORY:-}" != "DobbyVPN/outline-server-dbby" ||
      "${GITHUB_REF:-}" != refs/heads/main ||
      ( "${GITHUB_EVENT_NAME:-}" != workflow_dispatch && "${GITHUB_EVENT_NAME:-}" != schedule ) ]]; then
  echo "Release operations require workflow_dispatch or schedule on canonical main." >&2
  exit 1
fi
echo 'Canonical server mainline update/publication verified.'
