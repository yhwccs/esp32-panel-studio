#pragma once
#include <algorithm>
#include <cstdint>

namespace panel {
// UI samples can arrive in bursts while BLE is busy. Merge adjacent motion
// and reserve both edges of every accepted click so a release can be retried.
class MouseReports {
 public:
  constexpr void clear() { head = count = 0; }

  constexpr void motion(int x, int y, int wheel) {
    if (!x && !y && !wheel) return;
    x = std::clamp(x, -4096, 4096);
    y = std::clamp(y, -4096, 4096);
    wheel = std::clamp(wheel, -256, 256);
    if (count) {
      auto &tail = entries[(head + count - 1) % Capacity];
      if (tail.x || tail.y || tail.wheel) {
        tail.x = std::clamp(tail.x + x, -4096, 4096);
        tail.y = std::clamp(tail.y + y, -4096, 4096);
        tail.wheel = std::clamp(tail.wheel + wheel, -256, 256);
        return;
      }
    }
    if (count < Capacity) append({0, x, y, wheel});
  }

  constexpr void click(uint8_t button) {
    if (count + 2 > Capacity) return;
    append({button, 0, 0, 0});
    append({0, 0, 0, 0});
  }

  template<class Sender> constexpr void flush(Sender send) {
    for (unsigned i = 0; count && i < 8; ++i) {
      auto &next = entries[head];
      const int x = std::clamp(next.x, -127, 127), y = std::clamp(next.y, -127, 127);
      const int wheel = std::clamp(next.wheel, -127, 127);
      if (!send(next.button, x, y, wheel)) break;
      next.x -= x;
      next.y -= y;
      next.wheel -= wheel;
      if (!next.x && !next.y && !next.wheel) {
        head = (head + 1) % Capacity;
        --count;
      }
    }
  }

 private:
  struct Event { uint8_t button; int x, y, wheel; };
  static constexpr unsigned Capacity = 32;
  Event entries[Capacity]{};
  unsigned head = 0, count = 0;

  constexpr void append(Event event) {
    entries[(head + count) % Capacity] = event;
    ++count;
  }
};
}
