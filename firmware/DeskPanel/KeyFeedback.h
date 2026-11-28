#pragma once

#include <algorithm>
#include <math.h>
#include "SettingsControls.h"
#include "MouseInput.h"
#include "SettingsArt.h"

namespace panel {
enum class FeedbackKey { Boot, Power };

// The display and the off-screen background both use native physical coordinates.
// The badges stay next to their switches. Text and symbols follow the current UI.
class KeyFeedback {
 public:
  bool paintedOverlay() const {
    return lastDial.mode != Modal::Hidden || lastEdges[0].visible() || lastEdges[1].visible();
  }
  void press(FeedbackKey key, uint32_t now) {
    if (modal == Modal::BootDone) {
      modal = Modal::Hidden;
      badge = Badge::None;
    }
    edges[index(key)] = {true, true, now};
    force = true;
  }

  void release(FeedbackKey key, uint32_t now) {
    edges[index(key)] = {true, false, now};
    force = true;
  }

  void bootCountdown(bool playing, uint32_t remainingMs) {
    if (isPower(modal) || modal == Modal::Error || modal == Modal::BootDone) return;
    if (remainingMs > 1600) {
      clearBootCountdown();
      return;
    }
    force |= modal != Modal::BootCountdown || targetPlaying != playing || (remaining && !remainingMs);
    modal = Modal::BootCountdown;
    targetPlaying = playing;
    remaining = remainingMs;
  }

  void clearBootCountdown() {
    if (modal == Modal::BootCountdown) {
      modal = Modal::Hidden;
      force = true;
    }
  }

  void bootToggle(bool playing, uint32_t now) {
    if (isPower(modal) || modal == Modal::Error) return;
    modal = Modal::BootDone;
    targetPlaying = playing;
    remaining = 0;
    badge = playing ? Badge::Playing : Badge::Paused;
    badgeAt = now;
    force = true;
  }

  void powerCountdown(uint32_t remainingMs) {
    force |= modal != Modal::Countdown || (remaining != 0 && remainingMs == 0);
    modal = Modal::Countdown;
    remaining = std::min(uint32_t(3000), remainingMs);
  }

  void mousePowerCountdown(uint32_t elapsedMs) {
    const Modal next = elapsedMs > MouseKeys::BackMs ? Modal::MouseReturnReady : Modal::MouseReturnPending;
    const uint32_t left = elapsedMs > MouseKeys::ShutdownMs ? 0 : MouseKeys::ShutdownMs+1-elapsedMs;
    force |= modal != next || (remaining != 0 && left == 0);
    modal = next;
    remaining = left;
  }

  void clearPower() {
    if (isPower(modal)) {
      modal = Modal::Hidden;
      force = true;
    }
  }

  void powerError(uint32_t now) {
    modal = Modal::Error;
    errorAt = now;
    force = true;
  }

