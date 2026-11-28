#pragma once
#include <cstdint>
#include <cstring>

namespace panel {

class BoardTelemetry {
 public:
  int minuteOfDay() const { return clockValid ? int(seconds % 86400u / 60u) : -1; }
  int batteryPercent() const { return percentage; }
  bool batteryAbsent() const { return absent; }
  bool charging() const { return charge; }

  // Poll on the UI task. I2C is used for power every five seconds and the RTC
  // once a minute. The monotonic clock advances the displayed time in between.
  template<class Read> bool poll(uint32_t now, Read read) {
    const int beforeMinute = minuteOfDay(), beforeBattery = percentage;
    const bool beforeAbsent = absent, beforeCharge = charge;
    if (clockValid) {
      const uint32_t elapsed = (now - tickMs) / 1000u;
      seconds += elapsed;
      tickMs += elapsed * 1000u;
    }
    if (!polled || now - powerMs >= 5000u) {
      uint8_t status[2], value;
      const bool known = read(Pmu, 0x00, status, sizeof(status));
      absent = known && !(status[0] & 0x08);
      const bool present = known && !absent;
      charge = present && ((status[1] >> 5) & 3) == 1;
      percentage = present && read(Pmu, 0xa4, &value, 1) && value <= 100 ? value : -1;
      powerMs = now;
    }
    if (useRtc && (!polled || now - rtcMs >= 60000u)) {
      uint8_t registers[11];
      Calendar rtc{};
      if (read(Rtc, 0, registers, sizeof(registers)) && decodeRtc(registers, rtc))
        anchor(rtc.countSeconds(), now);
      rtcMs = now;
    }
    polled = true;
    return beforeMinute != minuteOfDay() || beforeBattery != percentage ||
           beforeAbsent != absent || beforeCharge != charge;
  }

  // Accept local wall time even if RTC power or I2C is unavailable. In that
  // case a stale RTC cannot overwrite the computer's time in this session.
  template<class Read, class Write>
  bool setClock(const char *digits, uint32_t now, Read read, Write write) {
    if (!digits || std::strlen(digits) != 14) return false;
    for (unsigned i = 0; i < 14; ++i) if (digits[i] < '0' || digits[i] > '9') return false;
    const auto pair = [digits](unsigned pos) { return 10 * (digits[pos]-'0') + digits[pos+1]-'0'; };
    Calendar host{pair(0)*100 + pair(2), pair(4), pair(6), pair(8), pair(10), pair(12)};
    if (!host.valid()) return false;
    const uint32_t target = host.countSeconds();
    anchor(target, now);
    rtcMs = now;
    useRtc = false;
    uint8_t registers[11];
    if (!read(Rtc, 0, registers, sizeof(registers))) return true;
    if (rtcMatches(registers, target)) { useRtc = true; return true; }

    // Writing seconds through years together keeps them on the same RTC tick.
    // Preserve the selected hour mode and the board's crystal load setting.
    const uint8_t control = registers[0];
    const uint8_t *time = registers + 4;
    registers[4] = bcd(host.second);
    registers[5] = bcd(host.minute);
    registers[6] = bcd(host.hour);
    if (control & 0x02) registers[6] = bcd((host.hour+11)%12 + 1) | (host.hour >= 12 ? 0x20 : 0);
    registers[7] = bcd(host.day);
    registers[8] = (target / 86400u + 6u) % 7u;  // 2000-01-01 was Saturday.
    registers[9] = bcd(host.month);
    registers[10] = bcd(host.year-2000);
    if (!write(Rtc, 0x04, time, 7)) return true;
    if (control & 0xa0) {
      const uint8_t running = control & ~0xa0;
      if (!write(Rtc, 0x00, &running, 1)) return true;
    }
    useRtc = read(Rtc, 0, registers, sizeof(registers)) && rtcMatches(registers, target);
    return true;
  }

 private:
  static constexpr uint8_t Rtc = 0x51, Pmu = 0x34;
  struct Calendar {
    int year, month, day, hour, minute, second;
    int monthLength(int m) const {
      constexpr int lengths[] = {31,28,31,30,31,30,31,31,30,31,30,31};
      return lengths[m-1] + (m == 2 && year%4 == 0);
    }
    bool valid() const {
      return year >= 2000 && year <= 2099 && month >= 1 && month <= 12 &&
             day >= 1 && day <= monthLength(month) && hour >= 0 && hour < 24 &&
             minute >= 0 && minute < 60 && second >= 0 && second < 60;
    }
    uint32_t countSeconds() const {
      const int yearOffset = year-2000;
      uint32_t days = yearOffset*365 + (yearOffset+3)/4 + day-1;
      for (int m = 1; m < month; ++m) days += monthLength(m);
      return ((days*24 + hour)*60 + minute)*60 + second;
    }
  };
  static uint8_t bcd(int n) { return uint8_t((n/10)*16 + n%10); }
  static int decimal(uint8_t b) {
    return (b & 15) <= 9 && (b >> 4) <= 9 ? (b >> 4)*10 + (b & 15) : -1;
  }
  static bool decodeRtc(const uint8_t *reg, Calendar &c) {
    if ((reg[0] & 0xa0) || (reg[4] & 0x80) || (reg[8] & 7) > 6) return false;
    c = {2000 + decimal(reg[10]), decimal(reg[9] & 0x1f), decimal(reg[7] & 0x3f),
         decimal(reg[6] & 0x3f), decimal(reg[5] & 0x7f), decimal(reg[4] & 0x7f)};
    if (reg[0] & 0x02) {
      const int h = decimal(reg[6] & 0x1f);
      if (h < 1 || h > 12) return false;
      c.hour = h%12 + ((reg[6] & 0x20) ? 12 : 0);
    }
    return c.valid();
  }
  static bool rtcMatches(const uint8_t *reg, uint32_t target) {
    Calendar rtc{};
    if (!decodeRtc(reg, rtc)) return false;
    const uint32_t actual = rtc.countSeconds();
    return (actual > target ? actual-target : target-actual) <= 2u;
  }
  void anchor(uint32_t value, uint32_t now) {
    clockValid = true;
    seconds = value;
    tickMs = now;
  }

  bool polled = false, clockValid = false, useRtc = true;
  uint32_t seconds = 0, tickMs = 0, rtcMs = 0, powerMs = 0;
  int percentage = -1;
  bool absent = false, charge = false;
};
}
