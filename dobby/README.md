# Dobby Outline server

This repository combines Outline service/extension source, retained Dobby
packet/TLS and UDP lifecycle fixes, and the Caddy native/container release pipeline.
Caddy and stock Outline SDK code remain upstream dependencies. GOST/Dobby SDK
selection is outside this server stage.

## Updates

At 03:30 Europe/Berlin, GitHub Actions checks published stable Caddy releases
and the exact OutlineFoundation/tunnel-server master commit. A change to either
prepares one candidate, retaining Dobby code with Git three-way integration.
Conflicts, failed/missing tests, rewritten ancestry or main advancing stop it.
A passing exact candidate fast-forwards protected main without a PR, publishes
immutable native/container artifacts, then advances latest-dbby after verification.
The coordinator refreshes its schedule through GitHub's API on no-update runs.
There is no automatic production deployment.

## Artifacts and compatibility

Native: caddy_<version>_linux_amd64.tar.gz, containing root LICENSE and caddy,
plus checksums.txt and build-info.json. Container: ghcr.io/dobbyvpn/outline-server-dbby,
platforms linux/amd64, linux/arm64, linux/arm/v7 and linux/arm/v6.
Versions use v<Caddy>-r3-dbby.<revision>, so an Outline-only update also has a
new immutable identity. Container entrypoint caddy, default command
run --config /etc/caddy/config.json, /config and /data volumes remain compatible.
Legacy repositories/releases stay available. Native callers update the release
URL/version/checksum; existing configurations and service commands are preserved.

The single pin authority is caddy-dbby.lock.json in this directory. The source
commit and compiled-core commit are explicit immutable ancestors of the tested
recipe. The core is a versioned Go replacement from this same repository; SDK
modules remain stock, with no redirection to the separate Dobby SDK.

## Verification and release

Source verification runs on main/maintenance pushes and PRs. The update workflow
can be dispatched on main; it also runs on the Berlin schedule. Read-only
validation jobs run core lifecycle/network regressions through the extension's
dependency graph and isolated stock-client stream/packet/TLS interoperability.
Release jobs cross-compile all four image platforms, execute only native amd64
CLI/HTTPS smoke checks, inspect foreign ELF/Go metadata without emulation, and
verify native-image binary identity and archive/index/provenance checksums.
Publishing jobs alone receive registry/release write access. Published versions
are never overwritten. Upstream source updates exclude this directory and our
workflows, which have one owner.

Local helper tests: python3 -m unittest discover -s dobby/tests -v (from root).
The legacy source README and LICENSE retain their upstream content/history.
