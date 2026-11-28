#pragma once
#include <Arduino_GFX.h>
#include <algorithm>
#include "PanelNavigation.h"

namespace panel {
// Neither supported OLED controller implements hardware axis swapping. Draw the
// local UI into the same physical-order buffer used for rotated desktop pages.
class PanelCanvas : public Arduino_GFX {
public:
  PanelCanvas() : Arduino_GFX(Width, Height) {}
  uint16_t *buffer = nullptr;
  bool begin(int32_t = GFX_NOT_DEFINED) override {
    buffer = static_cast<uint16_t *>(ps_malloc(Pixels * sizeof(*buffer)));
    return buffer != nullptr;
  }
  void writePixelPreclipped(int16_t x, int16_t y, uint16_t color) override {
    buffer[physicalIndex(x, y, _rotation)] = color;
  }
  void writeFastHLine(int16_t x, int16_t y, int16_t w, uint16_t color) override {
    if (w > 0) writeFillRect(x, y, w, 1, color);
  }
  void writeFastVLine(int16_t x, int16_t y, int16_t h, uint16_t color) override {
    if (h > 0) writeFillRect(x, y, 1, h, color);
  }
  void writeFillRectPreclipped(int16_t x, int16_t y, int16_t w, int16_t h, uint16_t color) override {
    const int a = physicalIndex(x, y, _rotation);
    const int b = physicalIndex(x+w-1, y+h-1, _rotation);
    auto *row = buffer + std::min(a/Width,b/Width)*Width + std::min(a%Width,b%Width);
    const int width = _rotation%2 ? h : w, height = _rotation%2 ? w : h;
    for (int i=0; i<height; ++i) std::fill_n(row+i*Width, width, color);
  }
};
}
