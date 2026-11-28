#pragma once
#include <cstdint>

namespace panel::mouseHid {
void beginUsb(const char *boardId);
void sampleUsbPower(bool present);
bool wired();
void enter(uint8_t batteryPercent = 0);
void leave();
void service();
bool available();
bool ready();
void move(int dx, int dy);
void scroll(int steps);
void click(bool right);
void middleClick();
}
