#pragma once

#include <inttypes.h>
#include <stddef.h>
#include <stdio.h>

namespace panel {

struct TouchTrace {
  uint32_t seq, ms;
  int rotationDeg, viewStart, viewTarget;
  int sx, sy, ex, ey, minDx, maxDx, minDy, maxDy;
  int samples, moves;
  uint32_t irqDelta;
  int firstEvent, lastEvent, lastCount, rawLastX, rawLastY, gestureReg, result, flick;
};

class TouchHistory {
  static constexpr size_t Limit = 6;
  TouchTrace entries[Limit]{};
  size_t next = 0, count = 0;
  uint32_t sequence = 0;

public:
  void append(TouchTrace trace) {
    trace.seq = ++sequence;
    entries[next] = trace;
    next = (next + 1) % Limit;
    if (count < Limit) ++count;
  }

  // Return the complete reply length, excluding its terminating NUL.
  // On insufficient capacity, leave an empty reply so no partial row is sent.
  size_t format(char *out, size_t capacity, uint32_t irqTotal, uint32_t drops, uint32_t errors) const {
    if (!out || !capacity) return 0;
    int n = snprintf(out, capacity, "TOUCH/1 %u %" PRIu32 " %" PRIu32 " %" PRIu32 "\n",
                     static_cast<unsigned>(count), irqTotal, drops, errors);
    if (n < 0 || static_cast<size_t>(n) >= capacity) {
      out[0] = 0;
      return 0;
    }
    size_t offset = static_cast<size_t>(n);
    for (size_t i = 0; i < count; ++i) {
      const TouchTrace &t = entries[(next + Limit - count + i) % Limit];
      n = snprintf(out + offset, capacity - offset,
                   "T %" PRIu32 " %" PRIu32 " %d %d %d %d %d %d %d %d %d %d %d %d %d %" PRIu32
                   " %d %d %d %d %d %d %d %d\n",
                   t.seq, t.ms, t.rotationDeg, t.viewStart, t.viewTarget,
                   t.sx, t.sy, t.ex, t.ey, t.minDx, t.maxDx, t.minDy, t.maxDy,
                   t.samples, t.moves, t.irqDelta, t.firstEvent, t.lastEvent, t.lastCount,
                   t.rawLastX, t.rawLastY, t.gestureReg, t.result, t.flick);
      if (n < 0 || static_cast<size_t>(n) >= capacity - offset) {
        out[0] = 0;
        return 0;
      }
      offset += static_cast<size_t>(n);
    }
    return offset;
  }
};

} // namespace panel
