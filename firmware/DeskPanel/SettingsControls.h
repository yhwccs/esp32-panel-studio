#pragma once
#include "PanelNavigation.h"

namespace panel {
struct SettingsBox {
  int x, y, w, h;
  constexpr bool contains(Point p) const {
    return p.x >= x && p.x < x+w && p.y >= y && p.y < y+h;
  }
};

constexpr SettingsBox mouseEntryBox(int width, int height) {
  return {16, height > width ? 82 : 70, width - 32, 92};
}

// The edge light and the permanent mouse label point at the same switch.
constexpr Point physicalKeyPosition(bool power) { return {Width-1, power ? 362 : 96}; }

struct MouseControls {
  uint8_t quarter;
  constexpr int width() const { return quarter%2 ? Height : Width; }
  constexpr int height() const { return quarter%2 ? Width : Height; }
  constexpr SettingsBox keyLabel(bool power) const {
    const Point edge = logicalPoint(physicalKeyPosition(power), quarter);
    switch (quarter) {
      case 1: return {edge.x-24, 12, 48, 25};
      case 2: return {12, edge.y-13, 48, 26};
      case 3: return {edge.x-24, height()-37, 48, 25};
      default: return {width()-60, edge.y-13, 48, 26};
    }
  }
  constexpr SettingsBox content() const {
    const int left = quarter == 2 ? 65 : 12, right = quarter == 0 ? 65 : 12;
    const int top = quarter == 1 ? 40 : 0, bottom = quarter == 3 ? 40 : 0;
    return {left, top, width()-left-right, height()-top-bottom};
  }
  constexpr SettingsBox speedButton(int direction) const {
    const auto body = content();
    const int right = body.x+body.w-4, bottom = body.y+body.h;
    return {right-(direction < 0 ? 138 : 48), bottom-145, 48, 42};
  }
  constexpr int speedHit(Point p) const {
    return speedButton(-1).contains(p) ? -1 : speedButton(1).contains(p) ? 1 : 0;
  }
};

// The same logical coordinates paint the drawer and hit-test the rotated finger.
struct SettingsControls {
  int width, height;
  constexpr bool landscape() const { return width > height; }
  constexpr SettingsBox themeChip(int i) const { return {width-166+i*76, 33, 72, 40}; }
  constexpr int themeHit(Point start, Point end) const {
    for (int i=0; i<2; ++i)
      if (themeChip(i).contains(start) && themeChip(i).contains(end)) return i;
    return -1;
  }
  constexpr SettingsBox brightnessCard() const { return {12, landscape() ? 80 : 82, width-24, landscape() ? 65 : 95}; }
  constexpr SettingsBox intervalCard() const { return {12, landscape() ? 149 : 184, width-24, landscape() ? 65 : 94}; }
  constexpr SettingsBox rotationCard() const { return {12, landscape() ? 217 : 290, width-24, landscape() ? 80 : 88}; }
  constexpr int railY() const { return landscape() ? 126 : 147; }
  constexpr int intervalRailY() const { return landscape() ? 195 : 247; }
  constexpr SettingsBox railHit() const { return {17, railY()-18, width-34, 37}; }
  constexpr SettingsBox intervalRailHit() const { return {17, intervalRailY()-18, width-34, 37}; }
  constexpr int railLeft() const { return 32; }
  constexpr int railRight() const { return width-32; }
  constexpr int brightnessAt(int x) const {
    const int span = railRight()-railLeft();
    return x <= railLeft() ? 10 : x >= railRight() ? 100 : 10+((x-railLeft())*90+span/2)/span;
  }
  constexpr int knobAt(int percent) const { return railLeft()+((percent-10)*(railRight()-railLeft())+45)/90; }
  constexpr int intervalAt(int x) const {
    const int span = railRight()-railLeft();
    return x <= railLeft() ? 0 : x >= railRight() ? 60 : ((x-railLeft())*60+span/2)/span;
  }
  constexpr int intervalKnobAt(int seconds) const { return railLeft()+(seconds*(railRight()-railLeft())+30)/60; }
  constexpr bool horizontalDrag(Point start, Point end) const {
    const int dx = distance(end.x-start.x), dy = distance(end.y-start.y);
    return dx >= 6 && dx*3 > dy*4;
  }
  constexpr bool claimsSlider(Point start, Point end) const {
    return railHit().contains(start) && horizontalDrag(start,end);
  }
  constexpr bool claimsIntervalSlider(Point start, Point end) const {
    return intervalRailHit().contains(start) && horizontalDrag(start,end);
  }
  constexpr SettingsBox chip(int columns, int index, int top, int rowHeight) const {
    const int col = index%columns, row = index/columns;
    const int usable = width-40+5;
    const int left = 20 + col*usable/columns;
    return {left, top+row*(rowHeight+5), (col+1)*usable/columns-col*usable/columns-5, rowHeight};
  }
  constexpr SettingsBox rotationChip(int i) const {
    return chip(4, i, landscape() ? 251 : 329, landscape() ? 39 : 42);
  }
  constexpr int rotationHit(Point start, Point end) const {
    for (int i=0; i<4; ++i)
      if (rotationChip(i).contains(start) && rotationChip(i).contains(end)) return i;
    return -1;
  }
};
}
