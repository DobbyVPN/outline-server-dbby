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
printf '%s\n' "$go_info" | python3 "$(dirname "$0")/caddy_dbby_sdk.py" --lockfile "$LOCKFILE_PATH"

# Exercise cipher provisioning in the actual release executable as well as
# the integration-test build. Validation provisions keys without listeners.
capability_dir="$(mktemp -d)"
trap 'rm -rf "$capability_dir"' EXIT
cat > "$capability_dir/ciphers.json" <<'JSON'
{"admin":{"disabled":true},"apps":{"outline":{"connection_handlers":[{"name":"cipher-capability","handle":{"handler":"shadowsocks","keys":[{"id":"same-account","cipher":"chacha20-ietf-poly1305","secret":"public-capability-fixture"},{"id":"same-account","cipher":"aes-128-gcm","secret":"public-capability-fixture"},{"id":"same-account","cipher":"kuznyechik-mgm","secret":"public-capability-fixture"}]}}]}}}
JSON
"$binary" validate --config "$capability_dir/ciphers.json"
sed 's/kuznyechik-mgm/unsupported-capability-fixture/' "$capability_dir/ciphers.json" > "$capability_dir/invalid.json"
if "$binary" validate --config "$capability_dir/invalid.json" > "$capability_dir/rejection.log" 2>&1; then
  echo 'Release executable accepted an unsupported cipher' >&2
  exit 1
fi
rm -rf "$capability_dir"
trap - EXIT

echo "static binary version, Caddy module, original Outline requirement, effective fork replacement, and plugin registrations verified"
