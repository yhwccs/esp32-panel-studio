#include "../DeskPanel/PanelNavigation.h"
#include "../DeskPanel/SsidText.h"
using namespace panel;

constexpr bool cachedFramesResume() {
  View view = View::Waiting;
  if (wakeCachedPage(view,false) || view != View::Waiting) return false;
  // A background upload or a heartbeat with a complete matching cache must
  // force the current page to be painted after the offline screen.
  if (!wakeCachedPage(view,true) || view != View::Data || wakeCachedPage(view,true)) return false;
  view = View::Settings;
  if (wakeCachedPage(view,true) || view != View::Settings) return false;
  for (unsigned p=0; p<MaxPages; ++p) {
    uint8_t ready[2]{};
    for (unsigned axis=0; axis<2; ++axis) {
      ready[axis] = uint8_t(1u << p);
      if (pageSource(p,axis,ready) != axis || pageSource(p,1-axis,ready) != axis) return false;
      ready[1-axis] = uint8_t(1u << p);
      if (pageSource(p,axis,ready) != axis || pageSource(p,1-axis,ready) != 1-axis) return false;
      ready[0] = ready[1] = 0;
    }
  }
  return true;
}
static_assert(cachedFramesResume());

// During the opening swipe the backdrop is still the logical view. PWR
// must close the settings sheet then, as well as once it has fully opened.
static_assert(settingsPowerBack(View::Settings, View::Settings, DrawerPhase::Idle));
static_assert(settingsPowerBack(View::Data, View::Settings, DrawerPhase::Dragging));
static_assert(settingsPowerBack(View::Data, View::Settings, DrawerPhase::Settling));
static_assert(settingsPowerBack(View::Waiting, View::Settings, DrawerPhase::Dragging));
static_assert(settingsPowerBack(View::Settings, View::Settings, DrawerPhase::Settling));
static_assert(!settingsPowerBack(View::Data, View::Settings, DrawerPhase::Idle));
static_assert(!settingsPowerBack(View::Data, View::Functions, DrawerPhase::Settling));
static_assert(!settingsPowerBack(View::Functions, View::Functions, DrawerPhase::Idle));
static_assert(!settingsPowerBack(View::Mouse, View::Functions, DrawerPhase::Idle));

constexpr bool sameFrameTurnedOver(uint8_t first) {
  PaintedPage shown{};
  if (shown.count) return false;
  shown.completed(92,4,73,first);
  const uint8_t target = (first+2)%4;
  // Both angles use the same decoded image. The new target alone must leave
  // the last completed physical presentation untouched.
  if (shown.rotationDegrees() == target*90u || shown.count != 1) return false;
  shown.completed(92,4,73,target);
  return shown.count == 2 && shown.generation == 92 && shown.page == 4 && shown.frame == 73
         && shown.rotationDegrees() == target*90u;
}
static_assert(sameFrameTurnedOver(0) && sameFrameTurnedOver(1) && sameFrameTurnedOver(2) && sameFrameTurnedOver(3));

