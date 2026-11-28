#pragma once

#include "PanelNavigation.h"
#include "SideButtons.h"

namespace panel {
enum class MouseAction { None, Left, Right, Middle, Back, Shutdown };

class MouseKeys {
 public:
  static constexpr uint32_t HoldMs = 400, BackMs = 2000, ShutdownMs = 5000;
  static constexpr uint32_t MenuShutdownMs = 3000;
  constexpr bool wheel() const { return wheelHeld; }
  constexpr bool bootDown() const { return boot.pressed(); }
  constexpr bool powerDown() const { return power.pressed(); }
  constexpr bool blockPointer() const { return boot.hasContact() || power.hasContact(); }
  constexpr uint32_t powerHintMs() const { return hintMs; }
  constexpr void scrolled() { usedWheel = true; }

  constexpr MouseAction poll(uint32_t now, bool b, bool valid, bool p, bool gap = false, bool launcher = false) {
    if (gap || !valid || (b && p) || (now-lastSample > 250 && (boot.hasContact() || power.hasContact()))) {
      *this = {};
    }
    lastSample = now;
    if (!valid || (b && p)) {
      awaitBothUp = true;
      return MouseAction::None;
    }
    if (awaitBothUp) {
      if (b || p) return MouseAction::None;
      awaitBothUp = false;
    }
    using Edge = DebouncedButton::Edge;
    const auto be = boot.poll(now,b), pe = power.poll(now,p);
    if (be == Edge::Pressed) usedWheel = false;
    wheelHeld = !launcher && b && boot.pressed() && boot.uninterruptedHold(now) >= HoldMs;
    if (pe == Edge::Pressed) powerSpent = false;
    // If a release bounces back before debounce finishes, never resume a long
    // press countdown using time from before that release.
    if (powerWasReleased && p && power.pressed()) powerSpent = true;
    powerWasReleased = !p && power.pressed();
    const uint32_t age = p && power.pressed() && !powerSpent ? power.uninterruptedHold(now) : 0;
    hintMs = age >= HoldMs ? age : 0;
    if (launcher ? age >= MenuShutdownMs : age > ShutdownMs) {
      powerSpent = true;
      return MouseAction::Shutdown;
    }
    if (pe == Edge::Released && !powerSpent) {
      const uint32_t ms = power.releaseDuration();
      if (!launcher && ms > BackMs && ms <= ShutdownMs) return MouseAction::Back;
      if (ms < HoldMs) return launcher ? MouseAction::Back : MouseAction::Right;
    }
    if (!launcher && be == Edge::Released) {
      if (boot.releaseDuration() < HoldMs) return MouseAction::Left;
      if (!usedWheel) return MouseAction::Middle;
    }
    return MouseAction::None;
  }

 private:
  DebouncedButton boot, power;
  bool wheelHeld = false, usedWheel = false, powerSpent = false;
  bool powerWasReleased = false, awaitBothUp = false;
  uint32_t lastSample = 0, hintMs = 0;
};

struct MouseDelta { int x = 0, y = 0, wheel = 0; bool scrolling = false; };
constexpr uint8_t DefaultMouseSpeed = 3;
constexpr bool DefaultScrollReversed = true;
constexpr int mouseGain(unsigned speed) {
  constexpr int gains[] = {1, 2, 4, 6, 10};
  return speed >= 1 && speed <= 5 ? gains[speed-1] : gains[DefaultMouseSpeed-1];
}

class MouseStroke {
 public:
  constexpr void begin(Point p) { last = origin = p; remainder = 0; tap = true; }
  constexpr void cancelTap() { tap = false; }
  constexpr bool isTap(uint32_t elapsed) const { return tap && elapsed <= 320; }
  constexpr void resetWheel() { remainder = 0; }
  constexpr MouseDelta move(Point p, bool wheel, bool suppress, unsigned speed, bool scrollReversed = DefaultScrollReversed) {
    int dx = p.x-last.x, dy = p.y-last.y;
    last = p;
    if (wheel || suppress) cancelTap();
    if (tap) {
      dx = p.x-origin.x;
      dy = p.y-origin.y;
      if (dx*dx + dy*dy <= 36) return {};
      cancelTap();
    }
    if (wheel) {
      remainder += dy;
      const int steps = remainder / PixelsPerStep;
      const bool scrolling = distance(remainder) >= 6;
      remainder -= steps * PixelsPerStep;
      return {0,0,scrollReversed ? steps : -steps,scrolling};
    }
    remainder = 0;
    const int gain = mouseGain(speed);
    return suppress ? MouseDelta{} : MouseDelta{dx*gain,dy*gain,0};
  }
 private:
  static constexpr int PixelsPerStep = 16;
  Point last{}, origin{};
  bool tap = false;
  int remainder = 0;
};
}
