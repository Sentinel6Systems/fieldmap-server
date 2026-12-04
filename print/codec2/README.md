# The voice decoder of the map (Codec 2 as WebAssembly)

Comms > Push-to-Talk plays voices in the browser. The voices are Codec 2 (`codec2-3200`, `codec2-1600`,
`codec2-700c`: docs/push-to-talk.md), and a browser has no decoder for it, so the map carries one:
`print/public/codec2.wasm`, built from the C sources of Codec 2 itself.

- **Codec 2** 1.2.0, by David Rowe and others, [codec2.org](https://www.rowetel.com/?page_id=452), source at
  [github.com/drowe67/codec2](https://github.com/drowe67/codec2), under the **GNU Lesser General Public License,
  version 2.1** (`COPYING` here; the map serves it as `/map/codec2-COPYING.txt` beside the file). The Android app
  builds the same release, pinned by the same SHA-256 (`SOURCE`).
- Nothing of Codec 2 is changed. The module is Codec 2's own `codec2.c` and the files it needs (the speech codec only, no
  FreeDV, no modems: the same list as the app's), compiled to WebAssembly. Its tables are made from Codec 2's codebook
  files by Codec 2's own `generate_codebook`. `build.sh` is all of it. Anybody can build the file again from the source
  and get the same bytes (see below), and so check that the file is Codec 2 and nothing else.
- The decoder, `src/codec2.js`, loads it. The module also holds the encoder (`codec2_encode`): it is there for a later
  microphone; nothing uses it now.

## Why the built file is in the repository

A server does not build it: the installers (`install.sh` with Docker, `install-nginx.sh` with node) only bundle the page's
JavaScript. A compiler on every server would be a lot to install for a file that changes once in a long while. The
file is committed together with its checksum (`codec2.wasm.sha256`), and a test (`print/test/codec2.test.mjs`)
fails when the two differ. The other tests decode made-up sound with it and hold the result to what Codec 2 itself, built
natively, makes of the same files (`print/test/vectors`, made again by `make-vectors.sh`).

## Building it again

On a computer with Docker (it downloads about 250 MB of compiler packages into a throwaway container):

```bash
scripts/build-codec2-wasm.sh            # builds, writes print/public/codec2.wasm and codec2.wasm.sha256
scripts/build-codec2-wasm.sh --check    # builds in a temporary folder, says whether the committed file is byte for byte the same
```

The build runs in Ubuntu 24.04 with `clang-18`, `lld-18`, `wasi-libc` and `libclang-rt-18-dev-wasm32`. `TOOLCHAIN` lists the
package versions the committed file was made with. The same sources and the same package versions give the same bytes
(tried twice, in separate containers, with the same SHA-256). A newer package version may give other bytes that do the same:
then build, run `npm test`, and commit the new file with its checksum and `TOOLCHAIN`.

To move to another Codec 2 release: change `SOURCE` (version, address, SHA-256) and the Android app's `codec2Version` and
`codec2Sha256` with it, check that `build.sh`'s list of source files and its codebook tables still match the release's
`src/CMakeLists.txt`, build, make the vectors again (`make-vectors.sh`), and run the tests.

## Files

| File | What |
|---|---|
| `SOURCE` | the Codec 2 release: version, address, SHA-256 |
| `build.sh` | the build, inside the container |
| `COPYING` | Codec 2's licence (LGPL-2.1) |
| `TOOLCHAIN` | the compiler packages the committed file was built with |
| `codec2.wasm.sha256` | the checksum of `print/public/codec2.wasm` |
| `make-vectors.sh`, `ref.c`, `synth.mjs` | the test vectors: made-up sound packed and unpacked by Codec 2 built for the computer (`print/test/vectors`) |