  // With frameRedrawn=true this is the full-frame presenter: each pixel is
  // sent once, after applying feedback. Timer ticks update only changed areas.
  // Returns true once the active shutdown countdown has been sent to the screen.
  template <typename Display>
  bool paint(Display &screen, uint16_t *base, uint8_t quarter,
             uint32_t now, bool frameRedrawn, bool light = false) {
    if (!base) return false;
    const bool rotated = quarter != paintedQuarter;
    if (!frameRedrawn && !rotated && !force && now - paintedAt < 32) {
      return isPower(lastDial.mode);
    }
    paintedAt = now;
    paintedQuarter = quarter;
    force = false;

    if (badge != Badge::None && now - badgeAt >= 1000) badge = Badge::None;
    const EdgeView nextEdges[] = {edgeView(0, now), edgeView(1, now)};
    if (modal == Modal::Error && now - errorAt >= 1700) modal = Modal::Hidden;
    if (modal == Modal::BootDone && now - badgeAt >= 850) modal = Modal::Hidden;
    const int duration = isMousePower(modal) ? MouseKeys::ShutdownMs+1 :
                         isBoot(modal) ? SideButtons::BootHoldMs : SideButtons::CountdownMs;
    const int step = (duration - static_cast<int>(remaining)) * 100 / duration;
    const int seconds = int((remaining + 999) / 1000);
    const DialView next = {modal, step, seconds, targetPlaying};
    const bool drawDial = !(next == lastDial) || (rotated && modal != Modal::Hidden);
    const bool showDial = modal != Modal::Hidden;
    const bool showEdge = nextEdges[0].visible() || nextEdges[1].visible();
    const auto &colors = light ? lightColors : darkColors;
    if (frameRedrawn && !showDial && !showEdge) {
      // This writable-pointer overload streams RAM to the bus; it reads base.
      screen.draw16bitRGBBitmap(0, 0, base, Width, Height);
    } else {
      Point hand{};
      if (showDial && (drawDial || frameRedrawn)) {
        const float angle = step * (6.28318530718f / 100.0f);
        hand = {int(lroundf(1024*sinf(angle))), -int(lroundf(1024*cosf(angle)))};
      }
      auto pixel = [&](int x, int y, uint16_t color) {
        if (showDial && x >= DialLeft && x < DialLeft+DialSize && y >= DialTop && y < DialTop+DialSize) {
          Point p = logicalPoint({x,y}, quarter);
          const int w = quarter % 2 ? Height : Width, h = quarter % 2 ? Width : Height;
          return dialPixel(p.x-w/2, p.y-h/2, color, next, hand.x, hand.y, colors);
        }
        if (showEdge && x >= Width-52) {
          const unsigned i = y < Height/2 ? 0 : 1;
          const int dy = y-edgeCenter(i);
          if (dy >= -40 && dy < 40 && nextEdges[i].visible())
            return edgePixel(x, dy, quarter, color, i, nextEdges[i], colors);
        }
        return color;
      };
      if (frameRedrawn) {
        region(screen, base, 0, 0, Width, Height, pixel);
      } else {
        for (unsigned i = 0; i < 2; ++i) {
          if (!(nextEdges[i] == lastEdges[i]) || (rotated && nextEdges[i].visible()))
            region(screen, base, Width-52, edgeCenter(i)-40, 52, 80, pixel);
        }
        if (drawDial) region(screen, base, DialLeft, DialTop, DialSize, DialSize, pixel);
      }
    }
    lastEdges[0] = nextEdges[0];
    lastEdges[1] = nextEdges[1];
    lastDial = next;
    return isPower(modal);
  }

 private:
  enum class Modal { Hidden, Countdown, Error, BootCountdown, BootDone, MouseReturnPending, MouseReturnReady };
  static constexpr bool isBoot(Modal m) { return m == Modal::BootCountdown || m == Modal::BootDone; }
  static constexpr bool isMousePower(Modal m) { return m == Modal::MouseReturnPending || m == Modal::MouseReturnReady; }
  static constexpr bool isPower(Modal m) { return m == Modal::Countdown || isMousePower(m); }
  enum class Badge { None, Playing, Paused };
  struct Edge { bool active = false, held = false; uint32_t at = 0; };
  struct EdgeView {
    int intensity = 0, length = 0, iconAlpha = 0;
    Badge icon = Badge::None;
    bool visible() const { return intensity || iconAlpha; }
    bool operator==(const EdgeView &other) const {
      return intensity == other.intensity && length == other.length &&
             iconAlpha == other.iconAlpha && icon == other.icon;
    }
  };
  struct DialView {
    Modal mode = Modal::Hidden;
    int step = 0, seconds = 0;
    bool playing = false;
    bool operator==(const DialView &other) const {
      if (mode != other.mode || (isBoot(mode) && playing != other.playing)) return false;
      return (!isPower(mode) && mode != Modal::BootCountdown) ||
             (step == other.step && seconds == other.seconds);
    }
  };

