#include "../DeskPanel/SideButtons.h"
#include <cassert>
#include <initializer_list>

using namespace panel;

struct Samples {
  SideButtons keys;
  uint32_t origin = 0;

  constexpr void at(uint32_t offset, bool boot = false, bool power = false,
          BootEvent b = BootEvent::None, PowerEvent p = PowerEvent::None, bool valid = true) {
    ButtonEvents events = keys.poll(origin + offset, boot, valid, power);
    assert(events.boot == b);
    assert(events.power == p);
  }
  constexpr void arm() { at(0); at(30); }
  constexpr void startBootRing() {
    at(100, true); at(130, true); at(300, true); at(499, true);
    at(500, true, false, BootEvent::StartRing);
    assert(keys.bootCountdownActive() && keys.bootCountdownElapsed(origin+500) == 400);
    assert(!keys.countdownActive());
  }
  constexpr void startRing() {
    at(100, false, true);
    at(130, false, true);
    assert(keys.powerDown());
    at(350, false, true);
    at(499, false, true);
    at(500, false, true, BootEvent::None, PowerEvent::StartCountdown);
    assert(keys.countdownActive());
  }
};

constexpr void bootPresses() {
  Samples s;
  s.at(0, true);          // Held across reset.
  s.at(1200, true);
  assert(!s.keys.bootDown());
  s.at(1220); s.at(1250);
  s.at(1300, true); s.at(1305); s.at(1310, true); s.at(1340, true);
  assert(s.keys.bootDown());
  s.at(1450); s.at(1460, true); s.at(1470);
  s.at(1500, false, false, BootEvent::Short);
  assert(!s.keys.bootDown());
}

constexpr void bootHold(uint32_t origin) {
  Samples s;
  s.origin = origin;
  s.arm(); s.startBootRing();
  assert(s.keys.bootCountdownElapsed(origin+99) == 0);  // Older queued time.
  for (uint32_t t = 600; t <= 2000; t += 100) s.at(t, true);
  s.at(2099, true);
  assert(s.keys.bootCountdownElapsed(origin+2099) == 1999);
  // Two seconds from the physical press. No paint or UI service timestamp involved.
  s.at(2100, true, false, BootEvent::Toggle);
  assert(!s.keys.bootCountdownActive() && s.keys.bootCountdownElapsed(origin+2100) == 2000);
  for (uint32_t t = 2200; t < 3000; t += 100) s.at(t, true);
  s.at(3000); s.at(3005, true); s.at(3010); s.at(3040);
  assert(!s.keys.bootDown() && s.keys.bootCountdownElapsed(origin+3040) == 0);
  s.at(3100, true); s.at(3130, true); s.at(3220);
  s.at(3250, false, false, BootEvent::Short);
}

constexpr void bootReleaseBoundaries() {
  for (uint32_t release : {499u, 500u, 501u}) {
    Samples s;
    s.arm(); s.at(100, true); s.at(130, true); s.at(320, true); s.at(498, true);
    s.at(release);  // First sample at/after 400 ms may already show release.
    s.at(release+30, false, false, release < 500 ? BootEvent::Short : BootEvent::None);
  }
  for (uint32_t release : {510u, 2099u, 2100u, 2101u}) {
    Samples s;
    s.arm(); s.startBootRing();
    for (uint32_t t = 600; t < release && t < 2100; t += 100) s.at(t, true);
    s.at(release, false, false, BootEvent::CancelRing);
    assert(!s.keys.bootCountdownActive());
    // Contact bounce close to the deadline must not revive the hold.
    s.at(release+4, true); s.at(release+8); s.at(release+38);
    assert(!s.keys.bootDown());
  }
  Samples bounce;
  bounce.arm(); bounce.at(100, true); bounce.at(119); bounce.at(125, true);
  bounce.at(155, true); bounce.at(320, true); bounce.at(510, true);
  bounce.at(525, true, false, BootEvent::StartRing); // Count from the settled press at 125.

  Samples interrupted;
  interrupted.arm(); interrupted.at(100, true); interrupted.at(130, true);
  interrupted.at(330, true); interrupted.at(490); interrupted.at(501, true);
  interrupted.at(690, true); interrupted.at(900, true);
  interrupted.at(901, true, false, BootEvent::StartRing);
  for (uint32_t t = 1000; t <= 2500; t += 100) interrupted.at(t, true);
  interrupted.at(2501, true, false, BootEvent::Toggle);
}

constexpr void bootInterruptions() {
  for (int interruption = 0; interruption < 3; ++interruption) {
    Samples s;
    s.arm(); s.startBootRing();
    if (interruption == 0) {
      s.at(751, true, false, BootEvent::CancelRing);    // Gap while held.
    } else if (interruption == 1) {
      s.at(520, true, true, BootEvent::CancelRing);     // Chord while ring visible.
      s.at(650, true, true); s.at(751, true);
    } else {
      s.keys = {};                                     // Queue overflow resets the inputs.
      s.at(751, true);
    }
    assert(!s.keys.bootCountdownActive() && !s.keys.bootDown());
    for (uint32_t t = 850; t <= 3200; t += 100) s.at(t, true);
    s.at(3250); s.at(3280);
    s.at(3300, true); s.at(3330, true); s.at(3400);
    s.at(3430, false, false, BootEvent::Short);
  }
  Samples s;
  s.arm(); s.startBootRing();
  for (uint32_t t = 600; t <= 2000; t += 100) s.at(t, true);
  s.at(2100, true, true, BootEvent::CancelRing);        // Chord wins at the exact deadline.
  s.at(2150, false, true); s.at(2300, false, true); s.at(2350); s.at(2380);
  assert(!s.keys.countdownActive());
}

