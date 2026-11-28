#include "../DeskPanel/BoardTelemetry.h"
#include <cassert>
#include <cstring>

struct Board {
  uint8_t rtc[11]{0,0,0,0,0x80,0,0,1,6,1,0};
  uint8_t power[2]{0x08,0x20}, gauge = 47;
  bool rtcOk = true, writeOk = true, pmuOk = true;
  int writes = 0, rtcReads = 0, powerReads = 0;
  bool read(uint8_t dev, uint8_t reg, uint8_t *out, size_t count) {
    if (dev == 0x51) {
      assert(reg == 0 && count == sizeof(rtc));
      ++rtcReads;
      if (!rtcOk) return false;
      std::memcpy(out, rtc, count);
    } else {
      assert(dev == 0x34);
      ++powerReads;
      if (!pmuOk) return false;
      if (reg == 0) { assert(count == 2); std::memcpy(out, power, count); }
      else { assert(reg == 0xa4 && count == 1); *out = gauge; }
    }
    return true;
  }
  bool write(uint8_t dev, uint8_t reg, const uint8_t *data, size_t n) {
    assert(dev == 0x51 && ((reg == 4 && n == 7) || (reg == 0 && n == 1)));
    ++writes;
    if (!writeOk) return false;
    std::memcpy(rtc + reg, data, n);
    return true;
  }
};

int main() {
  panel::BoardTelemetry telemetry;
  Board b;
  const auto read = [&](auto... a) { return b.read(a...); };
  const auto write = [&](auto... a) { return b.write(a...); };
  assert(telemetry.poll(0, read));
  assert(telemetry.minuteOfDay() == -1); // oscillator-loss flag
  assert(telemetry.batteryPercent() == 47 && telemetry.charging() && !telemetry.batteryAbsent());
  assert(!telemetry.poll(10, read) && b.rtcReads == 1 && b.powerReads == 2);
  assert(!telemetry.setClock("20250229093000", 10, read, write));
  assert(!telemetry.setClock("20261128093060", 10, read, write));
  assert(!telemetry.setClock("2026112809x000", 10, read, write) && b.writes == 0);
  b.rtc[0] = 0x27; // stopped, 12 hour mode, crystal and correction settings
  assert(telemetry.setClock("20240229000059", 10, read, write));
  assert(telemetry.minuteOfDay() == 0 && b.writes == 2);
  assert(b.rtc[0] == 7 && b.rtc[6] == 0x12 && b.rtc[8] == 4); // Thursday, midnight
  assert(telemetry.poll(1010,read) && telemetry.minuteOfDay() == 1);
  assert(telemetry.setClock("20240229120005", 1800, read, write));
  assert(b.rtc[6] == 0x32 && telemetry.minuteOfDay() == 12*60); // noon
  const int written = b.writes;
  assert(telemetry.setClock("20240229120007", 2000, read, write) && b.writes == written);
  panel::BoardTelemetry rebooted;
  rebooted.poll(0, read);
  assert(rebooted.minuteOfDay() == 12*60);
  b.rtc[5] = 0x5b; // invalid BCD with otherwise plausible fields
  panel::BoardTelemetry invalid;
  invalid.poll(0, read);
  assert(invalid.minuteOfDay() == -1);
  b.rtc[5] = 0;
  b.rtc[7] = 0x31; // February 31
  panel::BoardTelemetry invalidDay;
  invalidDay.poll(0, read);
  assert(invalidDay.minuteOfDay() == -1);

  b.gauge = 0;
  b.power[1] = 0x40;
  telemetry.poll(5000,read);
  assert(telemetry.batteryPercent() == 0 && !telemetry.charging() && !telemetry.batteryAbsent());
  b.gauge = 100;
  telemetry.poll(10000,read);
  assert(telemetry.batteryPercent() == 100);
  b.gauge = 255;
  telemetry.poll(15000,read);
  assert(telemetry.batteryPercent() == -1 && !telemetry.batteryAbsent());
  b.power[0] = 0x20;
  telemetry.poll(20000,read);
  assert(telemetry.batteryAbsent() && !telemetry.charging() && telemetry.batteryPercent() == -1);
  b.pmuOk = false;
  telemetry.poll(25000,read);
  assert(!telemetry.batteryAbsent() && telemetry.batteryPercent() == -1);

  // A failed RTC write cannot cause stale RTC time to overwrite the host's
  // known time. Verify midnight, millis() wrap, and minute advancement offline.
  b.rtc[7] = 0x29;
  b.writeOk = false;
  constexpr uint32_t beforeWrap = UINT32_MAX - 499u;
  assert(telemetry.setClock("20261231235959", beforeWrap, read, write));
  telemetry.poll(500,read);
  assert(telemetry.minuteOfDay() == 0);
  telemetry.poll(60500,read);
  assert(telemetry.minuteOfDay() == 1);
  b.rtcOk = false;
  panel::BoardTelemetry noRtc;
  assert(noRtc.setClock("20261128103000", 1000, read, write));
  noRtc.poll(61000,read);
  assert(noRtc.minuteOfDay() == 10*60+31);
}
