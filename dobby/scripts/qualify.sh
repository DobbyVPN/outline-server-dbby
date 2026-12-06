#!/usr/bin/env bash
set -euo pipefail
mkdir -p out/logs out/docker-binary-amd64
scripts/build-caddy-dbby-image.sh --platforms linux/amd64 --target caddy-binary \
  --output "type=local,dest=$PWD/out/docker-binary-amd64" 2>&1 | tee out/logs/build-binary.log
install -m 0755 out/docker-binary-amd64/caddy out/caddy
scripts/verify-caddy-dbby-binary.sh out/caddy "$BINARY_VERSION" "$CADDY_VERSION"
scripts/package-caddy-dbby.sh source out/caddy out "$SOURCE_DATE_EPOCH"
for spec in 'amd64 linux/amd64' 'arm64 linux/arm64' 'armv7 linux/arm/v7' 'armv6 linux/arm/v6'; do
  read -r arch platform <<<"$spec"
  image="local/outline-caddy:$arch"
  scripts/build-caddy-dbby-image.sh --platforms "$platform" --tag "$image" --load \
    2>&1 | tee "out/logs/build-image-$arch.log"
  CADDY_UPSTREAM_VERSION="$CADDY_VERSION" scripts/verify-caddy-dbby-image.sh "$image" "$platform" "$BINARY_VERSION" \
    2>&1 | tee "out/logs/verify-image-$arch.log"
done
container="$(docker create --platform linux/amd64 local/outline-caddy:amd64)"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT
docker cp "$container:/usr/bin/caddy" out/caddy-from-image
docker rm "$container" >/dev/null
trap - EXIT
cmp out/caddy out/caddy-from-image
scripts/build-caddy-dbby-image.sh --platforms linux/amd64,linux/arm64,linux/arm/v7,linux/arm/v6 \
  --tag "$IMAGE_REPOSITORY:$IMAGE_TAG" \
  --output "type=oci,name=$IMAGE_REPOSITORY:$IMAGE_TAG,dest=$PWD/out/outline-caddy.oci.tar,rewrite-timestamp=true" \
  2>&1 | tee out/logs/build-oci.log
preview_digest="$(python3 release.py oci-index)"
python3 scripts/verify-caddy-dbby-image-index.py --index out/preview-image-index.json \
  --expected-index-digest "$preview_digest" --output out/logs/platform-manifests.tsv
python3 scripts/write-caddy-dbby-build-info.py --binary out/caddy --archive "out/$ARCHIVE" \
  --preview-oci-archive out/outline-caddy.oci.tar --preview-image-digest "$preview_digest" --output out/build-info.json
(cd out && sha256sum "$ARCHIVE" build-info.json > checksums.txt)
python3 release.py verify-review
