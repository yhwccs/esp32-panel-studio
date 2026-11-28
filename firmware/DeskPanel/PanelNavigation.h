#pragma once
#include "FrameCodec.h"

namespace panel {
constexpr uint8_t MaxPages = 8;
static_assert(MaxPages <= 8, "Ready page bitmask uses one byte per orientation");
struct Point { int x, y; };

enum class View { Waiting, Data, Settings, Functions, Mouse };
constexpr bool appView(View view) { return view == View::Functions || view == View::Mouse; }
constexpr const char *viewName(View view) {
  switch (view) {
    case View::Data: return "data";
    case View::Settings: return "settings";
    case View::Functions: return "functions";
    case View::Mouse: return "mouse";
    default: return "waiting";
  }
}
constexpr bool wakeCachedPage(View &view, bool hasFrame) {
  if (!hasFrame || view != View::Waiting) return false;
  view = View::Data;
  return true;
}
constexpr unsigned pageSource(unsigned page, unsigned native, const uint8_t (&ready)[2]) {
  return ready[native] & (1u << page) ? native : 1-native;
}

struct PaintedPage {
  uint32_t count = 0, generation = 0, frame = 0;
  uint8_t page = 0, quarter = 0;
  constexpr void completed(uint32_t gen, uint8_t index, uint32_t serial, uint8_t rotation) {
    ++count;
    generation = gen;
    page = index;
    frame = serial;
    quarter = rotation;
  }
  constexpr unsigned rotationDegrees() const { return unsigned(quarter)*90; }
};

// Tag every hardware report with the epoch of the first physical contact.
// An I2C error or a second finger doesn't release the original interaction.
struct ContactEpoch {
  uint32_t origin = 0;
  bool down = false;
  constexpr uint32_t report(uint32_t sampled, int count, int event, bool ioError) {
    const bool released = !ioError && (count == 0 || (count == 1 && event == 1));
    if (!down && !ioError && !released) {
      down = true;
      origin = sampled;
    }
    const uint32_t stamp = down ? origin : sampled;
    if (released) down = false;
    return stamp;
  }
};

// Clockwise on the physical glass. This inverse rotation maps a finger position
// or physical output pixel into the logical landscape/portrait frame.
constexpr Point logicalPoint(Point p, uint8_t quarter) {
  switch (quarter) {
    case 1: return {p.y, Width - 1 - p.x};
    case 2: return {Width - 1 - p.x, Height - 1 - p.y};
    case 3: return {Height - 1 - p.y, p.x};
    default: return p;
  }
}
constexpr int physicalIndex(int x, int y, uint8_t quarter) {
  switch (quarter) {
    case 1: return x * Width + Width - 1 - y;
    case 2: return (Height - 1 - y) * Width + Width - 1 - x;
    case 3: return (Height - 1 - x) * Width + y;
    default: return y * Width + x;
  }
}
constexpr uint8_t nextReadyPage(uint8_t current, uint8_t count, uint8_t mask, int direction) {
  for (int n=1; n<count; ++n) {
    int candidate = (current + direction*n + count) % count;
    if (mask & (1 << candidate)) return candidate;
  }
  return current;
}
constexpr int distance(int delta) { return delta < 0 ? -delta : delta; }
constexpr int swipeDirection(int dx, int dy) {
  return distance(dx) >= 40 && distance(dx)*3 > distance(dy)*4 ? (dx<0 ? 1 : -1) : 0;
}

// Distances are expressed in logical pixels after display rotation.
constexpr bool drawerGesture(bool settingsOpen, Point start, Point end) {
  const int dy = end.y - start.y;
  return (settingsOpen ? dy <= -8 : start.y <= 48 && dy >= 8) &&
         distance(dy)*3 > distance(end.x-start.x)*4;
}

// The launcher opens from the logical bottom edge and closes with a downward swipe.
constexpr bool functionsGesture(View view, Point start, Point end, int height) {
  if (view != View::Functions && view != View::Data && view != View::Waiting) return false;
  return drawerGesture(view == View::Functions, {start.x,height-start.y}, {end.x,height-end.y});
}

enum class DrawerPhase { Idle, Dragging, Settling };
constexpr bool settingsPowerBack(View view, View drawerView, DrawerPhase phase) {
  return view == View::Settings || (drawerView == View::Settings && phase != DrawerPhase::Idle);
}

struct DrawerMotion {
  DrawerPhase phase = DrawerPhase::Idle;
  int position = 0, origin = 0, target = 0;
  uint32_t lastMove = 0, sampledAt = 0, duration = 0;
  struct Sample { int position; uint32_t at; };
  Sample path[16]{};
  unsigned count = 0;

