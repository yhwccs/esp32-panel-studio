#ifdef NDEBUG
#undef NDEBUG  // Keep pixel assertions active in optimized host/WASI builds.
#endif
#include "../DeskPanel/KeyFeedback.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdio>

using namespace panel;

struct TestDisplay {
  std::array<uint16_t, Pixels> pixels{};
  size_t sent = 0;
  void draw16bitRGBBitmap(int x, int y, uint16_t *buf, int w, int h) {
    assert(x >= 0 && x+w <= Width && y >= 0 && y+h <= Height);
    assert(x%2 == 0 && w%2 == 0);
    for (int i = 0; i < h; ++i) std::copy_n(buf+i*w, w, pixels.begin() + (y+i)*Width+x);
    sent += w*h;
  }
  uint16_t logical(int q, int dx, int dy) const {
    const int w = q%2 ? Height : Width, h = q%2 ? Width : Height;
    return pixels[physicalIndex(w/2+dx, h/2+dy, q)];
  }
};

// Record the payload of every panel write. Sampling only the final framebuffer
// misses a bare background painted over a still-visible prompt and repaired later.
struct DisplayTrace {
  const std::array<uint16_t, Pixels> *expected;
  std::array<uint8_t, Pixels> writes{};
  size_t transmitted = 0, wrongPixels = 0;
  void draw16bitRGBBitmap(int x, int y, uint16_t *buf, int w, int h) {
    assert(x >= 0 && x+w <= Width && y >= 0 && y+h <= Height && x%2 == 0 && w%2 == 0);
    for (int row = 0; row < h; ++row) for (int col = 0; col < w; ++col) {
      const size_t pos = (y+row)*Width+x+col;
      ++writes[pos];
      ++transmitted;
      if (buf[row*w+col] != (*expected)[pos]) ++wrongPixels;
    }
  }
};

void checkFullTransfer(KeyFeedback &feedback, std::array<uint16_t,Pixels> &base,
                       int q, uint32_t now, bool power, bool visible) {
  static TestDisplay finalImage;
  static DisplayTrace bus;
  static std::array<uint16_t,Pixels> sourceCopy;
  sourceCopy = base;
  finalImage.pixels = base;
  KeyFeedback reference = feedback;
  assert(reference.paint(finalImage,base.data(),q,now,true) == power);
  bus.expected = &finalImage.pixels;
  if (visible) {
    // Negative control: the first transfer in the old base-then-overlay path.
    bus.wrongPixels = 0;
    bus.draw16bitRGBBitmap(0,0,base.data(),Width,Height);
    assert(bus.wrongPixels > 0);
  }
  bus.writes.fill(0);
  bus.transmitted = bus.wrongPixels = 0;
  assert(feedback.paint(bus,base.data(),q,now,true) == power);
  assert(bus.wrongPixels == 0 && bus.transmitted == Pixels);
  assert(std::all_of(bus.writes.begin(),bus.writes.end(),[](uint8_t n){return n == 1;}));
  assert(base == sourceCopy);
}

void checkRefreshDuringFeedback() {
  static std::array<uint16_t,Pixels> background;
  for (int q=0; q<4; ++q) {
    KeyFeedback feedback;
    background.fill(0x07e0);
    feedback.press(FeedbackKey::Boot, 200);
    checkFullTransfer(feedback,background,q,210,false,true);
    feedback.bootCountdown(true,1600);
    checkFullTransfer(feedback,background,q,600,false,true);
    for (size_t i=0; i<Pixels; ++i) background[i] = (i%7 ? 0xf81f : 0xffff);
    checkFullTransfer(feedback,background,q,601,false,true);
    feedback.clearBootCountdown();
    checkFullTransfer(feedback,background,q,602,false,true); // Only the held edge remains.
    feedback.bootToggle(false,2200);
    checkFullTransfer(feedback,background,q,2200,false,true);
    feedback.release(FeedbackKey::Boot,2201);
    feedback.press(FeedbackKey::Power,2210);
    feedback.powerCountdown(2600);
    checkFullTransfer(feedback,background,q,2210,true,true);
    background.fill(0xffe0);
    checkFullTransfer(feedback,background,q,2211,true,true);
    feedback.powerCountdown(0);
    checkFullTransfer(feedback,background,q,4810,true,true);
    feedback.clearPower();
    feedback.release(FeedbackKey::Power,4811);
    checkFullTransfer(feedback,background,q,4811,false,true);
    checkFullTransfer(feedback,background,q,5250,false,false);
  }
}

