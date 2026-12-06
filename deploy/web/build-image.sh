#!/usr/bin/env bash
# Reviewed replacement for the host-local, gitignored deploy script.
# Usage: REGISTRY=registry.example.test bash build-image.sh <dist.tar.gz> <image-tag>
set -euo pipefail

dist="${1:?dist archive is required}"
tag="${2:?image tag is required}"
: "${REGISTRY:?registry is required}"

if [[ ! "$tag" =~ ^[0-9]{8}-[0-9]{6}-[0-9a-f]{12}$ ]]; then
  echo "image tag must be a timestamp plus the candidate commit" >&2
  exit 1
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/site"
tar -xzf "$dist" -C "$work/site"
test -f "$work/site/index.html"
test -f "$work/site/build.json"

cat > "$work/Dockerfile" <<'DOCKERFILE'
FROM nginx:1.27-alpine
COPY site/ /usr/share/nginx/html/
DOCKERFILE

image="${REGISTRY}/kuaiji-web:${tag}"
docker build --pull -t "$image" "$work"
docker push "$image"
echo "pushed $image"
