#include "../DeskPanel/SettingsText.h"
#include <algorithm>
#include <array>
#include <cassert>

using namespace panel;
using namespace panel::settingsType;

static std::array<uint16_t, Pixels+2> raster;

int main() {
  constexpr uint16_t fg = 0xffff, bg = 0x10c4;
  static_assert(Settings.width == 64 && Settings.height <= 32, "Two full-width Chinese title characters at 32 px");
  const Ink ink(fg,bg);
  assert(ink.levels[0]==bg && ink.levels[15]==fg);
  for (int i=1; i<16; ++i) assert(ink.levels[i] > ink.levels[i-1]);
  for (const auto *font : {&Status, &Value, &Ip}) {
    for (const char *c=font->symbols; *c; ++c) assert(glyph(*font,*c)->width);
  }
  assert(widthOf(Status,"--:--")>0 && widthOf(Value,"100%")<90);
  assert(widthOf(Ip,"255.255.255.255")+Network.width+44<Width);
  for (const auto &angle : Angles) assert(angle.width<74 && angle.height<39);
  for (int q=0; q<4; ++q) {
    raster.fill(bg);
    uint16_t *pixels = raster.data()+1;
    draw(pixels,q,20,10,Settings,ink);
    bool antialiased = false;
    for (int y=0; y<Settings.height; ++y) for (int x=0; x<Settings.width; ++x) {
      const int i = y*Settings.width+x;
      const uint8_t alpha = (Settings.pixels[i/2] >> (i%2 ? 0 : 4))&15;
      assert(pixels[physicalIndex(20+x,10+y,q)]==ink.levels[alpha]);
      if (alpha && alpha!=15) antialiased = true;
    }
    assert(antialiased);
    const int w = q%2 ? Height : Width, h = q%2 ? Width : Height;
    draw(pixels,q,-8,-3,Settings,ink);
    draw(pixels,q,w-8,h-3,Settings,ink);
    draw(pixels,q,w,-20,Value,"100%",ink);
    assert(raster.front()==bg && raster.back()==bg);
  }
}