constexpr void shortAndBootHeldPower() {
  Samples s;
  s.at(0, false, true); s.at(100, false, true); s.at(1500, false, true);
  assert(!s.keys.powerDown());
  s.at(1600); s.at(1630);
  s.at(1700, false, true); s.at(1710); // switch bounce
  s.at(1720, false, true); s.at(1750, false, true);
  s.at(1850); s.at(1880, false, false, BootEvent::None, PowerEvent::Short);
  assert(!s.keys.powerDown());
}

constexpr void visibleCountdown(uint32_t origin) {
  Samples s;
  s.origin = origin;
  s.arm(); s.startRing();
  for (uint32_t t = 600; t <= 4500; t += 100) s.at(t, false, true);
  assert(s.keys.countdownElapsed(origin + 4500) == 0);  // No first frame yet.
  s.keys.countdownPainted(origin + 4600);
  s.at(4560, false, true);                             // Sample was already queued.
  assert(s.keys.countdownElapsed(origin + 4560) == 0);
  s.keys.countdownPainted(origin + 4800);               // Repainting never restarts time.
  for (uint32_t t = 4600; t < 7600; t += 100) s.at(t, false, true);
  s.at(7599, false, true);
  assert(s.keys.countdownElapsed(origin + 7599) == 2999);
  s.at(7600, false, true, BootEvent::None, PowerEvent::Confirm);
  assert(!s.keys.countdownActive());
  s.at(7700, false, true); s.at(7750); s.at(7780);
}

constexpr void releaseCancelsAtDeadline() {
  Samples s;
  s.arm(); s.startRing(); s.keys.countdownPainted(500);
  for (uint32_t t = 600; t < 3500; t += 100) s.at(t, false, true);
  s.at(3500, false, false, BootEvent::None, PowerEvent::CancelCountdown);
  s.at(3505, false, true); s.at(3510); s.at(3540);   // No short on release.
  s.at(3600, false, true); s.at(3630, false, true);
  s.at(3700); s.at(3730, false, false, BootEvent::None, PowerEvent::Short);

  Samples beforePaint;
  beforePaint.arm(); beforePaint.startRing();
  beforePaint.at(520, false, false, BootEvent::None, PowerEvent::CancelCountdown);
  beforePaint.keys.countdownPainted(550);
  assert(!beforePaint.keys.countdownActive());
}

constexpr void sampleFailures() {
  Samples s;
  s.at(0, false, false, BootEvent::None, PowerEvent::None, false);
  s.at(20, false, true); s.at(50, false, true); s.at(250, false, true);
  assert(!s.keys.powerDown());
  s.at(300); s.at(330);
  s.at(400, false, true); s.at(430, false, true);
  s.at(500); s.at(530, false, false, BootEvent::None, PowerEvent::Short);

  for (bool valid : {false, true}) {
    Samples failure;
    failure.arm(); failure.startRing(); failure.keys.countdownPainted(500);
    const uint32_t t = valid ? 751 : 510;    // Lost samples or a failed read.
    failure.at(t, false, true, BootEvent::None, PowerEvent::CancelCountdown, valid);
    assert(!failure.keys.countdownActive() && !failure.keys.powerDown());
    for (uint32_t i = 10; i <= 4000; i += 10) failure.at(t+i, false, true);
    failure.at(t+4010); failure.at(t+4040);
    failure.at(t+4100, false, true); failure.at(t+4130, false, true);
    failure.at(t+4200); failure.at(t+4230, false, false, BootEvent::None, PowerEvent::Short);
  }
  Samples offline;
  for (uint32_t t = 0; t <= 2300; t += 10) {
    const bool boot = t >= 100 && t < 2200;
    const auto event = t == 500 ? BootEvent::StartRing : t == 2100 ? BootEvent::Toggle : BootEvent::None;
    offline.at(t, boot, false, event, PowerEvent::None, false);
  }
}

constexpr void chordCancels() {
  Samples s;
  s.arm(); s.startRing(); s.keys.countdownPainted(510);
  s.at(600, true, true, BootEvent::None, PowerEvent::CancelCountdown);
  assert(!s.keys.countdownActive() && !s.keys.bootDown() && !s.keys.powerDown());
  s.at(700, true, true); s.at(800, true); s.at(1600, true);
  s.at(1650); s.at(1680);
  s.at(1700, true); s.at(1730, true); s.at(1780); s.at(1810, false, false, BootEvent::Short);
}

constexpr bool allChecks() {
  bootPresses(); bootReleaseBoundaries(); bootInterruptions();
  bootHold(0); bootHold(UINT32_MAX - 1350); bootHold(UINT32_MAX - 200);
  shortAndBootHeldPower();
  visibleCountdown(0); visibleCountdown(UINT32_MAX - 4650); visibleCountdown(UINT32_MAX - 200);
  releaseCancelsAtDeadline(); sampleFailures(); chordCancels();
  return true;
}
static_assert(allChecks());
int main() { return allChecks() ? 0 : 1; }
