#include "../DeskPanel/DesktopLink.h"
using namespace panel;

constexpr bool exercise() {
  DesktopLink link;
  if (link.current(27000) != DesktopPath::None || link.age(27000) != 0) return false;
  link.contact(DesktopPath::Usb, 0xfffffff0u);
  if (link.current(83) != DesktopPath::Usb || link.age(83) != 99) return false;
  link.contact(DesktopPath::Wifi, 83);
  if (link.current(7082) != DesktopPath::Wifi || link.current(7083) != DesktopPath::Offline) return false;
  link.expire(7085);
  if (link.current(83) != DesktopPath::Offline) return false;
  link.contact(DesktopPath::Usb, 198);
  return link.current(199) == DesktopPath::Usb;
}
static_assert(exercise());
