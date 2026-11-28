#pragma once
#include <stdint.h>
#include <stddef.h>

namespace panel {
// SSIDs are arbitrary octets on the air. Offer only names that can make a
// round trip through the editor's UTF-8 string and the board's WIFI command.
constexpr bool validSsidUtf8(const uint8_t *data, size_t size) {
  for (size_t i=0; i<size;) {
    uint8_t lead = data[i++];
    if (!lead) return false;
    if (lead < 0x80) continue;
    if (lead < 0xc2 || lead > 0xf4) return false;
    size_t extra = lead < 0xe0 ? 1 : lead < 0xf0 ? 2 : 3;
    if (i+extra > size) return false;
    uint8_t second = data[i];
    if ((lead == 0xe0 && second < 0xa0) || (lead == 0xed && second >= 0xa0) ||
        (lead == 0xf0 && second < 0x90) || (lead == 0xf4 && second >= 0x90)) return false;
    while (extra--) if ((data[i++] & 0xc0) != 0x80) return false;
  }
  return size != 0;
}
}
