#!/usr/bin/env bash
set -euo pipefail

if (($# < 2 || $# > 3)); then
  echo "Usage: verify-caddy-dbby-binary.sh BINARY VERSION [UPSTREAM_VERSION]" >&2
  exit 2
fi

binary="$1"
expected_version="$2"
expected_upstream_version="${3:-${CADDY_VERSION:?must come from the release lock}}"
expected_server_module="${OUTLINE_SERVER_MODULE:?must come from the release lock}"
expected_server_version="${OUTLINE_SERVER_VERSION:?must come from the release lock}"
expected_replacement_module="${OUTLINE_SERVER_REPLACEMENT_MODULE:?must come from the release lock}"
expected_replacement_version="${OUTLINE_SERVER_REPLACEMENT_VERSION:-}"
if [[ -z "$expected_replacement_version" ]]; then
  echo "OUTLINE_SERVER_REPLACEMENT_VERSION is required to verify the binary replacement" >&2
  exit 1
fi
test -x "$binary"

actual_version="$("$binary" version)"
read -r version_token upstream_token checksum_token extra_token <<<"$actual_version"
if [[ "$version_token" != "$expected_version" || "$upstream_token" != "$expected_upstream_version" || ( -n "$checksum_token" && "$checksum_token" != h1:* ) || -n "$extra_token" ]]; then
  echo "binary reports $actual_version; expected tokens $expected_version $expected_upstream_version and optional h1 checksum" >&2
  exit 1
fi

if readelf -l "$binary" | grep -q 'INTERP'; then
  echo "Caddy binary has a dynamic ELF interpreter; expected a static binary" >&2
  exit 1
fi

modules="$("$binary" list-modules)"
for module in outline caddy.listeners.outline_packet_tls http.handlers.websocket2layer4; do
  if ! grep -Fxq "$module" <<<"$modules"; then
    echo "Caddy binary does not contain module $module" >&2
    exit 1
  fi
done

go_info="$(go version -m "$binary")"
grep -Eq "^[[:space:]]*dep[[:space:]]+github\\.com/caddyserver/caddy/v2[[:space:]]+$expected_upstream_version([[:space:]]|$)" <<<"$go_info"
printf '%s\n' "$go_info" | python3 "$(dirname "$0")/caddy_dbby_module_info.py" \
  --format build-info \
  --module "$expected_server_module" \
  --version "$expected_server_version" \
  --replacement-module "$expected_replacement_module" \
  --replacement-version "$expected_replacement_version"
MODULE_INFO_DIRECTORY="$(dirname "$0")" GO_BUILD_INFO="$go_info" python3 - <<'PYCODE'
import os,sys
sys.path.insert(0, os.environ['MODULE_INFO_DIRECTORY'])
from caddy_dbby_module_info import parse_go_version_m
versions={item['path']:item['version'] for item in parse_go_version_m(os.environ['GO_BUILD_INFO'])}
for module,expected in [('golang.getoutline.org/sdk',os.environ['OUTLINE_SDK_VERSION']),('golang.getoutline.org/sdk/x',os.environ['OUTLINE_SDK_X_VERSION'])]:
    if versions.get(module)!=expected:raise SystemExit('SDK binary pin differs: '+module)
PYCODE

echo "static binary version, Caddy module, original Outline requirement, effective fork replacement, and plugin registrations verified"
