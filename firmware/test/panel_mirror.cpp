#include "../DeskPanel/PanelMirror.h"
#include "../DeskPanel/FrameCodec.h"
#include <string.h>
using namespace panel;

constexpr bool mirrorWireFormat() {
  const uint16_t p[] = {0xffff,0xffff,0x3456,0x3456,0x3456,0x1234};
  uint8_t out[11]{};
  if (packMirror(p,6,out,10) || packMirror(p,6,out,11) != 11) return false;
  const uint8_t expected[] = {1,255,255,255,255,130,0x34,0x56,0,0x12,0x34};
  for (size_t i=0; i<11; ++i) if (out[i] != expected[i]) return false;
  uint16_t pixels[261]{};
  for (unsigned i=132;i<261;++i) pixels[i]=i;
  uint8_t packet[272]{};
  const size_t n=packMirror(pixels,261,packet,sizeof(packet));
  return n==266 && packet[0]==255 && packet[3]==131 && packet[6]==127 && packet[263]==0;
}
static_assert(mirrorWireFormat());
static_assert(2*Pixels+(Pixels+127)/128+96 < MaxPayload);

// Calibration layers and full-screen mirrors share the same lossless wire
// format. Mixed short runs repeatedly break literal packets.
int main() {
  static uint16_t original[Pixels], decoded[Pixels];
  alignas(uint16_t) static uint8_t buffer[MaxPayload];
  constexpr size_t prefix = 96;
  auto *settingsLayer = reinterpret_cast<uint16_t *>(buffer+MaxPayload-sizeof(original));
  for (unsigned mode=0; mode<4; ++mode) {
    for (size_t i=0; i<Pixels; ++i) {
      const size_t group = i/131;
      original[i] = mode==0 ? uint16_t(i) : mode==1 ? 0x5a5a :
          mode==2 ? uint16_t(i%131 < 3 ? group : i) : uint16_t(i%7 < 3 ? group : i);
    }
    const size_t bytes = packMirror(original, Pixels, buffer+prefix, MaxPayload-prefix);
    if (!bytes || !decodeFrame(buffer+prefix, bytes, decoded) ||
        memcmp(original, decoded, sizeof(original))) return 1;
    // The settings prefetch paints into the tail of its own transmit buffer.
    memcpy(settingsLayer, original, sizeof(original));
    if (packMirror(settingsLayer, Pixels, buffer+prefix, MaxPayload-prefix) != bytes ||
        !decodeFrame(buffer+prefix, bytes, decoded) || memcmp(original, decoded, sizeof(original))) return 2;
  }
  return 0;
}