  static constexpr int DialSize = 212, StripRows = 8;
  static constexpr int DialLeft = (Width-DialSize)/2, DialTop = (Height-DialSize)/2;
  static constexpr int edgeCenter(unsigned i) { return physicalKeyPosition(i != 0).y; }
  struct Colors { uint16_t aqua, amber, hot, surface, ink, muted, track; };
  static constexpr Colors darkColors{0x46fe, 0xfe0a, 0xfb47, 0x0883, 0xffff, 0xef5d, 0x31c7};
  static constexpr Colors lightColors{0x03d5, 0x9aa3, 0xa9a5, 0xffff, 0x1126, 0x3a29, 0xce99};
  // Full and partial composites share an eight-row buffer. All origins and
  // widths are even for QSPI OLEDs.
  uint16_t strip[StripRows * Width];
  Edge edges[2];
  EdgeView lastEdges[2];
  DialView lastDial;
  Modal modal = Modal::Hidden;
  Badge badge = Badge::None;
  bool force = false, targetPlaying = false;
  uint8_t paintedQuarter = 0;
  uint32_t remaining = 3000, paintedAt = 0, badgeAt = 0, errorAt = 0;

  static unsigned index(FeedbackKey key) { return key == FeedbackKey::Boot ? 0 : 1; }

  EdgeView edgeView(unsigned i, uint32_t now) {
    EdgeView result;
    Edge &edge = edges[i];
    if (edge.active) {
      const uint32_t age = now-edge.at;
      if (edge.held) {
        result.intensity = 245;
        result.length = 13 + int(std::min(age, uint32_t(144)))/8;
      } else if (age < 352) {
        result.intensity = 245 - int(age) * 244 / 352;
        result.length = 31 - int(age) / 14;
      } else {
        edge.active = false;
      }
    }
    if (i == 0 && badge != Badge::None) {
      result.icon = badge;
      result.iconAlpha = std::min(255, int(1000-(now-badgeAt)) * 255 / 250);
    }
    return result;
  }

  static uint16_t mix(uint16_t from, uint16_t to, int alpha) {
    const int inv = 255-alpha;
    const int r = ((from>>11)*inv + (to>>11)*alpha + 127)/255;
    const int g = (((from>>5)&63)*inv + ((to>>5)&63)*alpha + 127)/255;
    const int b = ((from&31)*inv + (to&31)*alpha + 127)/255;
    return uint16_t((r<<11) | (g<<5) | b);
  }

  static uint16_t edgePixel(int x, int dy, uint8_t quarter, uint16_t base,
                            unsigned i, const EdgeView &v, const Colors &colors) {
    const uint16_t accent = i == 0 ? colors.aqua : colors.amber;
    const int inset = Width-1-x;
    if (v.intensity && inset < 13) {
      const int end = v.length - distance(dy);
      if (end >= 0) {
        const int strength = inset < 4 ? 255 : (13-inset)*13;
        base = mix(base, inset < 2 ? colors.ink : accent,
                   strength * v.intensity / 255 * std::min(5, end+1) / 5);
      }
    }
    if (!v.iconAlpha) return base;
    const int dx = x - (Width-30), d = dx*dx + dy*dy;
    if (d > 17*17) return base;
    uint16_t icon = d > 15*15 ? accent : colors.surface;
    const Point p = logicalPoint({x,dy+96},quarter);
    const Point c = logicalPoint({Width-30,96},quarter);
    const int ix = p.x-c.x, iy = p.y-c.y;
    const bool marked = v.icon == Badge::Playing
        ? ix >= -4 && ix <= 7 && distance(iy)*3 <= (7-ix)*2
        : distance(iy) <= 7 && distance(ix) >= 2 && distance(ix) <= 5;
    if (marked) icon = colors.ink;
    return mix(base, icon, v.iconAlpha);
  }

  static bool glyph(const captions::Mask &m, int x, int y, int cy) {
    x += m.width/2;
    y += m.height/2-cy;
    return x >= 0 && x < m.width && y >= 0 && y < m.height &&
           (m.bits[y*((m.width+7)/8) + x/8] & (0x80u >> (x%8)));
  }

