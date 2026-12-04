#!/bin/bash
# Builds print/public/codec2.wasm, the voice decoder of the map's Comms page, from Codec 2's own C sources,
# and records its checksum. The servers never run this: the built file is in the repository (see
# print/codec2/README.md), so a server needs no compiler. Run it on a development machine with Docker,
# when the pinned Codec 2 release or the build changes.
#
#   scripts/build-codec2-wasm.sh            build, and write the file and its checksum
#   scripts/build-codec2-wasm.sh --check    build into a temporary folder and say whether the file in the
#                                           repository is byte for byte what this build makes
#
# CODEC2_ARCHIVE=<file>   Codec 2's source archive (checked against print/codec2/SOURCE; fetched from the
#                         address there when not given)
# BUILD_IMAGE=<image>     the Linux image the build runs in (default ubuntu:24.04, which installs its
#                         compiler packages when it has none: about 250 MB)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
. print/codec2/SOURCE
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
command -v docker >/dev/null || { echo "Error: Docker is needed for this build." >&2; exit 1; }

ARCHIVE="${CODEC2_ARCHIVE:-}"
if [ -z "$ARCHIVE" ]; then
    ARCHIVE="$TMP/codec2.tar.gz"
    curl -fsSL "$url" -o "$ARCHIVE"
fi
echo "$sha256  $ARCHIVE" | sha256sum -c - >/dev/null || { echo "Error: $ARCHIVE is not Codec 2 $version (SHA-256 $sha256)." >&2; exit 1; }

mkdir "$TMP/out"
docker run --rm --network=host \
    -v "$PWD/print/codec2:/in:ro" -v "$(readlink -f "$ARCHIVE"):/archive:ro" -v "$TMP/out:/out" \
    "${BUILD_IMAGE:-ubuntu:24.04}" bash /in/build.sh

NEW="$(sha256sum "$TMP/out/codec2.wasm" | cut -c1-64)"
if [ "${1:-}" = "--check" ]; then
    HAVE="$(sha256sum print/public/codec2.wasm | cut -c1-64)"
    if [ "$NEW" = "$HAVE" ]; then echo "Same: print/public/codec2.wasm is what this build makes."; exit 0; fi
    echo "Different: this build makes $NEW, the repository has $HAVE." >&2
    echo "(The compiler packages may be newer than the ones in print/codec2/TOOLCHAIN.)" >&2
    exit 1
fi
install -m 644 "$TMP/out/codec2.wasm" print/public/codec2.wasm
cp "$TMP/out/TOOLCHAIN" print/codec2/TOOLCHAIN
echo "$NEW  codec2.wasm" > print/codec2/codec2.wasm.sha256
echo "Wrote print/public/codec2.wasm and print/codec2/codec2.wasm.sha256. Commit both."
