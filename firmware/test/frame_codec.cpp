#include "../DeskPanel/FrameCodec.h"

using namespace panel;

constexpr bool mixedFrame() {
  static_assert(Pixels%128 == 0);
  uint8_t data[257 + 3*(Pixels/128-1) + 1]{};
  size_t n = 0;
  data[n++] = 127;
  for (unsigned p=0; p<128; ++p) {
    data[n++] = uint8_t(p);
    data[n++] = uint8_t(255-p);
  }
  for (size_t group=1; group<Pixels/128; ++group) {
    data[n++] = 255;
    data[n++] = uint8_t(group>>8);
    data[n++] = uint8_t(group);
  }
  uint16_t pixels[Pixels]{};
  if (decodeFrame(data,n-1,nullptr) || decodeFrame(data,n+1,nullptr)) return false;
  if (!decodeFrame(data,n,nullptr) || !decodeFrame(data,n,pixels)) return false;
  for (unsigned p=0; p<128; ++p) if (pixels[p] != (p<<8)+(255-p)) return false;
  for (size_t group=1; group<Pixels/128; ++group)
    if (pixels[group*128] != group || pixels[(group+1)*128-1] != group) return false;
  return true;
}
static_assert(mixedFrame());

constexpr bool themedFrame() {
  uint8_t data[14+3*(Pixels/128)]{'T','H','M','1',0,2,0xf8,0x1f,0xff,0xff,0xf8,0x1f,0xf8,0x1f};
  for (size_t i=14; i<sizeof(data); i+=3) { data[i]=255; data[i+2]=1; }
  ThemedPacket p;
  if (!parsePagePacket(data,sizeof(data),p) || p.count!=2 || p.raster!=data+14 ||
      readWord(p.table)!=0xf81f || readWord(p.table+2)!=0xffff || readWord(p.table+6)!=0xf81f)
    return false;
  data[16]=2;
  if (parsePagePacket(data,sizeof(data),p)) return false;
  data[16]=1;
  data[5]=0;
  return !parsePagePacket(data,sizeof(data),p) && !parsePagePacket(data,3,p);
}
static_assert(themedFrame());
int main() {}
