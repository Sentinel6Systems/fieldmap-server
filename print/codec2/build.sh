#!/bin/bash
# Builds codec2.wasm from Codec 2's own C sources. Runs inside the container that
# scripts/build-codec2-wasm.sh starts (Ubuntu 24.04); not meant to be run on its own.
#
#   /in        this folder (read-only)
#   /archive   Codec 2's source archive (read-only), checked against SOURCE
#   /out       where codec2.wasm and TOOLCHAIN go
set -euo pipefail
export LC_ALL=C SOURCE_DATE_EPOCH=0 DEBIAN_FRONTEND=noninteractive

if ! command -v clang-18 >/dev/null || [ ! -e /usr/lib/wasm32-wasi/libc.a ]; then
    apt-get update -qq
    apt-get install -y --no-install-recommends clang-18 lld-18 wasi-libc libclang-rt-18-dev-wasm32 ca-certificates >/dev/null
fi

. /in/SOURCE
echo "$sha256  /archive" | sha256sum -c - >/dev/null || { echo "The Codec 2 archive is not the pinned one ($sha256)." >&2; exit 1; }

rm -rf /build && mkdir /build && cd /build
tar xzf /archive --strip-components=1
S=/build/src

# Codec 2's tables, made from its codebook files with its own generator (as its CMakeLists.txt does).
mkdir gen
clang-18 -O1 -o generate_codebook "$S/generate_codebook.c" -lm
C=$S/codebook
book() { local out=$1 name=$2; shift 2; ./generate_codebook "$name" "$@" > "gen/$out"; }
book codebook.c lsp_cb $(for i in 1 2 3 4 5 6 7 8 9 10; do echo $C/lsp$i.txt; done)
book codebookd.c lsp_cbd $(for i in 1 2 3 4 5 6 7 8 9 10; do echo $C/dlsp$i.txt; done)
book codebookjmv.c lsp_cbjmv $C/lspjmv1.txt $C/lspjmv2.txt $C/lspjmv3.txt
book codebookge.c ge_cb $C/gecb.txt
book codebooknewamp1.c newamp1vq_cb $C/train_120_1.txt $C/train_120_2.txt
book codebooknewamp1_energy.c newamp1_energy_cb $C/newamp1_energy_q.txt
book codebooknewamp2.c newamp2vq_cb $C/codes_450.txt
book codebooknewamp2_energy.c newamp2_energy_cb $C/newamp2_energy_q.txt
# codec2.h includes <codec2/version.h>, which Codec 2's own build makes.
mkdir gen/codec2
IFS=. read -r major minor patch <<< "$version"
printf '#ifndef CODEC2_HAVE_VERSION\n#define CODEC2_HAVE_VERSION\n#define CODEC2_VERSION_MAJOR %s\n#define CODEC2_VERSION_MINOR %s\n#define CODEC2_VERSION_PATCH %s\n#define CODEC2_VERSION "%s"\n#endif\n' "$major" "$minor" "$patch" "$version" > gen/codec2/version.h

# The speech codec only (no FreeDV, no modems): the files the Android app builds, at -O2 as it does.
SRC="codec2.c lpc.c nlp.c postfilter.c sine.c codec2_fft.c kiss_fft.c kiss_fftr.c interp.c lsp.c mbest.c newamp1.c phase.c quantise.c pack.c dump.c"
EXPORTS="codec2_create codec2_destroy codec2_samples_per_frame codec2_bits_per_frame codec2_bytes_per_frame codec2_decode codec2_encode malloc free"
LINK=()
for e in $EXPORTS _initialize; do LINK+=("-Wl,--export=$e"); done
clang-18 --target=wasm32-wasi -mexec-model=reactor -O2 -g0 -fno-ident \
    -ffile-prefix-map=/build=. -Wno-unused-parameter -Wno-unused-variable -Wno-unused-but-set-variable -w \
    -I"$S" -I/build/gen \
    $(for f in $SRC; do echo "$S/$f"; done) gen/*.c \
    -lm --ld-path=/usr/bin/wasm-ld-18 -Wl,--strip-all -Wl,--gc-sections -Wl,--no-entry \
    -Wl,-z,stack-size=262144 -Wl,--initial-memory=2097152 "${LINK[@]}" \
    -o /out/codec2.wasm

{
    echo "# What /out/codec2.wasm was built with (Ubuntu 24.04 packages):"
    dpkg-query -W -f='${Package} ${Version}\n' clang-18 lld-18 wasi-libc libclang-rt-18-dev-wasm32
} > /out/TOOLCHAIN
echo "built codec2.wasm: $(wc -c < /out/codec2.wasm) bytes, sha256 $(sha256sum /out/codec2.wasm | cut -c1-64)"
