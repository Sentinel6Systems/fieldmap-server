/* Reference: encode raw s16 to .c2, decode .c2 to raw, natively. ref enc MODE in.raw out.c2 | ref dec in.c2 out.raw */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "codec2.h"
int main(int argc, char **argv) {
  if (argc < 4) return 2;
  int enc = !strcmp(argv[1], "enc");
  FILE *in = fopen(argv[enc ? 3 : 2], "rb"), *out = fopen(argv[enc ? 4 : 3], "wb");
  if (!in || !out) return 2;
  int mode;
  if (enc) {
    mode = atoi(argv[2]);
    unsigned char h[7] = {0xC0, 0xDE, 0xC2, 1, 2, (unsigned char)mode, 0};
    fwrite(h, 1, 7, out);
  } else {
    unsigned char h[7];
    if (fread(h, 1, 7, in) != 7 || h[0] != 0xC0 || h[1] != 0xDE || h[2] != 0xC2) return 3;
    mode = h[5];
  }
  struct CODEC2 *c = codec2_create(mode);
  int n = codec2_samples_per_frame(c), b = codec2_bytes_per_frame(c);
  short pcm[1000]; unsigned char bits[64];
  if (enc) {
    while (fread(pcm, 2, n, in) == (size_t)n) { codec2_encode(c, bits, pcm); fwrite(bits, 1, b, out); }
  } else {
    while (fread(bits, 1, b, in) == (size_t)b) { codec2_decode(c, pcm, bits); fwrite(pcm, 2, n, out); }
  }
  codec2_destroy(c); fclose(out);
  return 0;
}
