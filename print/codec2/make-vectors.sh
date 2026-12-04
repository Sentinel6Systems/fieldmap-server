#!/bin/bash
# Makes the test vectors in print/test/vectors: made-up sound (synth.mjs), packed by Codec 2 into one .c2 file
# for each of the three modes the server takes, and what Codec 2 itself, built for this computer (gcc), makes
# of each file. The decoder test (print/test/codec2.test.mjs) holds codec2.wasm to these. The files are in the
# repository: this is for making them again. Needs gcc and node.
#
#   print/codec2/make-vectors.sh [codec2-archive.tar.gz]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/SOURCE"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ARCHIVE="${1:-$TMP/codec2.tar.gz}"
[ -f "$ARCHIVE" ] || curl -fsSL "$url" -o "$ARCHIVE"
echo "$sha256  $ARCHIVE" | sha256sum -c - >/dev/null || { echo "Error: not Codec 2 $version." >&2; exit 1; }
export LC_ALL=C
cd "$TMP" && mkdir src && tar xzf "$ARCHIVE" -C src --strip-components=1
S=$TMP/src/src; C=$S/codebook; mkdir -p gen/codec2
gcc -O2 -o generate_codebook "$S/generate_codebook.c" -lm
book() { local out=$1 name=$2; shift 2; ./generate_codebook "$name" "$@" > "gen/$out"; }
book codebook.c lsp_cb $(for i in 1 2 3 4 5 6 7 8 9 10; do echo $C/lsp$i.txt; done)
book codebookd.c lsp_cbd $(for i in 1 2 3 4 5 6 7 8 9 10; do echo $C/dlsp$i.txt; done)
book codebookjmv.c lsp_cbjmv $C/lspjmv1.txt $C/lspjmv2.txt $C/lspjmv3.txt
book codebookge.c ge_cb $C/gecb.txt
book codebooknewamp1.c newamp1vq_cb $C/train_120_1.txt $C/train_120_2.txt
book codebooknewamp1_energy.c newamp1_energy_cb $C/newamp1_energy_q.txt
book codebooknewamp2.c newamp2vq_cb $C/codes_450.txt
book codebooknewamp2_energy.c newamp2_energy_cb $C/newamp2_energy_q.txt
printf '#define CODEC2_VERSION_MAJOR 1\n#define CODEC2_VERSION_MINOR 2\n#define CODEC2_VERSION_PATCH 0\n#define CODEC2_VERSION "%s"\n' "$version" > gen/codec2/version.h
gcc -O2 -w -I"$S" -Igen -o ref "$HERE/ref.c" \
    $(for f in codec2 lpc nlp postfilter sine codec2_fft kiss_fft kiss_fftr interp lsp mbest newamp1 phase quantise pack dump; do echo "$S/$f.c"; done) \
    gen/*.c -lm
node "$HERE/synth.mjs" in.raw
OUT="$HERE/../test/vectors"; mkdir -p "$OUT"
for pair in 3200:0 1600:2 700c:8; do
    name=${pair%%:*}; mode=${pair##*:}
    ./ref enc "$mode" in.raw "$OUT/$name.c2"
    ./ref dec "$OUT/$name.c2" "$OUT/$name.s16"
done
echo "Wrote $OUT: $(ls "$OUT" | tr '\n' ' ')"
