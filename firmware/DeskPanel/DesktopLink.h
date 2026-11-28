#pragma once
#include <stdint.h>

namespace panel {
enum class DesktopPath : uint8_t { None, Usb, Wifi, Offline };

constexpr bool online(DesktopPath path) {
  return path == DesktopPath::Usb || path == DesktopPath::Wifi;
}
constexpr const char *linkName(DesktopPath path) {
  return path == DesktopPath::Usb ? "USB" : path == DesktopPath::Wifi ? "WIFI" :
         path == DesktopPath::Offline ? "OFFLINE" : "NONE";
}
struct DesktopLink {
  static constexpr uint32_t Timeout = 7000;
  DesktopPath path = DesktopPath::None;
  uint32_t lastContact = 0;

  constexpr void contact(DesktopPath source, uint32_t now) {
    path = source;
    lastContact = now;
  }
  constexpr uint32_t age(uint32_t now) const {
    return path == DesktopPath::None ? 0 : now - lastContact;
  }
  constexpr DesktopPath current(uint32_t now) const {
    return online(path) && age(now) >= Timeout ? DesktopPath::Offline : path;
  }
  // Latch the expiry so a millis() wrap after a long absence cannot revive a connection.
  constexpr void expire(uint32_t now) { path = current(now); }
};
}