// Compare every foreground and background pixel in the caption bounds, so a
// missing suffix, clipped stroke or stale digit fails on any rotation.
void checkCaption(const TestDisplay &display, int q, const captions::Mask &mask,
                  int centerY, uint16_t ink) {
  for (int row = 0; row < mask.height; ++row) for (int col = 0; col < mask.width; ++col) {
    const bool set = mask.bits[row*((mask.width+7)/8)+col/8] & (0x80 >> (col%8));
    const uint16_t actual = display.logical(q, col-mask.width/2, centerY+row-mask.height/2);
    if ((actual == ink) != set) {
      fprintf(stderr, "caption at y=%d, rotation=%d, pixel=(%d,%d), got %04x, ink %04x, expected bit %d\n",
              centerY, q, col-mask.width/2, centerY+row-mask.height/2, actual, ink, set);
      assert(false);
    }
  }
}

int main(int argc, char **argv) {
  checkRefreshDuringFeedback();
  static std::array<uint16_t, Pixels> background, original, prior;
  background.fill(0x29aa);
  original = background;
  static TestDisplay display;
  display.pixels = background;
  KeyFeedback feedback;
  // Exercise unsigned time rollover during the key release and icon transition.
  uint32_t now = UINT32_MAX-75;
  feedback.press(FeedbackKey::Boot, now);
  feedback.paint(display, background.data(), 0, now, false);
  assert(display.pixels[96*Width+Width-2] != original[0]);
  assert(display.pixels[362*Width+Width-2] == original[0]);
  assert(display.sent < Pixels/20);
  feedback.release(FeedbackKey::Boot, now += 120);
  feedback.bootToggle(true, now);
  feedback.paint(display, background.data(), 0, now, false);
  prior = display.pixels;
  feedback.bootToggle(false, now);
  feedback.paint(display, background.data(), 0, now, false);
  assert(prior[96*Width+Width-30] != display.pixels[96*Width+Width-30]);
  feedback.press(FeedbackKey::Power, now);
  feedback.paint(display, background.data(), 0, now, false);
  assert(display.pixels[362*Width+Width-2] != original[0]);
  feedback.release(FeedbackKey::Power, now);
  feedback.paint(display, background.data(), 0, now+1200, false);
  assert(display.pixels == original && background == original);
  display.sent = 0;
  feedback.paint(display, background.data(), 0, now+1350, false);
  assert(display.sent == 0);

  // Rotating the page rotates every digit, ring sector and caption together.
  FILE *sequence = argc >= 3 ? fopen(argv[2], "wb") : nullptr;
  assert(argc < 3 || sequence);
  auto capture = [&](int q) {
    if (!q && sequence) assert(fwrite(display.pixels.data(), sizeof(uint16_t), Pixels, sequence) == Pixels);
  };
  static std::array<uint16_t,207*207> reference{};
  for (int q = 0; q < 4; ++q) {
    now += 3000;
    feedback.powerCountdown(3000);
    assert(!feedback.paint(display, nullptr, q, now, false));
    assert(feedback.paint(display, background.data(), q, now, false));
    checkCaption(display, q, captions::ShutdownInThree, -13, 0xffff);
    checkCaption(display, q, captions::ReleaseCancel, 27, 0xef5d);
    capture(q);
    prior = display.pixels;
    feedback.powerCountdown(2000);
    assert(feedback.paint(display, background.data(), q, now+1000, false));
    assert(display.pixels != prior);
    checkCaption(display, q, captions::ShutdownInTwo, -13, 0xffff);
    checkCaption(display, q, captions::ReleaseCancel, 27, 0xef5d);
    capture(q);
    // At one-third progress the upper-right ring is filled; the bottom is empty.
    assert(display.logical(q,68,-68) != display.logical(q,0,97));
    feedback.powerCountdown(750);
    feedback.paint(display, background.data(), q, now+2250, false);
    assert(display.logical(q,0,97) == 0xfb47);
    checkCaption(display, q, captions::ShutdownInOne, -13, 0xfb47);
    checkCaption(display, q, captions::ReleaseCancel, 27, 0xef5d);
    capture(q);
    for (int dy = -103; dy <= 103; ++dy) for (int dx = -103; dx <= 103; ++dx) {
      auto &pixel = reference[(dy+103)*207+dx+103];
      if (!q) pixel = display.logical(q,dx,dy);
      else assert(pixel == display.logical(q,dx,dy));
    }
    if (!q && argc >= 2) {
      FILE *file = fopen(argv[1], "wb");
      assert(file);
      assert(fwrite(display.pixels.data(), sizeof(uint16_t), Pixels, file) == Pixels);
      fclose(file);
    }
    // An incoming full frame includes the overlay inside the throttle interval.
    std::fill(background.begin(),background.end(),uint16_t(0x7b88));
    feedback.paint(display, background.data(), q, now+2251, true);
    assert(display.logical(q,0,97) == 0xfb47);
    assert(display.logical(q,-66,-71) != 0xfb47);
    feedback.powerCountdown(0);
    assert(feedback.paint(display, background.data(), q, now+2261, false));
    assert(display.logical(q,-66,-71) == 0xfb47);
    checkCaption(display, q, captions::ShuttingDown, 0, 0xfb47);
    for (int y = 18; y <= 37; ++y) for (int x = -39; x <= 39; ++x)
      assert(display.logical(q,x,y) != 0xef5d);
    capture(q);
    feedback.clearPower();
    assert(!feedback.paint(display, background.data(), q, now+2262, false));
    assert(display.pixels == background);
    background = original;
    display.pixels = original;
  }
  if (sequence) fclose(sequence);
  for (int q=0; q<4; ++q) {
    now += 6000;
    feedback.mousePowerCountdown(400);
    assert(feedback.paint(display, background.data(), q, now+400, false));
    checkCaption(display, q, captions::HoldForReturn, -18, 0xffff);
    feedback.mousePowerCountdown(2000);
    assert(feedback.paint(display, background.data(), q, now+2000, false));
    checkCaption(display, q, captions::HoldForReturn, -18, 0xffff);
    feedback.mousePowerCountdown(2001);
    assert(feedback.paint(display, background.data(), q, now+2001, false));
    checkCaption(display, q, captions::ReleaseReturn, -39, 0x46fe);
    checkCaption(display, q, captions::KeepHolding, -6, 0xef5d);
    checkCaption(display, q, captions::ShutdownInThree, 24, 0xffff);
    feedback.mousePowerCountdown(5000);
    assert(feedback.paint(display, background.data(), q, now+5000, false));
    checkCaption(display, q, captions::ShutdownInOne, 24, 0xfb47);
    feedback.mousePowerCountdown(5001);
    assert(feedback.paint(display, background.data(), q, now+5001, false));
    checkCaption(display, q, captions::ShuttingDown, 0, 0xfb47);
    feedback.clearPower();
    assert(!feedback.paint(display, background.data(), q, now+5002, false));
    assert(display.pixels == original);
  }
  feedback.powerError(now);
  feedback.paint(display, background.data(), 0, now, false);
  assert(display.pixels != original);
  feedback.paint(display, background.data(), 0, now+1700, false);
  assert(display.pixels == original);

  FILE *bootFrames = argc >= 4 ? fopen(argv[3], "wb") : nullptr;
  assert(argc < 4 || bootFrames);
  for (bool playing : {true, false}) for (int q = 0; q < 4; ++q) {
    now += 4000;
    feedback.press(FeedbackKey::Boot, now);
    feedback.bootCountdown(playing, 1601);
    assert(!feedback.paint(display, background.data(), q, now+399, false));
    assert(display.logical(q,0,0) == original[0]);
    feedback.bootCountdown(playing, 1600);
    assert(!feedback.paint(display, background.data(), q, now+400, false));
    checkCaption(display, q, captions::InTwoSeconds, -39, 0xffff);
    checkCaption(display, q, playing ? captions::StartRotation : captions::PauseRotation, 0, 0x46fe);
    checkCaption(display, q, captions::ReleaseCancel, 39, 0xef5d);
    assert(display.logical(q,49,-84) == 0x46fe);
    assert(display.logical(q,97,0) == 0x31c7);
    auto captureBoot = [&]() {
      if (!q && bootFrames)
        assert(fwrite(display.pixels.data(), sizeof(uint16_t), Pixels, bootFrames) == Pixels);
    };
    captureBoot();
    feedback.bootCountdown(playing, 700);
    assert(!feedback.paint(display, background.data(), q, now+1300, false));
    checkCaption(display, q, captions::InOneSecond, -39, 0xffff);
    checkCaption(display, q, playing ? captions::StartRotation : captions::PauseRotation, 0, 0x46fe);
    captureBoot();
    // Redraw and cancel between two scheduled animation ticks.
    assert(!feedback.paint(display, background.data(), q, now+1301, true));
    assert(display.logical(q,0,97) == 0x46fe);
    feedback.clearBootCountdown();
    assert(!feedback.paint(display, background.data(), q, now+1302, false));
    assert(display.logical(q,0,97) == original[0]);
    feedback.bootCountdown(playing, 10);
    assert(!feedback.paint(display, background.data(), q, now+1990, false));
    feedback.bootToggle(playing, now+2000);
    feedback.clearBootCountdown();
    assert(!feedback.paint(display, background.data(), q, now+2000, false));
    checkCaption(display, q, playing ? captions::RotationStarted : captions::RotationPaused, 0, 0x46fe);
    assert(display.logical(q,-68,-68) == 0x46fe);
    for (int y=29; y<=48; ++y) for (int x=-39; x<=39; ++x)
      assert(display.logical(q,x,y) != 0xef5d);
    captureBoot();
    feedback.release(FeedbackKey::Boot, now+2005);
    assert(!feedback.paint(display, background.data(), q, now+3000, false));
    assert(display.pixels == original);
  }
  if (bootFrames) fclose(bootFrames);

  feedback.bootToggle(true, now);
  feedback.paint(display, background.data(), 0, now, false);
  feedback.press(FeedbackKey::Boot, now+8);
  feedback.paint(display, background.data(), 0, now+8, false);
  assert(display.logical(0,0,97) == original[0]);
  feedback.bootCountdown(false, 600);
  feedback.powerCountdown(2700);
  feedback.bootCountdown(true, 400);
  feedback.bootToggle(false, now+9);
  feedback.clearBootCountdown();
  assert(feedback.paint(display, background.data(), 0, now+9, false));
  checkCaption(display, 0, captions::ShutdownInThree, -13, 0xffff);
  feedback.clearPower();
  assert(!feedback.paint(display, background.data(), 0, now+10, false));
  assert(display.logical(0,0,97) == original[0]);
  // BOOT is still physically held. Its edge remains part of the glass after
  // the power modal closes, so the scene stays in pixel-calibration mode.
  assert(feedback.paintedOverlay());
  feedback.release(FeedbackKey::Boot, now+11);
  now += 1100;
  feedback.paint(display, background.data(), 0, now, false);
  assert(!feedback.paintedOverlay() && display.pixels == original);
  for (int q=0; q<4; ++q) {
    feedback.powerCountdown(2500);
    assert(feedback.paint(display, background.data(), q, now+100, true, true));
    assert(feedback.paintedOverlay());
    checkCaption(display, q, captions::ShutdownInThree, -13, 0x1126);
    checkCaption(display, q, captions::ReleaseCancel, 27, 0x3a29);
    feedback.clearPower();
    assert(!feedback.paint(display, background.data(), q, now+150, false, true));
    assert(!feedback.paintedOverlay() && display.pixels == original);
  }
}
