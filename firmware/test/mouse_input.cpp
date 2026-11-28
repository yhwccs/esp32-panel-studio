#include "../DeskPanel/MouseInput.h"
#include <cassert>
#include <initializer_list>

using namespace panel;

constexpr MouseAction pressFor(bool boot, uint32_t duration, bool scroll = false, uint32_t start = 100) {
  MouseKeys keys;
  keys.poll(start-90,false,true,false);
  keys.poll(start-45,false,true,false);
  MouseAction triggered = MouseAction::None;
  for (uint32_t age = 0; age < duration; age += 10) {
    const auto action = keys.poll(start+age,boot,true,!boot);
    if (boot) {
      assert(keys.wheel() == (age >= 400));
      if (scroll && keys.wheel()) keys.scrolled();
    } else if (age <= 5000) assert(keys.powerHintMs() == (age < 400 ? 0 : age));
    if (action != MouseAction::None) {
      assert(triggered == MouseAction::None);
      triggered = action;
    }
  }
  assert(keys.poll(start+duration,false,true,false) == MouseAction::None);
  const auto released = keys.poll(start+duration+30,false,true,false);
  assert(!keys.wheel() && !keys.powerHintMs());
  if (triggered != MouseAction::None) assert(released == MouseAction::None);
  return triggered == MouseAction::None ? released : triggered;
}

constexpr bool mouseChecks() {
  for (unsigned ms : {200u, 2000u, 2999u, 3000u, 3100u}) {
    MouseKeys menu;
    menu.poll(0,false,true,false,false,true);
    menu.poll(50,false,true,false,false,true);
    bool shutdown = false;
    for (unsigned t=0; t<ms; t+=10) {
      const auto action = menu.poll(100+t,false,true,true,false,true);
      if (t==3000) { assert(action == MouseAction::Shutdown); shutdown = true; }
      else assert(action == MouseAction::None);
    }
    menu.poll(100+ms,false,true,false,false,true);
    const auto release = menu.poll(130+ms,false,true,false,false,true);
    assert(release == (ms<400 ? MouseAction::Back : MouseAction::None));
    assert(shutdown == (ms>3000));
  }
  assert(pressFor(true,100) == MouseAction::Left);
  assert(pressFor(false,100) == MouseAction::Right);
  assert(pressFor(true,800) == MouseAction::Middle);
  assert(pressFor(true,800,true) == MouseAction::None);
  assert(pressFor(false,399) == MouseAction::Right);
  for (auto duration : {400u, 1999u, 2000u}) assert(pressFor(false,duration) == MouseAction::None);
  for (auto duration : {2001u, 3450u, 5000u}) assert(pressFor(false,duration) == MouseAction::Back);
  assert(pressFor(false,5600) == MouseAction::Shutdown);
  assert(pressFor(false,5100,false,UINT32_MAX-2500) == MouseAction::Shutdown);
  assert(pressFor(false,5000,false,UINT32_MAX-150) == MouseAction::Back);

  // A missed sample, a chording BOOT, an unreadable expander and a bounced
  // release must each cancel a nearly completed power-off.
  for (int fault=0; fault<4; ++fault) {
    MouseKeys k;
    k.poll(0,false,true,false); k.poll(50,false,true,false);
    for (unsigned t=100; t<5050; t+=10) k.poll(t,false,true,true);
    assert(k.poll(5050,fault==1,fault!=2,fault!=3,fault==0) == MouseAction::None);
    for (unsigned t=5060; t<6000; t+=10) assert(k.poll(t,false,true,true) == MouseAction::None);
    assert(k.poll(6000,false,true,false) == MouseAction::None);
    assert(k.poll(6030,false,true,false) == MouseAction::None);
  }
  for (int q=0; q<4; ++q) {
    const int w = q%2 ? Height : Width, h = q%2 ? Width : Height;
    const Point start{w/2,h-12}, end{w/2,h-70};
    assert(functionsGesture(View::Waiting,start,end,h) && functionsGesture(View::Data,start,end,h));
    assert(!functionsGesture(View::Data,{w/2,h/2},{w/2,h/2-60},h));
    assert(!functionsGesture(View::Data,start,{start.x+70,end.y},h));
    assert(functionsGesture(View::Functions,end,start,h));
    assert(!functionsGesture(View::Settings,start,end,h) && !functionsGesture(View::Mouse,end,start,h));
    assert(!functionsGesture(View::Functions,{30,100},{30,104},h));
    MouseStroke stroke;
    auto logical = [q](Point p) {
      const int i = physicalIndex(p.x,p.y,q);
      return logicalPoint({i%Width,i/Width},q);
    };
    stroke.begin(logical({90,110}));
    auto d = stroke.move(logical({93,108}),false,false,3);
    assert(!d.x && !d.y && stroke.isTap(200));
    assert(!stroke.isTap(321));
    d = stroke.move(logical({100,107}),false,false,3);
    assert(d.x == 40 && d.y == -12 && !d.wheel && !stroke.isTap(200));
    d = stroke.move(logical({94,96}),true,true,3);
    assert(!d.x && !d.y && !d.wheel && d.scrolling);
    d = stroke.move(logical({100,91}),true,true,3);
    assert(!d.x && !d.y && d.wheel == -1);
    d = stroke.move(logical({100,123}),true,true,3);
    assert(!d.x && !d.y && d.wheel == 2);
    for (bool reversed : {false,true}) {
      stroke.begin(logical({100,100}));
      d = stroke.move(logical({100,84}),true,true,5,reversed);
      assert(!d.x && !d.y && d.wheel == (reversed ? -1 : 1));
      d = stroke.move(logical({100,116}),true,true,1,reversed);
      assert(!d.x && !d.y && d.wheel == (reversed ? 2 : -2));
      d = stroke.move(logical({100,128}),true,true,3,reversed);
      assert(!d.wheel && d.scrolling && !stroke.isTap(150));
      stroke.resetWheel();
      d = stroke.move(logical({100,132}),true,true,3,!reversed);
      assert(!d.wheel);
    }
    stroke.begin(logical({20,20}));  // New contact starts without inherited motion.
    d = stroke.move(logical({24,30}),false,true,2);
    assert(!d.x && !d.y && !d.wheel && !stroke.isTap(30));
    d = stroke.move(logical({24,31}),false,false,2);
    assert(!d.x && d.y == 2);
    for (unsigned speed=1; speed<=5; ++speed) {
      stroke.begin(logical({0,0}));
      d = stroke.move(logical({10,1}),false,false,speed);
      assert(d.y == mouseGain(speed) && d.x == 10*d.y && !stroke.isTap(60));
      stroke.move(logical({0,0}),false,false,speed); // Dragging back cannot turn into a tap.
      assert(!stroke.isTap(80));
      if (speed>1) assert(mouseGain(speed)>mouseGain(speed-1));
    }
  }
  return true;
}
static_assert(mouseChecks());
int main() { return mouseChecks() ? 0 : 1; }