  constexpr void sample(int p, uint32_t now) {
    if (count == 16) {
      for (unsigned i=1; i<count; ++i) path[i-1] = path[i];
      --count;
    }
    path[count++] = {p, now};
  }

  constexpr void grab(int start, uint32_t now) {
    phase = DrawerPhase::Dragging;
    position = origin = start;
    sampledAt = lastMove = now;
    count = 0;
    sample(start, now);
  }
  constexpr void drag(int dy, int height, uint32_t now) {
    int next = origin + dy;
    next = next < 0 ? 0 : next > height ? height : next;
    if (next != position) {
      if (sampledAt-lastMove >= 16) sample(position,sampledAt);
      sample(next,now);
      lastMove = now;
    }
    sampledAt = now;
    position = next;
  }
  constexpr int flickDirection(uint32_t now) const {
    if (now-lastMove < 85 && count >= 2) {
      int direction = 0;
      for (int i=int(count)-2; i>=0; --i) {
        uint32_t dt = lastMove-path[i].at;
        if (dt > 105) break;
        const int step = path[i+1].position-path[i].position;
        if (step == 0) continue;
        if (!direction) direction = step > 0 ? 1 : -1;
        if (step*direction < 0) break;
        const int travel = (position-path[i].position)*direction;
        // A single start/end pair is sufficient on a fast FT3168 release.
        if (travel >= 10 && travel*1000 >= 240*int(dt < 8 ? 8 : dt)) return direction;
      }
    }
    return 0;
  }
  constexpr bool openOnRelease(int height, uint32_t now) const {
    int flick = flickDirection(now);
    return flick ? flick > 0 : position*2 >= height;
  }
  constexpr void settle(int end, int height, uint32_t now) {
    origin = position;
    target = end;
    duration = 110 + 120*distance(target-origin)/height;
    lastMove = now;
    phase = DrawerPhase::Settling;
  }
  constexpr void advance(uint32_t now) {
    const uint32_t elapsed = now-lastMove;
    if (origin == target || elapsed >= duration) {
      position = target;
      phase = DrawerPhase::Idle;
      return;
    }
    // Cubic ease-out in fixed point; drawing never blocks waiting for the next tick.
    const int t = 1024*(duration-elapsed)/duration;
    const int weight = (t*t/1024)*t/1024;
    position = target + (origin-target)*weight/1024;
  }
};

constexpr bool usableLiftPoint(uint8_t address, uint8_t count, bool lifted, int x, int y) {
  // Some FT3168 release reports clear the count before updating the event
  // coordinates. A cleared register or a stale "contact" is never a lift point.
  return lifted && (count == 1 || (!count && address == 0x38)) &&
         (x || y) && x < Width && y < Height;
}

// Map the visible bottom portion of the settings sheet to the logical top
// edge in physical framebuffer coordinates. Backdrop pixels stay stationary.
struct DrawerStrip { int sx, sy, dx, dy, width, height; };
constexpr DrawerStrip drawerStrip(uint8_t quarter, int extent) {
  switch (quarter) {
    case 1: return {0, 0, Width-extent, 0, extent, Height};
    case 2: return {0, 0, 0, Height-extent, Width, extent};
    case 3: return {Width-extent, 0, 0, 0, extent, Height};
    default: return {0, Height-extent, 0, 0, Width, extent};
  }
}
// From the opposite edge the visible top rows travel up with the finger.
constexpr DrawerStrip drawerStripBottom(uint8_t quarter, int extent) {
  return drawerStrip((quarter+2)%4, extent);
}
}
