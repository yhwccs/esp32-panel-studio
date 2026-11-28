#pragma once
#include <stdint.h>

namespace panel {
constexpr uint8_t BootButtonPin = 0;
enum class BootEvent { None, Short, StartRing, CancelRing, Toggle };
enum class PowerEvent { None, Short, StartCountdown, CancelCountdown, Confirm };
struct ButtonEvents {
  BootEvent boot = BootEvent::None;
  PowerEvent power = PowerEvent::None;
};

class DebouncedButton {
public:
  enum class Edge { None, Pressed, Released };
  constexpr Edge poll(uint32_t now, bool pressed) {
    if (!sampled || pressed != raw) {
      sampled = true;
      raw = pressed;
      changedAt = now;
    }
    // Both startup and a broken input stream require a stable release.
    if (!armed) {
      if (!raw && now - changedAt >= DebounceMs) armed = true;
      return Edge::None;
    }
    if (down != raw && now - changedAt >= DebounceMs) {
      down = raw;
      if (down) pressedAt = changedAt;
      return down ? Edge::Pressed : Edge::Released;
    }
    return Edge::None;
  }

  constexpr bool pressed() const { return armed && down; }
  constexpr bool hasContact() const { return raw || down; }
  constexpr uint32_t elapsed(uint32_t now) const {
    return age(now, pressedAt);
  }
  constexpr uint32_t uninterruptedHold(uint32_t now) const { return raw ? age(now, changedAt) : 0; }
  constexpr uint32_t releaseDuration() const { return changedAt - pressedAt; }

private:
  static constexpr uint32_t age(uint32_t now, uint32_t from) {
    const uint32_t ms = now - from;
    return ms >= 0x80000000u ? 0 : ms;
  }
  static constexpr uint32_t DebounceMs = 30;
  bool sampled = false, armed = false, raw = false, down = false;
  uint32_t changedAt = 0, pressedAt = 0;
};

class SideButtons {
public:
  static constexpr uint32_t BootRingMs = 400, BootHoldMs = 2000;
  static constexpr uint32_t PowerHoldMs = 400, CountdownMs = 3000;

  constexpr bool bootDown() const { return boot.pressed(); }
  constexpr bool powerDown() const { return power.pressed(); }
  constexpr bool bootCountdownActive() const { return bootStage == BootStage::Ring; }
  constexpr uint32_t bootCountdownElapsed(uint32_t now) const {
    if (!boot.pressed() || bootStage == BootStage::Cancelled) return 0;
    if (bootStage == BootStage::Toggled) return BootHoldMs;
    const uint32_t age = boot.uninterruptedHold(now);
    return age > BootHoldMs ? BootHoldMs : age;
  }
  constexpr bool countdownActive() const { return stage != Countdown::Idle; }

  // Call once the first countdown frame has actually been sent to the glass.
  constexpr void countdownPainted(uint32_t now) {
    if (stage != Countdown::AwaitPaint) return;
    visibleAt = now;
    stage = Countdown::Visible;
  }

  constexpr uint32_t countdownElapsed(uint32_t now) const {
    if (stage != Countdown::Visible) return 0;
    const uint32_t elapsed = now - visibleAt;
    // A queued GPIO sample may have been taken before the first frame was drawn.
    if (elapsed >= 0x80000000u) return 0;
    return elapsed > CountdownMs ? CountdownMs : elapsed;
  }

  constexpr ButtonEvents poll(uint32_t now, bool bootPressed, bool powerValid, bool powerPressed) {
    ButtonEvents events;
    const bool missedSamples = now - lastSample > MaxSampleGapMs;
    lastSample = now;
    // A chord is neutral and can cancel power-off. Require both keys up again.
    if (chord || (bootPressed && powerValid && powerPressed)) {
      chord = bootPressed || (powerValid && powerPressed);
      if (chord) {
        events.boot = cancelBoot();
        boot = {};
        power = {};
        powerHandled = false;
        events.power = cancelCountdown();
        return events;
      }
    }
    if (missedSamples && boot.hasContact()) {
      events.boot = cancelBoot();
      boot = {};
      boot.poll(now, bootPressed);
    } else events.boot = pollBoot(now, bootPressed);
    if (!powerValid || (missedSamples && power.hasContact())) {
      power = {};
      powerHandled = false;
      events.power = cancelCountdown();
      // A successful released sample can start the re-arming debounce now.
      if (powerValid) power.poll(now, powerPressed);
      return events;
    }
    const Edge edge = power.poll(now, powerPressed);
    if (edge == Edge::Pressed) powerHandled = false;
    if (countdownActive()) {
      if (!powerPressed) {
        // Cancel on the first released sample, even inside the debounce interval.
        events.power = cancelCountdown();
      } else if (countdownElapsed(now) == CountdownMs) {
        stage = Countdown::Idle;
        events.power = PowerEvent::Confirm;
      }
    } else if (powerPressed && power.pressed() && !powerHandled && power.elapsed(now) >= PowerHoldMs) {
      powerHandled = true;
      stage = Countdown::AwaitPaint;
      events.power = PowerEvent::StartCountdown;
    } else if (edge == Edge::Released && !powerHandled && power.releaseDuration() < PowerHoldMs) {
      events.power = PowerEvent::Short;
    }
    return events;
  }

private:
  using Edge = DebouncedButton::Edge;
  enum class BootStage { Tracking, Ring, Cancelled, Toggled };
  constexpr BootEvent cancelBoot() {
    const bool ring = bootCountdownActive();
    bootStage = BootStage::Cancelled;
    return ring ? BootEvent::CancelRing : BootEvent::None;
  }

  constexpr BootEvent pollBoot(uint32_t now, bool rawPressed) {
    const Edge edge = boot.poll(now, rawPressed);
    if (edge == Edge::Pressed) bootStage = BootStage::Tracking;
    // Once the ring is visible, any sampled release wins, including on the
    // deadline. A bouncing switch cannot restart it without a fresh stable press.
    if (bootCountdownActive() && !rawPressed) return cancelBoot();
    if (edge == Edge::Released && bootStage == BootStage::Tracking && boot.releaseDuration() < BootRingMs)
      return BootEvent::Short;
    if (!rawPressed || !boot.pressed()) return BootEvent::None;
    const uint32_t age = boot.uninterruptedHold(now);
    if (bootStage == BootStage::Tracking && age >= BootRingMs) {
      bootStage = BootStage::Ring;
      return BootEvent::StartRing;
    }
    if (bootCountdownActive() && age >= BootHoldMs) {
      bootStage = BootStage::Toggled;
      return BootEvent::Toggle;
    }
    return BootEvent::None;
  }

  constexpr PowerEvent cancelCountdown() {
    if (!countdownActive()) return PowerEvent::None;
    stage = Countdown::Idle;
    return PowerEvent::CancelCountdown;
  }
  enum class Countdown { Idle, AwaitPaint, Visible };
  static constexpr uint32_t MaxSampleGapMs = 250;
  DebouncedButton boot, power;
  BootStage bootStage = BootStage::Tracking;
  Countdown stage = Countdown::Idle;
  uint32_t lastSample = 0, visibleAt = 0;
  bool chord = false, powerHandled = false;
};
}
