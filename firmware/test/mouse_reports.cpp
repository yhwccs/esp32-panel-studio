#include "../DeskPanel/MouseReports.h"
#include <cassert>

struct Received {
  int data[40][4]{};
  unsigned count = 0;
  constexpr bool add(int button, int x, int y, int wheel) {
    data[count][0] = button;
    data[count][1] = x;
    data[count][2] = y;
    data[count++][3] = wheel;
    return true;
  }
};

constexpr bool reportsInOrder() {
  panel::MouseReports reports;
  Received out;
  reports.motion(80, -80, 0);
  reports.motion(110, -70, 0);
  reports.click(1);
  reports.motion(0, 0, -3);
  reports.click(2);
  reports.click(4);
  // Saturate the radio immediately after accepting the first button-down.
  reports.flush([&](int b, int x, int y, int w) {
    return out.count < 3 && out.add(b, x, y, w);
  });
  assert(out.count == 3 && out.data[2][0] == 1);
  reports.flush([&](int b, int x, int y, int w) { return out.add(b, x, y, w); });
  assert(out.count == 9);
  assert(out.data[0][1] == 127 && out.data[0][2] == -127);
  assert(out.data[1][1] == 63 && out.data[1][2] == -23);
  assert(out.data[3][0] == 0 && out.data[4][3] == -3);
  assert(out.data[5][0] == 2 && out.data[6][0] == 0);
  assert(out.data[7][0] == 4 && out.data[8][0] == 0);

  // A full queue accepts a click only if its release also fits.
  reports.motion(1, 0, 0);
  for (int i = 0; i < 18; ++i) reports.click(1);
  out = {};
  auto send = [&](int b, int x, int y, int w) { return out.add(b, x, y, w); };
  for (int i = 0; i < 5; ++i) reports.flush(send);
  assert(out.count == 31 && out.data[30][0] == 0);
  reports.click(2);
  reports.clear();
  reports.flush(send);
  return out.count == 31;
}
static_assert(reportsInOrder());
int main() { return reportsInOrder() ? 0 : 1; }