constexpr bool transformed(uint8_t q) {
  const int xs[] = {0, 123, Width-1};
  const int ys[] = {0, 193, Height-1};
  for (int x : xs) for (int y : ys) {
    const Point p = logicalPoint({x,y},q);
    if (p.x<0 || p.x >= (q%2?Height:Width) || p.y<0 || p.y >= (q%2?Width:Height)) return false;
    if (physicalIndex(p.x,p.y,q) != y*Width+x) return false;
  }
  return true;
}
static_assert(transformed(0) && transformed(1) && transformed(2) && transformed(3));
static_assert(physicalIndex(0,0,1)==Width-1 && physicalIndex(0,0,3)==(Height-1)*Width);
static_assert(nextReadyPage(0,3,7,-1)==2 && nextReadyPage(2,3,7,1)==0);
static_assert(nextReadyPage(0,3,5,1)==2 && nextReadyPage(2,3,5,-1)==0);
static_assert(nextReadyPage(0,1,1,1)==0 && nextReadyPage(1,3,2,-1)==1);
static_assert(swipeDirection(-41,8)==1 && swipeDirection(40,-3)==-1);
static_assert(swipeDirection(28,0)==0 && swipeDirection(-70,88)==0);
static_assert(nextReadyPage(7,8,0xff,1)==0 && nextReadyPage(0,8,0xff,-1)==7);
static_assert(nextReadyPage(0,8,0x81,1)==7 && nextReadyPage(7,8,0x81,-1)==0);
static_assert(drawerGesture(false, {120,0}, {127,74}));
static_assert(drawerGesture(false, {120,48}, {127,106}));
static_assert(!drawerGesture(false, {120,49}, {127,130}));
static_assert(!drawerGesture(false, {120,15}, {125,22}));
static_assert(!drawerGesture(false, {20,0}, {120,65}));
static_assert(!drawerGesture(false, {120,25}, {120,2}));
static_assert(drawerGesture(true, {140,210}, {147,143}));
static_assert(!drawerGesture(true, {140,180}, {147,270}));
constexpr bool rotatedEdgePull(uint8_t rotation) {
  const int start = physicalIndex(120, 14, rotation);
  const int end = physicalIndex(125, 85, rotation);
  return drawerGesture(false, logicalPoint({start%Width,start/Width},rotation),
                       logicalPoint({end%Width,end/Width},rotation));
}
static_assert(rotatedEdgePull(0) && rotatedEdgePull(1) && rotatedEdgePull(2) && rotatedEdgePull(3));
constexpr bool followsFingerAndReverses() {
  DrawerMotion d;
  d.grab(0, 100);
  d.drag(105, Height, 590);
  if (d.position != 105 || d.openOnRelease(Height, 590)) return false;
  d.drag(245, Height, 750);
  if (d.position != 245 || !d.openOnRelease(Height, 850)) return false;
  d.drag(75, Height, 990);
  d.settle(0, Height, 1000);
  d.advance(1050);
  if (d.position >= 75 || d.position <= 0 || d.phase != DrawerPhase::Settling) return false;
  d.advance(1250);
  return d.position == 0 && d.phase == DrawerPhase::Idle;
}
constexpr bool flickAndCatch() {
  DrawerMotion d;
  d.grab(0, 100);
  d.drag(65, Height, 125);
  if (!d.openOnRelease(Height, 130) || d.openOnRelease(Height, 230)) return false;
  d.settle(Height, Height, 135);
  d.advance(166);
  const int caught = d.position;
  d.grab(caught, 170);
  d.drag(-30, Height, 184);
  if (d.position != caught-30 || d.openOnRelease(Height, 190)) return false;
  d.drag(1000, Height, 250);
  return d.position == Height;
}
constexpr bool alignedLayers(int quarter, int amount) {
  const DrawerStrip s = drawerStrip(quarter, amount);
  const int height = quarter % 2 ? Width : Height;
  for (int y = 0; y < Height; y += 23) for (int x = 0; x < Width; x += 19) {
    const Point dst = logicalPoint({x,y}, quarter);
    const bool covered = x>=s.dx && x<s.dx+s.width && y>=s.dy && y<s.dy+s.height;
    if (covered != (dst.y < amount)) return false;
    if (covered) {
      const Point src = logicalPoint({s.sx+x-s.dx,s.sy+y-s.dy}, quarter);
      if (src.x != dst.x || src.y != dst.y+height-amount) return false;
    }
  }
  return true;
}
constexpr bool checkLayers() {
  for (int q=0; q<4; ++q) {
    const int h = q%2 ? Width : Height;
    if (!alignedLayers(q,0) || !alignedLayers(q,38) || !alignedLayers(q,h/2) || !alignedLayers(q,h)) return false;
  }
  return true;
}
static_assert(followsFingerAndReverses() && flickAndCatch() && checkLayers());
constexpr bool launcherLayers(int q, int extent) {
  const DrawerStrip s = drawerStripBottom(q,extent);
  const int h = q%2 ? Width : Height, w = q%2 ? Height : Width;
  if (s.width*s.height != w*extent || s.sx<0 || s.sy<0 ||
      s.sx+s.width>Width || s.sy+s.height>Height || s.dx<0 || s.dy<0 ||
      s.dx+s.width>Width || s.dy+s.height>Height) return false;
  const int xs[] = {0,w/2,w-1}, ys[] = {0,h/2,h-extent-1,h-extent,h-1};
  for (int x : xs) for (int y : ys) {
    if (y < 0 || y >= h) continue;
    const int physical = physicalIndex(x,y,q), px = physical%Width, py = physical/Width;
    const bool covered = px>=s.dx && px<s.dx+s.width && py>=s.dy && py<s.dy+s.height;
    if (covered != (y >= h-extent)) return false;
    if (covered) {
      const auto source = logicalPoint({s.sx+px-s.dx,s.sy+py-s.dy},q);
      if (source.x != x || source.y != y-(h-extent)) return false;
    }
  }
  return true;
}
constexpr bool launcherPull(uint8_t q) {
  const int h = q%2 ? Width : Height;
  const auto p = [q](int x, int y) {
    const int physical = physicalIndex(x,y,q);
    return logicalPoint({physical%Width,physical/Width},q);
  };
  const auto start = p(100,h-48), end = p(102,h-56);
  if (!functionsGesture(View::Data,start,end,h) || !functionsGesture(View::Waiting,start,end,h) ||
      !functionsGesture(View::Functions,end,start,h) || functionsGesture(View::Mouse,start,end,h) ||
      functionsGesture(View::Settings,start,end,h) || functionsGesture(View::Data,p(100,h-49),p(100,h-68),h) ||
      functionsGesture(View::Data,start,p(100,h-55),h) || functionsGesture(View::Data,start,p(114,h-56),h)) return false;
  DrawerMotion d;
  d.grab(0,100);
  d.drag(10,h,132); // Screen Y went up ten pixels.
  if (!d.openOnRelease(h,132) || d.openOnRelease(h,218)) return false;
  d.grab(h,300);
  d.drag(-10,h,332);
  if (d.openOnRelease(h,332) || !d.openOnRelease(h,418)) return false;
  const int extents[] = {0,1,38,h/2,h-1,h};
  for (int extent : extents) if (!launcherLayers(q,extent)) return false;
  return true;
}
static_assert(launcherPull(0) && launcherPull(1) && launcherPull(2) && launcherPull(3));
constexpr bool rotatedShortFlick(int q, bool open) {
  const int h = q%2 ? Width : Height, startY = open ? h-35 : 19;
  int s = physicalIndex(102,startY,q), e = physicalIndex(104,startY+(open ? -10 : 10),q);
  Point start = logicalPoint({s%Width,s/Width},q), end = logicalPoint({e%Width,e/Width},q);
  if (!drawerGesture(open,start,end) || drawerGesture(open,start,{start.x+50,end.y})) return false;
  DrawerMotion d;
  d.grab(open ? h : 0, 100);
  d.drag(end.y-start.y,h,140);
  return d.openOnRelease(h,140) == !open && d.openOnRelease(h,225) == open;
}
constexpr bool shortFlicks() {
  for (int q=0; q<4; ++q) if (!rotatedShortFlick(q,false) || !rotatedShortFlick(q,true)) return false;
  DrawerMotion d;
  d.grab(0,50);
  d.drag(9,Height,59);
  if (d.openOnRelease(Height,60)) return false;
  d.drag(16,Height,80);
  if (!d.openOnRelease(Height,80)) return false;
  d.drag(4,Height,100);
  if (d.openOnRelease(Height,105)) return false;
  d.grab(Height,300);
  d.drag(-10,Height,345); // slower than 240 px/s
  return d.openOnRelease(Height,345);
}
static_assert(shortFlicks());
static_assert(usableLiftPoint(0x38,0,true,23,31) && usableLiftPoint(0x15,1,true,23,31));
static_assert(!usableLiftPoint(0x38,0,true,0,0) && !usableLiftPoint(0x38,0,false,23,31));
static_assert(!usableLiftPoint(0x15,0,true,23,31) && !usableLiftPoint(0x38,0,true,4095,4095));
constexpr uint8_t chineseSsid[] = {'A',0xe5,0xb1,0x8f};
constexpr uint8_t overlong[] = {0xe0,0x80,0x80}, split[] = {0xe5,0xb1}, surrogate[] = {0xed,0xa0,0x80};
static_assert(validSsidUtf8(chineseSsid,4));
static_assert(!validSsidUtf8(overlong,3) && !validSsidUtf8(split,2) && !validSsidUtf8(surrogate,3));
int main() { return 0; }
