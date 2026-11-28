#include "../DeskPanel/TouchSampling.h"
#include "../DeskPanel/PanelNavigation.h"
#include <cassert>

using namespace panel;

constexpr bool verifySampling() {
  TouchSampling idle(false);
  for (int i = 0; i < 1000; ++i) assert(!idle.shouldRead(0));

  // A controller held low before the ISR was installed may need a second
  // read while waking. A stuck-low line never becomes a permanent poll.
  TouchSampling startup(true);
  assert(startup.shouldRead(0));
  assert(!startup.lostContact(10));
  assert(startup.shouldRead(0));
  startup.received(15, false);
  assert(!startup.shouldRead(0));

  assert(idle.shouldRead(1));
  idle.received(110, false);   // A valid, empty report at wake.
  assert(idle.shouldRead(1));
  ContactEpoch finger;
  assert(finger.report(2, 1, 0, false) == 2);
  idle.received(115, finger.down);
  assert(idle.waitMs() == 5);
  assert(idle.shouldRead(1) && !idle.lostContact(120));
  assert(idle.shouldRead(1));
  assert(finger.report(3, 1, 2, false) == 2);
  idle.received(125, finger.down);
  assert(idle.shouldRead(2));  // Lift IRQ, no queued retry after release.
  assert(finger.report(3, 0, 1, false) == 2);
  idle.received(130, finger.down);
  assert(!idle.shouldRead(2) && idle.waitMs() == 10);

  assert(idle.shouldRead(3));
  assert(finger.report(4, 2, 2, false) == 4);
  idle.received(UINT32_MAX - 40, finger.down);
  assert(idle.shouldRead(3) && !idle.lostContact(50));
  assert(idle.lostContact(59));
  assert(finger.report(5, 0, 3, true) == 4);
  assert(!idle.shouldRead(3));
  assert(idle.shouldRead(4));  // Controller recovers after a prolonged outage.
  assert(finger.report(5, 1, 2, false) == 4);
  idle.received(160, finger.down);
  assert(idle.shouldRead(4));
  assert(finger.report(5, 0, 1, false) == 4);
  idle.received(165, finger.down);
  assert(!idle.shouldRead(4));

  // Fresh IRQ with both reads failing. Wait for another real IRQ.
  assert(idle.shouldRead(5) && !idle.lostContact(170));
  assert(idle.shouldRead(5) && !idle.lostContact(175));
  assert(!idle.shouldRead(5));
  assert(idle.shouldRead(6));
  return true;
}
static_assert(verifySampling());
int main() { return 0; }
