#include "../DeskPanel/SettingsControls.h"
#include "../DeskPanel/PanelTheme.h"
#include "../DeskPanel/SettingsArt.h"
#include <cassert>
#include <initializer_list>

using namespace panel;

constexpr bool inside(SettingsBox outer, SettingsBox inner) {
  return outer.contains({inner.x, inner.y}) && outer.contains({inner.x+inner.w-1, inner.y+inner.h-1});
}
constexpr Point fromGlass(Point p, int quarter) {
  const int pixel = physicalIndex(p.x,p.y,quarter);
  return logicalPoint({pixel%Width,pixel/Width},quarter);
}
constexpr bool overlaps(SettingsBox a, SettingsBox b) {
  return a.x < b.x+b.w && b.x < a.x+a.w && a.y < b.y+b.h && b.y < a.y+a.h;
}
constexpr bool checkMouseControls(int quarter) {
  const MouseControls controls{uint8_t(quarter)};
  const SettingsBox full{0,0,controls.width(),controls.height()}, body = controls.content();
  assert(inside(full,body) && captions::MousePowerHint.width <= body.w);
  const SettingsBox pad{body.x,body.y+52,body.w,body.h-204};
  assert(pad.h >= 110 && pad.w >= captions::MovePointer.width && pad.w >= captions::PairMouse.width);
  for (int sign : {-1,1}) {
    const auto button = controls.speedButton(sign);
    assert(inside(body,button) && !overlaps(button,pad) && button.h >= 40 && button.w >= 40);
    assert(controls.speedHit(fromGlass({button.x,button.y},quarter)) == sign);
    assert(controls.speedHit(fromGlass({button.x+button.w-1,button.y+button.h-1},quarter)) == sign);
    assert(controls.speedHit({button.x+button.w,button.y+10}) == 0);
    const bool power = sign == 1;
    const auto box = controls.keyLabel(power);
    const auto &mask = power ? captions::RightClick : captions::LeftClick;
    assert(inside(full,box) && !overlaps(box,body));
    assert(mask.width <= box.w && mask.height <= box.h);
    const int cx = box.x+box.w/2, cy = box.y+box.h/2;
    const int physical = physicalIndex(cx,cy,quarter);
    const int switchY = power ? 362 : 96;
    assert(distance(physical/Width-switchY) <= 1 && physical%Width >= Width-40);
    for (int row=0; row<mask.height; ++row) for (int col=0; col<mask.width; ++col) {
      if (!(mask.bits[row*((mask.width+7)/8)+col/8] & (0x80u >> (col%8)))) continue;
      const int pixel = physicalIndex(cx-mask.width/2+col,cy-mask.height/2+row,quarter);
      assert(pixel%Width >= Width-60 && pixel%Width < Width-12);
      assert(distance(pixel/Width-switchY) <= 24);
    }
  }
  return true;
}
static_assert(checkMouseControls(0) && checkMouseControls(1) && checkMouseControls(2) && checkMouseControls(3));
constexpr bool checkSettings(int quarter) {
  const SettingsControls ui{quarter%2 ? Height : Width, quarter%2 ? Width : Height};
  for (int i=0; i<2; ++i) {
    const auto box = ui.themeChip(i);
    assert(box.x>=160 && box.w>=48 && box.h>=40 && box.y>30 && box.y+box.h<ui.brightnessCard().y);
    assert(39+captions::Settings.height < ui.brightnessCard().y);
    const auto a = fromGlass({box.x,box.y},quarter);
    const auto b = fromGlass({box.x+box.w-1,box.y+box.h-1},quarter);
    assert(ui.themeHit(a,b)==i);
    assert(ui.themeHit(a,{box.x+box.w,b.y})==-1);
    assert(ui.themeHit(a,{ui.themeChip(1-i).x,b.y})==-1);
  }
  assert(inside(ui.brightnessCard(), ui.railHit()));
  assert(inside(ui.intervalCard(), ui.intervalRailHit()) && !overlaps(ui.intervalRailHit(), ui.railHit()));
  assert(ui.brightnessCard().y+ui.brightnessCard().h < ui.intervalCard().y);
  assert(ui.intervalCard().y+ui.intervalCard().h < ui.rotationCard().y);
  assert(ui.rotationCard().y+ui.rotationCard().h < ui.height-45);
  for (int n=10; n<=100; ++n) {
    const Point glass = fromGlass({ui.knobAt(n),ui.railY()},quarter);
    assert(ui.railHit().contains(glass) && ui.brightnessAt(glass.x)==n);
  }
  assert(ui.brightnessAt(-20)==10 && ui.brightnessAt(ui.width+12)==100);
  const Point start = fromGlass({ui.knobAt(55),ui.railY()},quarter);
  for (int direction=-1; direction<=1; direction+=2) {
    const Point drift = fromGlass({start.x+direction*5,start.y},quarter);
    const Point drag = fromGlass({start.x+direction*6,start.y+2},quarter);
    assert(!ui.claimsSlider(start,drift) && ui.claimsSlider(start,drag));
    assert(!drawerGesture(true,start,drag));
  }
  const Point up = fromGlass({start.x+2,start.y-9},quarter);
  assert(!ui.claimsSlider(start,up) && drawerGesture(true,start,up));
  assert(!ui.claimsSlider({start.x,ui.railHit().y-1},{start.x+50,ui.railHit().y-1}));
  for (int n=0; n<=60; ++n) {
    const Point knob = fromGlass({ui.intervalKnobAt(n),ui.intervalRailY()},quarter);
    assert(ui.intervalRailHit().contains(knob) && ui.intervalAt(knob.x)==n);
  }
  assert(ui.intervalAt(-1)==0 && ui.intervalAt(ui.width+1)==60);
  const Point middle = fromGlass({ui.intervalKnobAt(30),ui.intervalRailY()},quarter);
  for (int direction : {-1,1}) {
    const Point drag = fromGlass({middle.x+6*direction,middle.y+2},quarter);
    assert(ui.claimsIntervalSlider(middle,drag) && !ui.claimsSlider(middle,drag));
    assert(!ui.claimsIntervalSlider(middle,{middle.x+5*direction,middle.y}));
  }
  assert(!ui.claimsIntervalSlider(middle,{middle.x+2,middle.y-9}));
  assert(!ui.claimsIntervalSlider({middle.x,ui.intervalRailHit().y-1},{middle.x+20,middle.y}));
  assert(!ui.claimsIntervalSlider(start,{start.x+6,start.y}));
  for (int i=0; i<4; ++i) {
    const auto box = ui.rotationChip(i);
    assert(inside(ui.rotationCard(),box));
    assert(box.w >= 52 && box.h >= 39);
    const auto a = fromGlass({box.x,box.y},quarter);
    const auto b = fromGlass({box.x+box.w-1,box.y+box.h-1},quarter);
    const auto outside = fromGlass({box.x+box.w,box.y+box.h-1},quarter);
    assert(ui.rotationHit(a,b) == i && ui.rotationHit(a,outside)==-1);
    assert(!overlaps(box,ui.railHit()) && !overlaps(box,ui.intervalRailHit()));
  }
  return true;
}
static_assert(checkSettings(0) && checkSettings(1) && checkSettings(2) && checkSettings(3));
static_assert(light565(0) == 0xffff && light565(0xffff) == 0);
static_assert(light565(0x10c4) == 0xe75d && light565(0x86d8) == 0x21e7);
static_assert(light565(0x001f) == 0xef5f && light565(0xf800) == 0xfdd7);
int main() {
  for (int q=0; q<4; ++q) checkSettings(q);
  uint32_t colors = 2166136261u;
  for (unsigned i=0; i<65536; ++i) colors = (colors ^ light565(i))*16777619u;
  assert(colors == 0x535b4aafu);  // Existing clients that send plain RGB565 frames.
}
