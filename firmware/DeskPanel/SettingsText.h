#pragma once
#include <cstring>
#include "PanelNavigation.h"
#include "SettingsGlyphs.h"

namespace panel::settingsType {
struct Ink {
  uint16_t levels[16];
  Ink(uint16_t foreground, uint16_t background) {
    for (int a=0; a<16; ++a) {
      const int b = 15-a;
      const int r = ((foreground>>11)*a + (background>>11)*b + 7)/15;
      const int g = (((foreground>>5)&63)*a + ((background>>5)&63)*b + 7)/15;
      const int blue = ((foreground&31)*a + (background&31)*b + 7)/15;
      levels[a] = (r<<11) | (g<<5) | blue;
    }
  }
};

inline const Mask *glyph(const Digits &font, char c) {
  const char *found = std::strchr(font.symbols, c);
  return found ? font.glyphs + (found - font.symbols) : nullptr;
}

inline int widthOf(const Digits &font, const char *text) {
  int width = 0;
  for (; *text; ++text) {
    if (const auto *cell = glyph(font, *text)) width += cell->width;
  }
  return width;
}

inline void draw(uint16_t *buffer, uint8_t quarter, int x, int y, const Mask &mask, const Ink &ink) {
  const int w = quarter%2 ? Height : Width, h = quarter%2 ? Width : Height;
  const int first = x < 0 ? -x : 0, end = x+mask.width > w ? w-x : mask.width;
  if (first >= end) return;
  constexpr int stride[] = {1, Width, -1, -Width};
  for (int row=y<0 ? -y : 0; row<mask.height && y+row<h; ++row) {
    int offset = physicalIndex(x+first, y+row, quarter);
    for (int col=first; col<end; ++col) {
      const int i = row*mask.width+col;
      const uint8_t pair = mask.pixels[i/2];
      const uint8_t alpha = i%2 ? pair&15 : pair>>4;
      if (alpha) buffer[offset] = ink.levels[alpha];
      offset += stride[quarter];
    }
  }
}

inline void draw(uint16_t *buffer, uint8_t quarter, int x, int y, const Digits &font, const char *text, const Ink &ink) {
  for (; *text; ++text) {
    if (const auto *cell = glyph(font, *text)) {
      draw(buffer, quarter, x, y, *cell, ink);
      x += cell->width;
    }
  }
}
}
