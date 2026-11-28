#pragma once

#include <stddef.h>
#include <stdint.h>

namespace panel {
constexpr uint16_t Width = 368;
constexpr uint16_t Height = 448;
constexpr size_t Pixels = static_cast<size_t>(Width) * Height;
constexpr size_t MaxPayload = 340000;

// Pass nullptr to validate before replacing the last complete frame.
constexpr uint16_t readWord(const uint8_t *p) { return uint16_t((p[0] << 8) | p[1]); }

constexpr bool decodeFrame(const uint8_t *data, size_t size, uint16_t *output,
                           uint32_t paletteSize = 65536) {
  size_t src = 0;
  size_t dst = 0;
  if (size > MaxPayload) return false;
  while (src < size) {
    const uint8_t header = data[src++];
    const bool repeat = (header & 0x80) != 0;
    const size_t count = (header & 0x7f) + 1;
    const size_t bytes = repeat ? 2 : count * 2;
    if (bytes > size - src || count > Pixels - dst) return false;
    if (paletteSize < 65536) {
      for (size_t i = 0; i < bytes; i += 2)
        if (readWord(data+src+i) >= paletteSize) return false;
    }
    if (output && repeat) {
      // Read a repeated colour only once from the PSRAM receive buffer.
      const uint16_t color = uint16_t((data[src] << 8) | data[src+1]);
      for (size_t i = 0; i < count; ++i) output[dst+i] = color;
    } else if (output) {
      for (size_t i = 0; i < count; ++i)
        output[dst+i] = uint16_t((data[src+2*i] << 8) | data[src+2*i+1]);
    }
    src += bytes;
    dst += count;
  }
  return dst == Pixels;
}

struct ThemedPacket {
  const uint8_t *table = nullptr;
  uint16_t count = 0;
  const uint8_t *raster = nullptr;
  size_t length = 0;
};

constexpr bool parsePagePacket(const uint8_t *data, size_t size, ThemedPacket &packet) {
  if (!size || size > MaxPayload) return false;
  packet = {nullptr,0,data,size};
  if (size < 4 || data[0]!='T' || data[1]!='H' || data[2]!='M' || data[3]!='1')
    return decodeFrame(data,size,nullptr);
  if (size < 6) return false;
  const uint16_t count = readWord(data+4);
  const size_t start = 6 + 4*size_t(count);
  if (!count || start >= size || !decodeFrame(data+start,size-start,nullptr,count)) return false;
  packet = {data+6,count,data+start,size-start};
  return true;
}
}
