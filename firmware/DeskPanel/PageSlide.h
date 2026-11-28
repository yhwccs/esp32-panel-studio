#pragma once
#include "PanelNavigation.h"
#include <string.h>

namespace panel {
class PageTurnQueue {
public:
  constexpr bool empty() const { return count == 0; }
  constexpr void clear() { first = count = 0; }
  constexpr void push(int direction) {
    if (count == Capacity) return;
    steps[(first + count) % Capacity] = direction;
    ++count;
  }
  constexpr int pop() {
    if (!count) return 0;
    const int direction = steps[first];
    first = (first + 1) % Capacity;
    --count;
    return direction;
  }
private:
  static constexpr unsigned Capacity = 8;
  int8_t steps[Capacity]{};
  unsigned first = 0, count = 0;
};

constexpr bool horizontalPageGesture(int dx, int dy) {
  return distance(dx) >= 8 && distance(dx) * 3 > distance(dy) * 4;
}

struct PageSlide {
  DrawerMotion motion;
  uint8_t destination = 0;
  int direction = 0, span = 0, extreme = 0;
  bool returning = false;

  constexpr void begin(uint8_t page, int towards, int width, uint32_t now) {
    destination = page;
    direction = towards;
    span = width;
    extreme = 0;
    returning = false;
    motion.grab(0, now);
  }
  constexpr void drag(int dx, uint32_t now) {
    if (motion.phase != DrawerPhase::Dragging) return;
    motion.drag(-direction * dx, span, now);
    const int p = motion.position;
    // Latch a deliberate reversal through pauses and small end-point jitter.
    if (returning ? p < extreme : p > extreme) extreme = p;
    else if (distance(p - extreme) >= 12) {
      returning = !returning;
      extreme = p;
    }
  }
  constexpr bool commitOnRelease(uint32_t sampleTime) const {
    if (returning || motion.position == 0) return false;
    return motion.position * 2 >= span ||
           (motion.position >= 24 && motion.flickDirection(sampleTime) > 0);
  }
};

// Render an incoming desktop page before freezing it. Legacy streams may have
// only portrait data, and a new generation can arrive one orientation at a time.
inline void orientPage(uint16_t *out, const uint16_t *source, bool landscape,
                       uint8_t quarter, uint16_t background) {
  const int sw = landscape ? Height : Width, sh = landscape ? Width : Height;
  const int w = quarter % 2 ? Height : Width, h = quarter % 2 ? Width : Height;
  if (w == sw) {
    const int stepX[] = {1, -w, -1, w};
    const int stepY[] = {w, 1, -w, -1};
    const Point start = logicalPoint({0, 0}, quarter);
    int row = start.y * w + start.x;
    for (int y = 0; y < Height; ++y, row += stepY[quarter]) {
      int index = row;
      for (int x = 0; x < Width; ++x, index += stepX[quarter]) *out++ = source[index];
    }
    return;
  }
  const int dw = h * sw / sh < w ? h * sw / sh : w;
  const int dh = w * sh / sw < h ? w * sh / sw : h;
  const int left = (w - dw) / 2, top = (h - dh) / 2;
  for (size_t i = 0; i < Pixels; ++i) out[i] = background;
  const int stride = physicalIndex(1, 0, quarter) - physicalIndex(0, 0, quarter);
  const int step = sw / dw, remainder = sw % dw;
  for (int y = 0; y < dh; ++y) {
    int target = physicalIndex(left, top + y, quarter);
    int sourceIndex = (y * sh / dh) * sw, fraction = 0;
    for (int x = 0; x < dw; ++x, target += stride) {
      out[target] = source[sourceIndex];
      fraction += remainder;
      sourceIndex += step;
      if (fraction >= dw) { ++sourceIndex; fraction -= dw; }
    }
  }
}

// Both inputs have already been rotated into physical glass order. A horizontal
// slide in logical space therefore needs either two row spans or two big blocks.
inline void composePageSlide(uint16_t *out, const uint16_t *from, const uint16_t *to,
                             uint8_t quarter, int direction, int extent) {
  const bool vertical = quarter % 2;
  const int span = vertical ? Height : Width;
  const bool negative = (direction > 0) == (quarter < 2);
  const int first = negative ? span - extent : extent;
  const uint16_t *a = negative ? from : to;
  const uint16_t *b = negative ? to : from;
  const int scale = vertical ? Width : 1;
  const int firstPixels = first * scale, secondPixels = (span - first) * scale;
  for (int row = 0; row < (vertical ? 1 : Height); ++row) {
    const int i = row * Width;
    memcpy(out + i, a + i + secondPixels, firstPixels * sizeof(uint16_t));
    memcpy(out + i + firstPixels, b + i, secondPixels * sizeof(uint16_t));
  }
}
}
