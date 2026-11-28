#pragma once
#include <stdint.h>

namespace panel {
// A falling IRQ (or an already asserted INT at startup) opens a short wake
// window. Some controllers initially NACK or report zero points while waking.
class TouchSampling {
public:
  explicit constexpr TouchSampling(bool interruptLow) : wakeReads(interruptLow ? 2 : 0) {}

  constexpr uint32_t waitMs() const { return tracking || wakeReads ? 5 : 10; }

  constexpr bool shouldRead(uint32_t irq) {
    if (irq != observedIrq) {
      observedIrq = irq;
      wakeReads = 2;
    }
    if (tracking) return true;
    if (!wakeReads) return false;
    --wakeReads;
    return true;
  }

  constexpr void received(uint32_t now, bool hasContact) {
    lastGood = now;
    if (tracking || hasContact) wakeReads = 0;
    tracking = hasContact;
  }

  // End UI tracking after an outage. Keep the physical epoch separately so
  // any finger still on the glass cannot acquire a new UI epoch on recovery.
  constexpr bool lostContact(uint32_t now) {
    if (!tracking || now - lastGood < 100) return false;
    tracking = false;
    wakeReads = 0;
    return true;
  }

private:
  uint32_t observedIrq = 0, lastGood = 0;
  uint8_t wakeReads;
  bool tracking = false;
};
}
