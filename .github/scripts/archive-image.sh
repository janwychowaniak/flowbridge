#!/usr/bin/env bash
# Saves an image as the archive that a release carries, and proves that the archive loads as the
# same image into a store that no longer has it.
#
#   archive-image.sh REPOSITORY VERSION CONFIGURATION
#
# The image has to be there as REPOSITORY:VERSION, and it is saved by that name, because an
# archive saved by Id loads without one. For the repository ghcr.io/a/flowbridge the archive is
# flowbridge-VERSION.tar.gz in the current folder, with its .sha256 beside it. CONFIGURATION is
# the configuration digest that the registry has, or - when there is none, as in CI.
#
# The image is removed by its Id, which takes every name of that image along, and only
# REPOSITORY:VERSION comes back. So run it where the image has no other name.
set -euo pipefail

repository=$1
version=$2
expected=$3
image="$repository:$version"
archive="${repository##*/}-$version.tar.gz"

fail() {
    echo "::error::$1"
    exit 1
}

before=$(docker image inspect --format '{{.Id}}' "$image")
docker save "$image" | gzip -n > "$archive"
sha256sum "$archive" > "$archive.sha256"

# What a host shows as the Id after docker load: the digest of the configuration on the overlay2
# store, and that of the archive's own manifest on the containerd store.
name=$(tar -xzOf "$archive" manifest.json | grep -o '"Config":"[^"]*"' | cut -d'"' -f4) || true
[ -n "$name" ] || fail "$archive names no configuration"
configuration="sha256:$(tar -xzOf "$archive" "$name" | sha256sum | cut -d' ' -f1)"
manifest=$(tar -xzOf "$archive" index.json | grep -o '"digest":"[^"]*"' | head -n 1 | cut -d'"' -f4) || true
[ -n "$manifest" ] || fail "$archive names no manifest"
[ "$expected" = - ] || [ "$configuration" = "$expected" ] ||
    fail "$archive has the configuration $configuration, and the registry has $expected"

# A load over an image that is still there changes nothing and looks like success.
docker rmi --force "$before" > /dev/null
! docker image inspect "$before" > /dev/null 2>&1 ||
    fail "$image could not be removed, so loading it would prove nothing"
docker load --quiet --input "$archive"
after=$(docker image inspect --format '{{.Id}}' "$image")
[ "$after" = "$before" ] || fail "$archive loads as $after, not as $before"
sha256sum --check "$archive.sha256"

echo "- configuration digest: \`$configuration\`"
echo "- manifest digest of the archive: \`$manifest\`"
