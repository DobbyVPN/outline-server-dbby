# Dobby Outline server

This repository combines Outline service/extension source, retained Dobby
packet/TLS and UDP lifecycle fixes, and the Caddy native/container release pipeline.
Caddy remains an upstream dependency. The core Outline SDK selects published
Dobby SDK releases for GOST; SDK/x remains stock. The initial core-only adoption
retains SDK/x v0.2.2, QUIC v0.64.1 and qpack v0.6.0.

## Updates

At 03:30 Europe/Berlin, GitHub Actions checks published stable Caddy releases,
the exact OutlineFoundation/tunnel-server master commit, and published stable
Dobby core SDK releases (root v*-dbby.* tags; x releases are separate). A change to any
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
core resolves to an exact published outline-sdk-dbby release/commit. SDK/x,
QUIC and qpack have their own resolved stock pins. Artifact checks reject a
missing/wrong core replacement and unrecorded transport changes.

## Verification and release

Source verification runs on main/maintenance pushes and PRs. The update workflow
runs on main by dispatch or on the Berlin schedule. It dispatches test.yml on
the generated candidate branch (main for a release retry) so GitHub Actions
attaches the required `Core and extension verification` job to the tested SHA.
The dispatcher waits for that exact run and job. Missing or mismatched results
stop the update before the build. Because GitHub branch protection does not
evaluate `workflow_dispatch` check runs directly, `accept` verifies the passing
GitHub Actions check run on the candidate SHA after the build passes and records
a matching commit status before fast-forwarding `main`. The build must pass and
main must still match its original base before the fast-forward. Publication
requires a successful readback of the accepted SHA.

Read-only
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

## GOST qualification

The existing SS and WS handlers select the core SDK cipher factory. No new
transport handler or TLS cipher suite is added. Ordinary ChaCha20/AES and
Kuznyechik-MGM keys can coexist on the same listeners. Configuration enables
additional keys; publishing the capable artifact does not alter deployed keys
or DobbyVPN subscriptions.

The release gate uses independently built released, stock and GOST SDK clients.
It checks native SS TCP, WSS stream/packet over TLS 1.2/1.3, packet framing
boundaries and GOST HTTP/3 integrity, plus wrong-secret and unconfigured-cipher
rejection. The same account ID/secret is exercised with multiple methods.
Existing packet/TLS/core lifecycle tests remain required. Core SDK/x module
updates are independent; an x release alone does not select new QUIC here.
