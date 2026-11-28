#pragma once
#include <stdint.h>

namespace panel {
constexpr int expand5(int v) { return (v << 3) | (v >> 2); }
constexpr int expand6(int v) { return (v << 2) | (v >> 4); }
constexpr int luma8(int r, int g, int b) { return (54*r + 183*g + 19*b + 128) >> 8; }
constexpr int luma565(uint16_t color) {
  return luma8(expand5(color >> 11), expand6((color >> 5) & 63), expand5(color & 31));
}
constexpr int themeChannel(int channel, int y) {
  const int target = 255-y;
  if (target > y)
    return channel + ((255-channel)*(target-y) + (255-y)/2)/(255-y);
  return (channel*target + y/2)/y;
}
constexpr uint16_t light565(uint16_t color) {
  const int r = expand5(color >> 11), g = expand6((color >> 5) & 63), b = expand5(color & 31);
  const int y = luma8(r,g,b);
  return uint16_t(((themeChannel(r,y) >> 3) << 11) |
                  ((themeChannel(g,y) >> 2) << 5) | (themeChannel(b,y) >> 3));
}
}
