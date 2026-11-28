#include "../DeskPanel/PageSlide.h"
#include <algorithm>
#include <array>
#include <cassert>

using namespace panel;

constexpr bool queuedInputs() {
  ContactEpoch finger;
  assert(finger.report(4, 0, 3, false) == 4 && !finger.down);
  assert(finger.report(4, 1, 0, false) == 4 && finger.down);
  // Layout or prompt changes before the UI reads the buffered contact reports.
  assert(finger.report(5, 1, 2, false) == 4);
  assert(finger.report(5, 0, 3, true) == 4 && finger.down);
  assert(finger.report(6, 2, 2, false) == 4 && finger.down);
  assert(finger.report(6, 1, 2, false) == 4);
  assert(finger.report(6, 1, 1, false) == 4 && !finger.down);
  assert(finger.report(6, 1, 0, false) == 6);
  assert(finger.report(7, 0, 0, false) == 6 && !finger.down);
  assert(finger.report(7, 1, 0, false) == 7);

  PageTurnQueue turns;
  for (int i = 0; i < 8; ++i) turns.push(i % 2 ? 1 : -1);
  turns.push(-1);  // Full queue preserves the eight existing requests.
  assert(turns.pop() == -1);
  turns.push(-1);
  for (int i = 1; i < 9; ++i) assert(turns.pop() == (i % 2 ? 1 : -1));
  assert(turns.empty() && turns.pop() == 0);
  turns.push(1); turns.clear(); turns.push(-1);
  assert(turns.pop() == -1 && turns.empty());
  return true;
}
static_assert(queuedInputs());

constexpr bool releaseDecisions() {
  assert(!horizontalPageGesture(-7, 0) && !horizontalPageGesture(50, 51));
  assert(horizontalPageGesture(-8, 0) && horizontalPageGesture(17, 3));
  for (const int direction : {-1, 1}) for (const int width : {int(Width), int(Height)}) {
    PageSlide slide;
    auto drag = [&](int amount, uint32_t at) { slide.drag(-direction * amount, at); };
    slide.begin(3, direction, width, 100);
    drag(width / 2 + 40, 450);
    assert(slide.motion.phase == DrawerPhase::Dragging && slide.motion.position == width / 2 + 40);
    assert(slide.commitOnRelease(600));
    // Still beyond half, but returning from the peak or pausing after reversing cancels.
    drag(width / 2 + 20, 610);
    drag(width / 2 + 22, 616);  // lift noise
    assert(!slide.commitOnRelease(616) && !slide.commitOnRelease(800));
    // A fresh, deliberate push toward the next page can change the decision again.
    drag(width / 2 + 48, 850);
    assert(slide.commitOnRelease(950));
    drag(0, 985);
    assert(!slide.commitOnRelease(985) && slide.motion.position == 0);
    slide.begin(3, direction, width, 100);
    drag(35, 131);
    assert(slide.commitOnRelease(131) && !slide.commitOnRelease(222));
    slide.begin(3, direction, width, UINT32_MAX - 15);
    drag(25, 8);
    assert(slide.commitOnRelease(8));
    slide.motion.settle(width, width, 10);
    slide.motion.advance(55);
    assert(slide.motion.position > 25 && slide.motion.position < width);
    slide.motion.advance(260);
    assert(slide.motion.phase == DrawerPhase::Idle && slide.motion.position == width);
    slide.begin(0, direction, width, 20);
    drag(26, 300);
    assert(!slide.commitOnRelease(300));
    slide.motion.settle(0, width, 310);
    slide.motion.advance(340);
    assert(slide.motion.position > 0 && slide.motion.position < 26);
    slide.motion.advance(540);
    assert(!slide.motion.position);
  }
  assert(nextReadyPage(0, 8, 0x85, -1) == 7 && nextReadyPage(7, 8, 0x85, 1) == 0);
  assert(nextReadyPage(5, 8, 0x20, 1) == 5);
  return true;
}
static_assert(releaseDecisions());

static std::array<uint16_t, Pixels> source, from, to, result;
constexpr uint16_t background = 0xba85;

void orientationPixels(uint8_t quarter, bool landscape) {
  const int w = quarter % 2 ? Height : Width, h = quarter % 2 ? Width : Height;
  const int sw = landscape ? Height : Width, sh = landscape ? Width : Height;
  const int dw = std::min(w, h * sw / sh), dh = std::min(h, w * sh / sw);
  orientPage(result.data(), source.data(), landscape, quarter, background);
  for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) {
    const int px = x - (w - dw) / 2, py = y - (h - dh) / 2;
    uint16_t expected = background;
    if (px >= 0 && px < dw && py >= 0 && py < dh)
      expected = source[(py * sh / dh) * sw + px * sw / dw];
    assert(result[physicalIndex(x, y, quarter)] == expected);
  }
}

void composedPixels(uint8_t quarter, int direction) {
  const int w = quarter % 2 ? Height : Width, h = quarter % 2 ? Width : Height;
  for (const int extent : {0, 1, 7, w / 2, w - 1, w}) {
    composePageSlide(result.data(), from.data(), to.data(), quarter, direction, extent);
    for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) {
      const int sx = x + direction * extent;
      const bool other = sx < 0 || sx >= w;
      const int sourceX = (sx + w) % w;
      assert(result[physicalIndex(x, y, quarter)] ==
             (other ? to : from)[physicalIndex(sourceX, y, quarter)]);
    }
  }
}

int main() {
  queuedInputs();
  releaseDecisions();
  for (size_t i = 0; i < Pixels; ++i) {
    source[i] = uint16_t(i * 7919 + i / Width * 31);
    from[i] = source[i] & 0x7fff;
    to[i] = from[i] | 0x8000;
  }
  for (uint8_t q = 0; q < 4; ++q) {
    orientationPixels(q, false);
    orientationPixels(q, true);
    composedPixels(q, 1);
    composedPixels(q, -1);
  }
}
