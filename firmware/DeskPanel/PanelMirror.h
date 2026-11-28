#pragma once
#include <stddef.h>
#include <stdint.h>

namespace panel {
// Same big-endian RGB565 PackBits used for incoming legacy frames. Runs of
// three or more avoid making alternating pairs more expensive than literals.
constexpr size_t packMirror(const uint16_t *pixels, size_t count, uint8_t *out, size_t capacity) {
  size_t src = 0, dst = 0;
  while (src < count) {
    size_t run = 1;
    while (run < 128 && src+run < count && pixels[src+run] == pixels[src]) ++run;
    if (run >= 3) {
      if (capacity-dst < 3) return 0;
      out[dst++] = uint8_t(0x80 | (run-1));
      out[dst++] = uint8_t(pixels[src] >> 8);
      out[dst++] = uint8_t(pixels[src]);
      src += run;
      continue;
    }
    const size_t start = src;
    do {
      ++src;
      if (src+2 < count && pixels[src] == pixels[src+1] && pixels[src] == pixels[src+2]) break;
    } while (src < count && src-start < 128);
    const size_t length = src-start;
    if (capacity-dst < 1+2*length) return 0;
    out[dst++] = uint8_t(length-1);
    for (size_t i=start; i<src; ++i) {
      out[dst++] = uint8_t(pixels[i] >> 8);
      out[dst++] = uint8_t(pixels[i]);
    }
  }
  return dst;
}
}
