#!/usr/bin/env bash
set -euo pipefail
scripts/verify-caddy-dbby-mainline.sh
main_sha="$(gh api "/repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)"
test "$main_sha" = "$WRAPPER_SHA"
python3 release.py verify-review
(cd out && sha256sum -c checksums.txt)
chmod 0755 out/caddy
scripts/verify-caddy-dbby-binary.sh out/caddy "$BINARY_VERSION" "$CADDY_VERSION"
image="$IMAGE_REPOSITORY:$IMAGE_TAG"
preview_digest="$(python3 release.py oci-index)"
if existing="$(skopeo inspect --authfile "$REGISTRY_AUTH_FILE" --raw "docker://$image" 2>out/logs/registry-inspect.err)"; then
  skopeo inspect --authfile "$REGISTRY_AUTH_FILE" --raw "docker://$image" >out/logs/remote-index.json
  actual="sha256:$(sha256sum out/logs/remote-index.json | awk '{print $1}')"
  test "$actual" = "$preview_digest"
else
  if ! grep -Eiq 'manifest unknown|name unknown|not found' out/logs/registry-inspect.err; then
    cat out/logs/registry-inspect.err >&2
    exit 1
  fi
  skopeo copy --all --preserve-digests --dest-authfile "$REGISTRY_AUTH_FILE" \
    "oci-archive:$PWD/out/outline-caddy.oci.tar" "docker://$image"
fi
skopeo inspect --authfile "$REGISTRY_AUTH_FILE" --raw "docker://$image" >out/logs/remote-index.json
published_digest="sha256:$(sha256sum out/logs/remote-index.json | awk '{print $1}')"
python3 release.py verify-public "$published_digest"
test "$published_digest" = "$preview_digest"
python3 scripts/verify-caddy-dbby-image-index.py --index out/logs/remote-index.json \
  --expected-index-digest "$published_digest" --output out/logs/published-platforms.tsv
python3 scripts/write-caddy-dbby-build-info.py --binary out/caddy --archive "out/$ARCHIVE" \
  --preview-oci-archive out/outline-caddy.oci.tar --preview-image-digest "$preview_digest" \
  --published-image-digest "$published_digest" --output out/build-info.json
(cd out && sha256sum "$ARCHIVE" build-info.json > checksums.txt)
export PUBLISHED_IMAGE_DIGEST="$published_digest"
GITHUB_SHA="$WRAPPER_SHA" scripts/publish-caddy-dbby-release.sh
GITHUB_SHA="$WRAPPER_SHA" scripts/publish-caddy-dbby-release.sh --verify-only
# Move the alias only after the immutable native assets and complete image verify.
skopeo copy --all --preserve-digests --dest-authfile "$REGISTRY_AUTH_FILE" \
  "docker://$IMAGE_REPOSITORY@$published_digest" "docker://$IMAGE_REPOSITORY:$MOVING_IMAGE_TAG"
skopeo inspect --authfile "$REGISTRY_AUTH_FILE" --raw "docker://$IMAGE_REPOSITORY:$MOVING_IMAGE_TAG" >out/logs/alias-index.json
test "sha256:$(sha256sum out/logs/alias-index.json | awk '{print $1}')" = "$published_digest"
echo "Published $RELEASE_TAG and $IMAGE_REPOSITORY@$published_digest"