  static uint16_t dialPixel(int x, int y, uint16_t base, const DialView &v, int vx, int vy, const Colors &colors) {
    if (v.mode == Modal::Hidden) return base;
    const int r2 = x*x + y*y;
    const bool error = v.mode == Modal::Error;
    const int radius = error ? 75 : 103;
    if (r2 > radius*radius) return base;
    const uint16_t accent = isBoot(v.mode) ? colors.aqua : (error || v.seconds <= 1 ? colors.hot : colors.amber);
    if (r2 > (radius-2)*(radius-2)) return mix(base, colors.surface, 130);
    if (r2 >= (radius-10)*(radius-10) && r2 <= (radius-3)*(radius-3)) {
      // Clockwise from twelve o'clock. Use the cross product against the
      // moving hand so evaluating a pixel requires no trigonometry.
      const bool beforeHand = x*vy - y*vx >= 0;
      const bool filled = (v.step > 0 && v.step <= 50 && x >= 0 && beforeHand) ||
                          (v.step > 50 && (x >= 0 || beforeHand));
      return error || filled ? accent : colors.track;
    }
    if (error) {
      if (glyph(captions::PowerError, x, y, 25)) return colors.muted;
      if (distance(x) < 3 && ((y >= -31 && y < -6) || (y > -2 && y < 4))) return accent;
    } else if (v.mode == Modal::BootDone) {
      if (glyph(v.playing ? captions::RotationStarted : captions::RotationPaused, x, y, 0)) return colors.aqua;
    } else if (v.mode == Modal::BootCountdown) {
      if (glyph(v.seconds > 1 ? captions::InTwoSeconds : captions::InOneSecond, x, y, -39)) return colors.ink;
      if (glyph(v.playing ? captions::StartRotation : captions::PauseRotation, x, y, 0)) return colors.aqua;
      if (glyph(captions::ReleaseCancel, x, y, 39)) return colors.muted;
    } else if (v.seconds == 0) {
      if (glyph(captions::ShuttingDown, x, y, 0)) return colors.hot;
    } else if (v.mode == Modal::MouseReturnPending) {
      if (glyph(captions::HoldForReturn, x, y, -18)) return colors.ink;
      if (glyph(captions::ReleaseReturn, x, y, 21)) return colors.muted;
    } else if (v.mode == Modal::MouseReturnReady) {
      if (glyph(captions::ReleaseReturn, x, y, -39)) return colors.aqua;
      if (glyph(captions::KeepHolding, x, y, -6)) return colors.muted;
      const auto &shutdown = v.seconds >= 3 ? captions::ShutdownInThree :
                             v.seconds == 2 ? captions::ShutdownInTwo : captions::ShutdownInOne;
      if (glyph(shutdown, x, y, 24)) return v.seconds <= 1 ? colors.hot : colors.ink;
    } else {
      const captions::Mask &headline = v.seconds == 3 ? captions::ShutdownInThree :
                                       v.seconds == 2 ? captions::ShutdownInTwo : captions::ShutdownInOne;
      if (glyph(headline, x, y, -13)) return v.seconds == 1 ? colors.hot : colors.ink;
      if (glyph(captions::ReleaseCancel, x, y, 27)) return colors.muted;
    }
    return mix(base, colors.surface, 242);
  }

  template <typename Display, typename Pixel>
  void region(Display &screen, const uint16_t *base, int x0, int y0,
              int w, int h, Pixel pixel) {
    for (int row = 0; row < h; row += StripRows) {
      const int rows = std::min(StripRows, h-row);
      for (int y = 0; y < rows; ++y) {
        const int py = y0 + row + y;
        const uint16_t *src = base + py*Width + x0;
        for (int x = 0; x < w; ++x) strip[y*w+x] = pixel(x0+x, py, src[x]);
      }
      screen.draw16bitRGBBitmap(x0, y0+row, strip, w, rows);
    }
  }
};
}
