#include "../DeskPanel/TouchDiagnostics.h"
#include <cassert>
#include <climits>
#include <cstring>

int main() {
  panel::TouchHistory history;
  char out[1800];
  size_t bytes = history.format(out, sizeof(out), 23, 4, 2);
  assert(std::strcmp(out, "TOUCH/1 0 23 4 2\n") == 0 && bytes == std::strlen(out));
  assert(history.format(nullptr, 0, 0, 0, 0) == 0);

  for (uint32_t i = 1; i <= 8; ++i) {
    // Use a distinct value for every field to catch changes in wire order.
    panel::TouchTrace t{999, i, 90, 1, 2, 3, 4, 5, 6, -7, 8, -9, 10, 11, 12,
                        UINT32_MAX, 13, 14, 15, 16, 17, 18, 19, 20};
    history.append(t);
  }
  bytes = history.format(out, sizeof(out), UINT32_MAX, 2, 1);
  const char *header = "TOUCH/1 6 4294967295 2 1\n";
  assert(std::strncmp(out, header, std::strlen(header)) == 0);
  const char *line = out + std::strlen(header);
  for (int i = 3; i <= 8; ++i) {
    char expected[160];
    int n = snprintf(expected, sizeof(expected),
                     "T %d %d 90 1 2 3 4 5 6 -7 8 -9 10 11 12 4294967295 13 14 15 16 17 18 19 20\n", i, i);
    assert(n > 0 && std::strncmp(line, expected, size_t(n)) == 0);
    line += n;
  }
  assert(*line == 0 && size_t(line - out) == bytes);

  for (int i = 0; i < 6; ++i) {
    panel::TouchTrace t{0, UINT32_MAX, INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN,
                       INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN, UINT32_MAX,
                       INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN, INT_MIN};
    history.append(t);
  }
  bytes = history.format(out, sizeof(out), UINT32_MAX, UINT32_MAX, UINT32_MAX);
  assert(bytes > 1500 && bytes < sizeof(out) && bytes == std::strlen(out));
  assert(history.format(out, bytes + 1, UINT32_MAX, UINT32_MAX, UINT32_MAX) == bytes);
  out[bytes] = 'X';
  assert(history.format(out, bytes, UINT32_MAX, UINT32_MAX, UINT32_MAX) == 0);
  assert(out[0] == 0 && out[bytes] == 'X');
}
