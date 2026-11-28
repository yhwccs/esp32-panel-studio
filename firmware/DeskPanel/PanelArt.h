#pragma once
#include "TouchUI.h"
#include "SettingsArt.h"
#include "SettingsText.h"
#include "SettingsControls.h"
#include "DesktopLink.h"

namespace panel {
struct Palette { uint16_t background, tile, ink, accent, muted; };
constexpr Palette darkPalette{0x10c4, 0x2188, 0xffff, 0x86d8, 0xbdf7};
constexpr Palette lightPalette{0xffff, 0xf7be, 0x18c3, 0x132b, 0x4a49};

// Keep all raster inputs together. Zero-initialize the unused bytes of ip so
// the input stamp changes only when the captured settings actually change.
struct SheetInputs {
  uint8_t quarter, light, brightness, interval, saveError;
  DesktopPath link;
  char ip[16];
  int16_t clockMinute = -1;
  int8_t batteryPercent = -1;
  uint8_t charging = 0;
};
static_assert(sizeof(SheetInputs) == 26);

struct LocalArt {
  PanelCanvas &canvas;
  const SheetInputs &state;

  void caption(int x, int y, const captions::Mask &mask, uint16_t color) {
    canvas.drawBitmap(x, y, mask.bits, mask.width, mask.height, color);
  }
  void label(int x, int y, int size, const char *value, uint16_t color) {
    canvas.setCursor(x, y);
    canvas.setTextSize(size);
    canvas.setTextColor(color);
    canvas.print(value);
  }
  void centerText(int x, int y, int size, const char *s, uint16_t color) {
    label(x - int(strlen(s)) * size * 3, y - size * 4, size, s, color);
  }
  void centeredCaption(int cx, int cy, const captions::Mask &mask, uint16_t color) {
    caption(cx-mask.width/2, cy-mask.height/2, mask, color);
  }
  void mouseIcon(int cx, int cy, uint16_t ink, uint16_t fill) {
    canvas.fillRoundRect(cx-13, cy-20, 26, 40, 12, ink);
    canvas.fillRoundRect(cx-11, cy-18, 22, 36, 10, fill);
    canvas.fillRoundRect(cx-2, cy-11, 4, 10, 2, ink);
  }
  void drawFunctions() {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    const int w = canvas.width(), h = canvas.height();
    caption(24, 20, captions::Functions, Ink);
    const auto box = mouseEntryBox(w, h);
    canvas.fillRoundRect(box.x, box.y, box.w, box.h, 16, Tile);
    const int cy = box.y+box.h/2;
    canvas.fillRoundRect(box.x+14, cy-27, 54, 54, 13, Background);
    mouseIcon(box.x+41, cy, Accent, Background);
    caption(box.x+83, cy-28, captions::Mouse, Ink);
    caption(box.x+83, cy+10, captions::MouseSummary, Muted);
    canvas.drawLine(w-44, cy-7, w-37, cy, Accent);
    canvas.drawLine(w-37, cy, w-44, cy+7, Accent);
    centeredCaption(w/2, h-65, captions::SwipeDownClose, Muted);
    centeredCaption(w/2, h-36, captions::FunctionsPowerHint, Muted);
    canvas.fillRoundRect(w/2-19, h-10, 38, 4, 2, Muted);
  }
  void drawMouse(bool wheelMode, bool connected, bool bluetoothError, bool wired, int speed) {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    const MouseControls controls{state.quarter};
    const auto body = controls.content();
    const int right = body.x+body.w, bottom = body.y+body.h, cx = body.x+body.w/2;
    for (bool power : {false, true}) {
      const auto box = controls.keyLabel(power);
      const uint16_t tone = power ? (state.light ? 0x9aa3 : 0xfe0a) : (state.light ? 0x03d5 : 0x46fe);
      canvas.fillRoundRect(box.x, box.y, box.w, box.h, 7, Tile);
      centeredCaption(box.x+box.w/2, box.y+box.h/2, power ? captions::RightClick : captions::LeftClick, Ink);
      const Point mark = logicalPoint({Width-5, physicalKeyPosition(power).y}, state.quarter);
      if (state.quarter%2) canvas.fillRoundRect(mark.x-8, mark.y-2, 17, 4, 2, tone);
      else canvas.fillRoundRect(mark.x-2, mark.y-8, 4, 17, 2, tone);
    }
    caption(body.x+4, body.y+12, captions::Mouse, Ink);
    const auto &status = wired ? captions::UsbReady : bluetoothError ? captions::BluetoothError :
                         connected ? captions::BluetoothReady : captions::BluetoothWaiting;
    const int statusX = right-4-status.width, statusY = body.y+26;
    const uint16_t statusInk = wired || connected ? Accent : bluetoothError ? (state.light ? 0xa9a5 : 0xfaa9) : Muted;
    canvas.fillCircle(statusX-10, statusY, 4, statusInk);
    caption(statusX, statusY-status.height/2, status, statusInk);

    const int padY = body.y+52, padH = body.h-204, cy = padY+padH/2;
    canvas.fillRoundRect(body.x, padY, body.w, padH, 16, Tile);
    if (!wired && !connected) {
      mouseIcon(cx, cy-28, statusInk, Tile);
      centerText(cx, cy+12, 3, "Panel Mouse", Ink);
      if (!bluetoothError) centeredCaption(cx, cy+45, captions::PairMouse, Muted);
    } else if (wheelMode) {
      canvas.fillRoundRect(cx-2, cy-33, 4, 36, 2, Accent);
      canvas.fillTriangle(cx, cy-42, cx-10, cy-30, cx+10, cy-30, Accent);
      canvas.fillTriangle(cx, cy+12, cx-10, cy, cx+10, cy, Accent);
      centeredCaption(cx, cy+40, captions::ScrollPad, Accent);
    } else {
      canvas.fillTriangle(cx-13, cy-40, cx-13, cy+5, cx+14, cy-10, Accent);
      canvas.fillTriangle(cx-5, cy-9, cx+4, cy+10, cx+11, cy+6, Accent);
      centeredCaption(cx, cy+40, captions::MovePointer, Ink);
    }
    const int speedY = controls.speedButton(-1).y+21;
    caption(body.x+4, speedY-captions::PointerSpeed.height/2, captions::PointerSpeed, Ink);
    for (int direction : {-1, 1}) {
      const auto button = controls.speedButton(direction);
      const int x = button.x+button.w/2;
      const bool enabled = direction < 0 ? speed > 1 : speed < 5;
      const uint16_t fg = enabled ? Background : Muted;
      canvas.fillRoundRect(button.x, button.y, button.w, button.h, 10, enabled ? Accent : Tile);
      canvas.fillRect(x-8, speedY-1, 17, 3, fg);
      if (direction > 0) canvas.fillRect(x-1, speedY-8, 3, 17, fg);
    }
    const char value[] = {char('0'+speed), '/', '5', '\0'};
    centerText(controls.speedButton(1).x-21, speedY, 2, value, Ink);
    centeredCaption(cx, bottom-80, captions::WheelHold, wheelMode ? Accent : Ink);
    centeredCaption(cx, bottom-53, captions::MiddleClick, Muted);
    canvas.drawFastHLine(body.x+4, bottom-37, body.w-8, Tile);
    centeredCaption(cx, bottom-21, captions::MousePowerHint, Muted);
  }
  void lettering(int x, int y, const settingsType::Mask &text, uint16_t ink, uint16_t background) {
    settingsType::draw(canvas.buffer, state.quarter, x, y, text, {ink, background});
  }
  void number(int x, int y, const settingsType::Digits &font, const char *text, uint16_t ink, uint16_t background) {
    settingsType::draw(canvas.buffer, state.quarter, x, y, font, text, {ink, background});
  }
  void drawAngle(SettingsBox box, int index, bool selected) {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    const uint16_t color = selected ? Background : Ink;
    const uint16_t fill = selected ? Accent : Background;
    canvas.fillRoundRect(box.x, box.y, box.w, box.h, 9, fill);
    const auto &text = settingsType::Angles[index];
    lettering(box.x+(box.w-text.width)/2, box.y+(box.h-text.height)/2, text, color, fill);
  }
  void drawSettingsStatus() {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    canvas.fillRect(0, 0, canvas.width(), 31, Background);
    char clockText[] = "--:--";
    if (state.clockMinute >= 0 && state.clockMinute < 24*60)
      snprintf(clockText, sizeof(clockText), "%02d:%02d", state.clockMinute/60, state.clockMinute%60);
    canvas.drawCircle(30, 16, 8, Muted);
    canvas.drawFastVLine(30, 11, 6, Muted);
    canvas.drawLine(30, 16, 34, 18, Muted);
    const int top = 16 - settingsType::StatusGlyphs[0].height/2;
    number(47, top, settingsType::Status, clockText, Ink, Background);

    char batteryText[5] = "--%";
    const bool known = state.batteryPercent >= 0 && state.batteryPercent <= 100;
    if (known) snprintf(batteryText, sizeof(batteryText), "%d%%", int(state.batteryPercent));
    const int valueX = canvas.width()-22-settingsType::widthOf(settingsType::Status,batteryText), batteryX = valueX-38;
    number(valueX, top, settingsType::Status, batteryText, Ink, Background);
    canvas.drawRoundRect(batteryX, 8, 28, 16, 3, Muted);
    canvas.fillRect(batteryX+28, 13, 3, 6, Muted);
    const int fill = known ? (state.batteryPercent*22+50)/100 : 0;
    if (fill) canvas.fillRect(batteryX+3, 11, fill, 10, Accent);
    if (state.charging) {
      canvas.fillTriangle(batteryX-10, 6, batteryX-18, 17, batteryX-10, 17, Accent);
      canvas.fillTriangle(batteryX-13, 14, batteryX-5, 14, batteryX-13, 26, Accent);
    }
  }
  void drawRail(const SettingsControls &controls, int y, int x) {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    canvas.fillRoundRect(controls.railLeft(), y-4, controls.railRight()-controls.railLeft()+1, 8, 4, Background);
    if (x > controls.railLeft()) canvas.fillRoundRect(controls.railLeft(), y-4, x-controls.railLeft()+1, 8, 4, Accent);
    canvas.fillCircle(x, y, 10, Ink);
  }
  void drawBrightness(const SettingsControls &controls) {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    const auto box = controls.brightnessCard();
    canvas.fillRoundRect(box.x, box.y, box.w, box.h, 14, Tile);
    const int w = controls.width;
    const int brightTop = box.y;
    lettering(24, brightTop+8, settingsType::Brightness, Ink, Tile);
    char value[6];
    snprintf(value, sizeof(value), "%d%%", state.brightness);
    number(w-24-settingsType::widthOf(settingsType::Value,value), brightTop+10, settingsType::Value, value, Accent, Tile);
    drawRail(controls, controls.railY(), controls.knobAt(state.brightness));
  }
  void drawInterval(const SettingsControls &controls) {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    const auto box = controls.intervalCard();
    canvas.fillRoundRect(box.x, box.y, box.w, box.h, 14, Tile);
    lettering(24, box.y+8, settingsType::Interval, Ink, Tile);
    const int right = controls.width-24;
    if (state.interval) {
      char seconds[4];
      snprintf(seconds, sizeof(seconds), "%u", unsigned(state.interval));
      const int unitX = right - settingsType::Seconds.width;
      lettering(unitX, box.y+10, settingsType::Seconds, Accent, Tile);
      number(unitX-5-settingsType::widthOf(settingsType::Value,seconds), box.y+10, settingsType::Value, seconds, Accent, Tile);
    } else {
      lettering(right-settingsType::IntervalOff.width, box.y+9, settingsType::IntervalOff, Accent, Tile);
    }
    drawRail(controls, controls.intervalRailY(), controls.intervalKnobAt(state.interval));
  }
  void drawSettings() {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    const SettingsControls controls{canvas.width(), canvas.height()};
    drawSettingsStatus();
    lettering(22, 53-settingsType::Settings.height/2, settingsType::Settings, Ink, Background);
    for (int n=0; n<2; ++n) {
      const auto box = controls.themeChip(n);
      const auto &text = n ? settingsType::Light : settingsType::Dark;
      const bool selected = state.light == n;
      canvas.fillRoundRect(box.x,box.y,box.w,box.h,10,selected ? Accent : Tile);
      lettering(box.x+(box.w-text.width)/2,box.y+(box.h-text.height)/2,text,selected ? Background : Ink,selected ? Accent : Tile);
    }
    drawBrightness(controls);
    drawInterval(controls);
    const auto box = controls.rotationCard();
    canvas.fillRoundRect(box.x, box.y, box.w, box.h, 14, Tile);
    lettering(24, box.y+6, settingsType::Angle, Ink, Tile);
    for (int i=0; i<4; ++i) drawAngle(controls.rotationChip(i), i, i==state.quarter);
  }
  void render(View localView, const char *boardError = nullptr, bool wheelMode = false,
              bool mouseConnected = false, bool bluetoothError = false, bool wired = false, int mouseSpeed = 3) {
    const auto &[Background, Tile, Ink, Accent, Muted] = state.light ? lightPalette : darkPalette;
    int w = canvas.width(), h = canvas.height();
    std::fill_n(canvas.buffer, Pixels, Background);
    if (localView == View::Functions) { drawFunctions(); return; }
    if (localView == View::Mouse) { drawMouse(wheelMode, mouseConnected, bluetoothError, wired, mouseSpeed); return; }
    if (localView == View::Settings) {
      drawSettings();
      const int y = h-64;
      const uint16_t tone = online(state.link) ? Accent : (state.light ? 0xa9a5 : 0xfaa9);
      canvas.fillCircle(27, y+10, 5, tone);
      lettering(40, y+2, settingsType::Desktop, Ink, Background);
      const auto &source = state.link == DesktopPath::Usb ? settingsType::Usb : state.link == DesktopPath::Wifi ? settingsType::Wifi :
                           state.link == DesktopPath::Offline ? settingsType::Disconnected : settingsType::Offline;
      lettering(w-22-source.width, y+10-source.height/2, source, tone, Background);
      const int networkY = h-36;
      lettering(22, networkY, settingsType::Network, Muted, Background);
      if (state.saveError || !strcmp(state.ip,"-")) {
        const auto &text = state.saveError ? settingsType::WriteError : settingsType::Offline;
        lettering(w-22-text.width, networkY, text, state.saveError ? (state.light ? 0xa9a5 : 0xfaa9) : Muted, Background);
      } else {
        number(w-22-settingsType::widthOf(settingsType::Ip,state.ip), networkY+2, settingsType::Ip, state.ip, Ink, Background);
      }
      canvas.fillRoundRect(w/2-19, h-8, 38, 4, 2, Muted);
      return;
    } else {
      canvas.fillRoundRect(w/2-19, 8, 38, 4, 2, Muted);
      canvas.drawLine(w/2-7, 18, w/2, 24, Muted);
      canvas.drawLine(w/2, 24, w/2+7, 18, Muted);
      const bool lost = state.link == DesktopPath::Offline;
      const auto &title = lost ? captions::Expired : online(state.link) ? captions::Connected : captions::Waiting;
      const auto &hint = lost ? captions::Reconnect : online(state.link) ? captions::Receiving : captions::WaitHint;
      const uint16_t tone = lost ? (state.light ? 0xa9a5 : 0xfaa9) : Ink;
      canvas.fillRoundRect(16,h/2-80,w-32,125,16,Tile);
      caption((w-title.width)/2, h/2-59, title, tone);
      caption((w-hint.width)/2, h/2+2, hint, Muted);
      if (boardError) label(25, h/2+42, 2, boardError, Accent);
    }
    const int networkY = h-45;
    caption(22, networkY, captions::Network, Muted);
    if (state.saveError) caption(w-150, networkY, captions::WriteError, state.light ? 0xa9a5 : 0xfaa9);
    else if (!strcmp(state.ip,"-")) caption(w-22-captions::Offline.width, networkY, captions::Offline, Muted);
    else label(w-21-int(strlen(state.ip))*12, networkY+2, 2, state.ip, Ink);
  }
};
}
