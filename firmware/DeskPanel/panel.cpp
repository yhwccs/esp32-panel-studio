#include <Arduino.h>
#include <Arduino_GFX.h>
#include <databus/Arduino_ESP32QSPI.h>
#include <display/Arduino_SH8601.h>
#include <display/Arduino_CO5300.h>
#include <Preferences.h>
#include <WiFi.h>
#include <Wire.h>
#include <USBCDC.h>
#include <esp_http_server.h>
#include <esp_wifi.h>
#include <esp_mac.h>
#include <esp_rom_crc.h>
#include <lwip/sockets.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <strings.h>
#include "FrameCodec.h"
#include "TouchUI.h"
#include "PageSlide.h"
#include "SsidText.h"
#include "TouchDiagnostics.h"
#include "TouchSampling.h"
#include "SideButtons.h"
#include "MouseInput.h"
#include "BoardTelemetry.h"
#include "MouseHid.h"
#include "KeyFeedback.h"
#include "SettingsArt.h"
#include "SettingsControls.h"
#include "PanelTheme.h"
#include "PanelMirror.h"
#include "PanelArt.h"
#include <errno.h>

namespace {
using namespace panel;
constexpr uint8_t Expander = 0x20;
USBCDC panelPort(0);
constexpr uint8_t Axp2101 = 0x34, PowerKeyBit = 1u << 4;

// The shared-interface flag acquires/releases SPI per drawing transaction.
// The HTTP worker and Arduino loop serialize all display calls with uiLock.
Arduino_ESP32QSPI bus(12, 11, 4, 5, 6, 7, true);
Arduino_SH8601 original(&bus, GFX_NOT_DEFINED, 0, Width, Height);
Arduino_CO5300 revised(&bus, GFX_NOT_DEFINED, 0, Width, Height, 16, 0, 0, 0);
Arduino_OLED *screen = nullptr;
SemaphoreHandle_t uiLock;
SemaphoreHandle_t i2cLock;
SemaphoreHandle_t mirrorLock;
uint32_t prepareUs = 0, composeUs = 0, oledUs = 0, shadowUs = 0;
std::atomic<uint32_t> packUs{0};
uint32_t bootId = 0;
uint32_t pixelCrc(const uint16_t *pixels) {
  return esp_rom_crc32_le(0, reinterpret_cast<const uint8_t *>(pixels), Pixels*sizeof(uint16_t));
}
struct SceneMotion {
  const char *kind = "none";
  int extent = 0, direction = 0, fromPage = -1, toPage = -1;
  uint32_t fromCrc = 0, toCrc = 0;
};
SceneMotion frozenMotion;
bool frozenValid = false;
SideButtons sideButtons;
MouseKeys mouseKeys;
MouseStroke mouseStroke;
BoardTelemetry boardTelemetry;
bool mouseReady = false, mouseAvailable = true, mouseWired = false;
KeyFeedback keyFeedback;
uint16_t *basePixels = nullptr;
// Physical-order shadow of completed OLED writes, including partial key
// overlays. Readers need only mirrorLock. The presenter grabs it after the
// first OLED transfer and releases it after committing pixels and metadata.
struct MirrorPanel {
  uint16_t *pixels = nullptr;
  bool changed = false;
  uint32_t revision = 0, generation = 0;
  uint8_t quarter = 0, page = 0, count = 0;
  const char *surface = "none";
  bool light = false;
  SceneMotion motion;
  uint32_t crcRevision = 0, crc = 0;
  bool overlay = false;
  void draw16bitRGBBitmap(int x, int y, uint16_t *data, int w, int h) {
    const uint32_t start = micros();
    screen->draw16bitRGBBitmap(x, y, data, w, h);
    if (!pixels) return;
    const uint32_t delivered = micros();
    if (!changed) {
      xSemaphoreTake(mirrorLock, portMAX_DELAY);
      oledUs = shadowUs = 0;
    }
    oledUs += delivered-start;
    const uint32_t copying = micros();
    if (w == Width) memcpy(pixels + y*Width, data, size_t(w)*h*sizeof(uint16_t));
    else for (int row=0; row<h; ++row)
      memcpy(pixels + (y+row)*Width+x, data+row*w, w*sizeof(uint16_t));
    changed = true;
    shadowUs += micros()-copying;
  }
} mirror;
bool fullFramePending = false;
struct KeySample {
  uint32_t at, powerEpoch, bootEpoch;
  bool boot, valid, power, gap;
};
QueueHandle_t keyQueue = nullptr;
std::atomic<uint32_t> powerReleaseEpoch{0};
std::atomic<uint32_t> bootReleaseEpoch{0};
bool bootTargetPlaying = false;
uint32_t bootStarts = 0, bootCancels = 0;
uint32_t bootShorts = 0, bootHolds = 0, powerShorts = 0, powerStarts = 0, powerCancels = 0, powerFailures = 0;
uint8_t pmicOffSeconds = 0;
bool extendedPowerTiming = false;
int lastPowerOffSource = -1;
uint8_t *usbData = nullptr;
uint8_t *netData = nullptr;
PanelCanvas canvas;
uint16_t *pages[2][MaxPages]{};
struct PagePalette {
  uint16_t *colors = nullptr; // Interleaved dark/light RGB565 colour for each index.
  size_t capacity = 0;
  uint16_t count = 0;
};
PagePalette pagePalettes[2][MaxPages]{};
uint16_t *drawerSheet = nullptr, *drawerBackdrop = nullptr;
DrawerMotion drawer;
View drawerView = View::Settings;
PageSlide pageSlide;
PageTurnQueue queuedTurns;
std::atomic<uint32_t> inputEpoch{0};
uint32_t lastSlidePaint = 0, slideFrames = 0;
int drawnSlide = -1;
int drawnExtent = -1;
uint32_t lastDrawerPaint = 0, drawerFrames = 0;
uint8_t touchAddr = 0;
volatile uint32_t touchIrqs = 0, touchDrops = 0, touchErrors = 0;
TaskHandle_t touchTask = nullptr;
QueueHandle_t touchQueue = nullptr;
TouchHistory touchHistory;
struct TouchReport {
  uint32_t at, irq, epoch;
  int16_t x, y;
  uint8_t count, event, id;
  int16_t gesture;
  bool irqChanged, gap, ioError;
};

struct NetworkProfile {
  char ssid[33];
  char password[65];
  char key[33];
};
NetworkProfile profile{};
portMUX_TYPE profileMux = portMUX_INITIALIZER_UNLOCKED;
Preferences preferences;
bool storageReady = false;
httpd_handle_t server = nullptr;
uint32_t wifiAttempt = 0;
uint32_t networkRevision = 0;
std::atomic<bool> wifiMirrorRequested{false};
struct WifiJoin { char ssid[33], password[65]; uint32_t revision; };
QueueHandle_t wifiJoins = nullptr;
std::atomic_flag radioBusy = ATOMIC_FLAG_INIT;
bool scanPending = false, scanStarted = false, disableStaAfterScan = false;
constexpr size_t MaxScanAps = 32;
// Header, 32 UTF-8 SSID bytes rendered in hex, signed RSSI, auth bit and final NUL.
char scanReply[sizeof("SCAN 32\n") + MaxScanAps*(64 + sizeof("AP  -2147483648 1\n")-1)];
size_t scanReplySize = 0, scanReplySent = 0;
uint32_t scanReplyStarted = 0;

bool hasFrame = false;
uint32_t frameCount = 0;
uint32_t pageFrames[2][MaxPages]{};
PaintedPage lastPaint;
const char *stagedKind = "none", *displayKind = "none";
bool stagedLight = false, displayedLight = false;
struct DisplayPrefs {
  uint8_t brightness = 50, interval = 10, quarter = 0, lastInterval = 10, light = 0;
  uint8_t mouseSpeed = DefaultMouseSpeed;
  uint8_t scrollReversed = DefaultScrollReversed;
};
static_assert(sizeof(DisplayPrefs) == 7);
DisplayPrefs prefs;
bool needsPaint = true, sliderDirty = false, saveError = false;
int brightnessPreview = -1, intervalPreview = -1;
int displayedBrightness() { return brightnessPreview < 0 ? prefs.brightness : brightnessPreview; }
void applyPanelBrightness() { screen->setBrightness((displayedBrightness()*255+50)/100); }
void cancelSliderPreview() {
  if (brightnessPreview < 0 && intervalPreview < 0) return;
  if (brightnessPreview >= 0) {
    brightnessPreview = -1;
    applyPanelBrightness();
  }
  intervalPreview = -1;
  needsPaint = true;
}
int intervalOverride = -1;
uint8_t activeInterval() { return intervalOverride < 0 ? prefs.interval : uint8_t(intervalOverride); }
uint8_t displayedInterval() { return intervalPreview < 0 ? activeInterval() : uint8_t(intervalPreview); }
struct PageSpec { uint32_t generation = 0; uint8_t index = 0, count = 1, orientation = 0; };
PageSpec active;
uint8_t ready[2]{}, current = 0;
View view = View::Waiting;
DesktopLink desktop;
DesktopPath paintedLink = DesktopPath::None;
char boardId[13]{};
uint32_t lastReceive = 0;
uint32_t lastPageAt = 0;
uint32_t lastInfoPaint = 0;
uint32_t swipeCount = 0, tapCount = 0;
String shownIp;
const char *lastSource = "-";
const char *boardError = nullptr;

void stageUiFrame(uint16_t *pixels, const char *kind);
void switchAppView(View next, uint32_t now);
bool serviceSideKeys(uint32_t now);
void paintKeyFeedback(uint32_t now);
const char *remoteView(char *args, DesktopPath source);

bool readRegisters(uint8_t device, uint8_t reg, uint8_t *values, size_t count) {
  xSemaphoreTake(i2cLock, portMAX_DELAY);
  Wire.beginTransmission(device);
  Wire.write(reg);
  const bool ok = Wire.endTransmission(false) == 0 && Wire.requestFrom(device, count) == count;
  if (ok) for (size_t i = 0; i < count; ++i) values[i] = Wire.read();
  xSemaphoreGive(i2cLock);
  return ok;
}

bool readReg(uint8_t device, uint8_t reg, uint8_t &value) {
  return readRegisters(device, reg, &value, 1);
}

bool writeRegisters(uint8_t device, uint8_t reg, const uint8_t *values, size_t count) {
  xSemaphoreTake(i2cLock, portMAX_DELAY);
  Wire.beginTransmission(device);
  Wire.write(reg);
  const bool queued = Wire.write(values, count) == count;
  const bool ok = Wire.endTransmission() == 0 && queued;
  xSemaphoreGive(i2cLock);
  return ok;
}

bool writeReg(uint8_t device, uint8_t reg, uint8_t value) {
  return writeRegisters(device,reg,&value,1);
}

bool probe(uint8_t address) {
  Wire.beginTransmission(address);
  return Wire.endTransmission() == 0;
}

uint32_t sampleSidePins(uint32_t now) {
  static uint32_t previousSample = 0;
  static bool wasHeld = false, bootWasHeld = false;
  constexpr uint32_t periodMs = 10;
  const uint32_t elapsed = now - previousSample;
  if (elapsed < periodMs) return periodMs - elapsed;
  previousSample = now;
  uint8_t pins = 0;
  const bool valid = readReg(Expander, 0, pins);
  const bool power = valid && (pins & PowerKeyBit);
  const bool boot = digitalRead(BootButtonPin) == LOW;
  const bool held = power && !boot;
  const bool bootHeld = boot && !power;
  if (wasHeld && !held) ++powerReleaseEpoch;
  if (bootWasHeld && !bootHeld) ++bootReleaseEpoch;
  wasHeld = held;
  bootWasHeld = bootHeld;
  KeySample sample{millis(), powerReleaseEpoch.load(), bootReleaseEpoch.load(), boot, valid, power, false};
  if (xQueueSend(keyQueue, &sample, 0) != pdTRUE) {
    xQueueReset(keyQueue);
    sample.gap = true;
    sample.powerEpoch = ++powerReleaseEpoch;
    sample.bootEpoch = ++bootReleaseEpoch;
    xQueueSend(keyQueue, &sample, 0);
  }
  return periodMs;
}

void ARDUINO_ISR_ATTR onTouch() {
  ++touchIrqs;
  if (touchTask) {
    BaseType_t woken = pdFALSE;
    vTaskNotifyGiveFromISR(touchTask, &woken);
    if (woken) portYIELD_FROM_ISR();
  }
}

// The sample clock and the display refresh clock must be independent. In
// particular, a quarter-turned full frame can take longer than a short stroke.
void captureTouch(void *) {
  bool previousDown = false;
  ContactEpoch contactEpoch;
  uint32_t lastIrq = 0;
  TouchSampling sampling(digitalRead(21) == LOW);
  for (;;) {
    // Sample the keys on every pass, including idle and failed touch reads.
    // After an IRQ wakes the wait, read the touch IC before another I2C slave.
    const uint32_t nextKeyMs = sampleSidePins(millis());
    const uint32_t waitMs = std::min(nextKeyMs, sampling.waitMs());
    ulTaskNotifyTake(pdTRUE, std::max(TickType_t(1),pdMS_TO_TICKS(waitMs)));
    const uint32_t irq = touchIrqs;
    if (!sampling.shouldRead(irq)) continue;
    const bool edge = irq != lastIrq;
    const uint32_t epoch = inputEpoch.load();
    TouchReport raw{millis(),irq,epoch,-1,-1,0,3,0xff,-1,edge,false,false};
    uint8_t point[5];
    if (!readRegisters(touchAddr, 0x02, point, sizeof(point))) {
      ++touchErrors;
      if (!sampling.lostContact(raw.at)) continue;
      raw.ioError = true;
    } else {
      raw.count = point[0] & 15;
      uint8_t xh = point[1], xl = point[2], yh = point[3], yl = point[4];
      raw.x = ((xh & 15)<<8) | xl;
      raw.y = ((yh & 15)<<8) | yl;
      raw.id = yh >> 4;
      raw.event = xh >> 6;
    }
    raw.epoch = contactEpoch.report(epoch, raw.count, raw.event, raw.ioError);
    if (!raw.ioError) sampling.received(raw.at, contactEpoch.down);
    bool down = raw.count == 1 && (raw.event == 0 || raw.event == 2) &&
                raw.x >= 0 && raw.x < Width && raw.y >= 0 && raw.y < Height;
    lastIrq = irq;
    if (!down && !previousDown && !edge) continue;
    if (!down && !raw.ioError) {
      uint8_t value;
      // The Waveshare FT3168 driver exposes D3 in its separate gesture mode.
      // Only observe the register; changing D0 would alter normal tracking.
      if (readReg(touchAddr,touchAddr == 0x38 ? 0xd3 : 0x01,value)) raw.gesture = value;
    }
    previousDown = down;
    if (xQueueSend(touchQueue,&raw,0) != pdTRUE) {
      ++touchDrops;
      xQueueReset(touchQueue);
      raw.gap = true;
      xQueueSend(touchQueue,&raw,0);
    }
  }
}

bool beginScreen() {
  Wire.begin(15, 14);
  uint8_t pins, direction, polarity;
  // TCA9554 output and configuration latches. Preserve unrelated EXIOs.
  if (!readReg(Expander, 1, pins) || !readReg(Expander, 3, direction) ||
      !writeReg(Expander, 1, pins & ~7U) || !writeReg(Expander, 3, (direction & ~7U) | PowerKeyBit)) return false;
  if (!readReg(Expander, 2, polarity) ||
      ((polarity & PowerKeyBit) && !writeReg(Expander, 2, polarity & ~PowerKeyBit))) return false;
  delay(20);
  if (!writeReg(Expander, 1, pins | 7U)) return false;
  delay(30);
  for (int attempt = 0; attempt < 30 && !touchAddr; ++attempt) {
    if (probe(0x15)) touchAddr = 0x15;
    else if (probe(0x38)) touchAddr = 0x38;
    else delay(15);
  }
  if (!touchAddr) return false;
  screen = touchAddr == 0x15 ? static_cast<Arduino_OLED *>(&revised) : &original;
  if (!screen->begin()) {
    screen = nullptr;
    return false;
  }
  screen->setBrightness((prefs.brightness * 255 + 50) / 100);
  screen->setTextWrap(false);
  pinMode(21, INPUT_PULLUP);
  attachInterrupt(21, onTouch, FALLING);
  return true;
}

String boardIp() {
  return WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString() : "-";
}

// Legacy clients only send one RGB565 image. New clients provide both exact
// semantic palettes; only legacy frames use this approximate transformation.
constexpr auto makeLightTable() {
  std::array<uint16_t,65536> table{};
  for (unsigned i=0; i<table.size(); ++i) table[i] = light565(i);
  return table;
}
constexpr auto lightTable = makeLightTable();
SheetInputs sheetInputs(const char *ip) {
  SheetInputs state{prefs.quarter, prefs.light, uint8_t(displayedBrightness()), displayedInterval(), uint8_t(saveError),
                    desktop.current(millis()), {}};
  snprintf(state.ip, sizeof(state.ip), "%s", ip);
  state.clockMinute = boardTelemetry.minuteOfDay();
  state.batteryPercent = boardTelemetry.batteryPercent();
  state.charging = boardTelemetry.charging();
  return state;
}

uint32_t sheetStamp(const SheetInputs &state) {
  return esp_rom_crc32_le(0, reinterpret_cast<const uint8_t *>(&state), sizeof(state));
}

void renderLocal(View localView, const String &ip) {
  const auto state = sheetInputs(ip.c_str());
  LocalArt{canvas, state}.render(localView, boardError, mouseKeys.wheel(), mouseReady,
                                !mouseAvailable, mouseWired, prefs.mouseSpeed);
}
uint16_t *pagePixels(uint8_t index, uint16_t *output) {
  uint8_t o = prefs.quarter % 2;
  uint8_t srcOrientation = pageSource(index, o, ready);
  if (!(ready[srcOrientation] & (1 << index))) return nullptr;
  uint16_t *src = pages[srcOrientation][index];
  const auto &pal = pagePalettes[srcOrientation][index];
  const bool legacyLight = !pal.count && prefs.light && luma565(src[0]) < 132;
  if (!prefs.quarter && srcOrientation == o) {
    if (!pal.count && !legacyLight) return src;
  } else {
    orientPage(output, src, srcOrientation != 0, prefs.quarter, src[0]);
    src = output;
  }
  if (pal.count) {
    const uint16_t *column = pal.colors + prefs.light;
    for (size_t i=0; i<Pixels; ++i) output[i] = column[2u*src[i]];
  } else if (legacyLight) {
    for (size_t i=0; i<Pixels; ++i) output[i] = lightTable[src[i]];
  }
  return output;
}

void cancelPageSlide() {
  if (pageSlide.motion.phase != DrawerPhase::Idle) needsPaint = true;
  pageSlide.motion.phase = DrawerPhase::Idle;
  queuedTurns.clear();
  drawnSlide = -1;
}

bool freezePage(uint8_t index, uint16_t *snapshot) {
  const bool painted = view == View::Data && basePixels && !needsPaint && !fullFramePending &&
      !strcmp(displayKind,"data") && displayedLight == prefs.light && lastPaint.quarter == prefs.quarter &&
      lastPaint.generation == active.generation && lastPaint.page == index &&
      lastPaint.frame == pageFrames[pageSource(index,prefs.quarter%2,ready)][index];
  uint16_t *source = painted ? basePixels : pagePixels(index, snapshot);
  if (source && source != snapshot) memcpy(snapshot, source, Pixels*sizeof(uint16_t));
  return source != nullptr;
}

void captureDrawerLayers(uint32_t now) {
  const uint32_t started = micros();
  frozenValid = false;
  cancelPageSlide();
  const String ip = boardIp();
  // Paint straight into each frozen layer. Keep the displayed base intact
  // while constructing a transition, including the user's current settings.
  if (view == drawerView && !needsPaint && !sliderDirty && basePixels &&
      !strcmp(displayKind,viewName(drawerView)) && displayedLight == prefs.light && mirror.quarter == prefs.quarter && ip == shownIp) {
    memcpy(drawerSheet, basePixels, Pixels*sizeof(uint16_t));
  } else {
    std::swap(canvas.buffer, drawerSheet);
    renderLocal(drawerView, ip);
    std::swap(canvas.buffer, drawerSheet);
  }
  const bool hasPage = hasFrame && online(desktop.current(now)) && freezePage(current, drawerBackdrop);
  if (!hasPage) {
    std::swap(canvas.buffer, drawerBackdrop);
    renderLocal(View::Waiting, ip);
    std::swap(canvas.buffer, drawerBackdrop);
  }
  drawnExtent = -1;
  const char *kind = drawerView == View::Functions ? "functions" : "drawer";
  frozenMotion = {kind, 0, 0, hasPage ? int(current) : -1, -1, pixelCrc(drawerBackdrop), pixelCrc(drawerSheet)};
  frozenValid = true;
  prepareUs = micros()-started;
}

void paintDrawer() {
  const uint32_t started = micros();
  const DrawerStrip s = drawerView == View::Functions ? drawerStripBottom(prefs.quarter,drawer.position)
                                                       : drawerStrip(prefs.quarter,drawer.position);
  if (s.width == Width) {
    const int first = s.dy*Width, count = s.height*Width, end = first+count;
    memcpy(canvas.buffer, drawerBackdrop, first*sizeof(uint16_t));
    memcpy(canvas.buffer+first, drawerSheet+s.sy*Width, count*sizeof(uint16_t));
    memcpy(canvas.buffer+end, drawerBackdrop+end, (Pixels-end)*sizeof(uint16_t));
  } else {
    for (int y=0; y<Height; ++y) {
      int row = y*Width, end = s.dx+s.width;
      memcpy(canvas.buffer+row, drawerBackdrop+row, s.dx*sizeof(uint16_t));
      memcpy(canvas.buffer+row+s.dx, drawerSheet+row+s.sx, s.width*sizeof(uint16_t));
      memcpy(canvas.buffer+row+end, drawerBackdrop+row+end, (Width-end)*sizeof(uint16_t));
    }
  }
  stageUiFrame(canvas.buffer, "transition");
  composeUs = micros()-started;
  drawnExtent = drawer.position;
  ++drawerFrames;
}

// Called under uiLock by accepted frames and explicit desktop synchronization.
void desktopActive(DesktopPath source, uint32_t now) {
  desktop.contact(source, now);
  if (wakeCachedPage(view, hasFrame)) {
    lastPageAt = now;
    needsPaint = true;
  }
}
const char *submitFrame(const uint8_t *data, size_t length, DesktopPath source, PageSpec spec) {
  if (boardError) return boardError;
  ThemedPacket packet;
  if (!parsePagePacket(data,length,packet)) return "RLE";
  xSemaphoreTake(uiLock, portMAX_DELAY);
  const bool changed = !hasFrame || active.generation != spec.generation || active.count != spec.count;
  if (changed && spec.index != 0) { xSemaphoreGive(uiLock); return "GEN"; }
  auto &pal = pagePalettes[spec.orientation][spec.index];
  if (packet.count > pal.capacity) {
    const size_t capacity = (size_t(packet.count)+63) & ~size_t(63);
    auto *replacement = static_cast<uint16_t *>(ps_realloc(pal.colors,4*capacity));
    if (!replacement) { xSemaphoreGive(uiLock); return "PSRAM"; }
    pal.colors = replacement;
    pal.capacity = capacity;
  }
  if (changed) {
    if (!appView(view)) ++inputEpoch;
    cancelPageSlide();
    ready[0] = ready[1] = 0;
    for (auto &axis : pagePalettes) for (auto &previous : axis) {
      if (&previous == &pal) continue;
      free(previous.colors);
      previous = {};
    }
    current = 0;
    active = spec;
    lastPageAt = millis();
  }
  pal.count = packet.count;
  for (size_t i=0; i<2u*packet.count; ++i) pal.colors[i] = readWord(packet.table+2*i);
  decodeFrame(packet.raster, packet.length, pages[spec.orientation][spec.index]);
  ready[spec.orientation] |= 1 << spec.index;
  hasFrame = true;
  pageFrames[spec.orientation][spec.index] = ++frameCount;
  lastSource = source == DesktopPath::Usb ? "USB" : "Wi-Fi";
  lastReceive = millis();
  desktopActive(source,lastReceive);
  if (view == View::Data && spec.index == current && spec.orientation == pageSource(current,prefs.quarter%2,ready))
    needsPaint = true;
  xSemaphoreGive(uiLock);
  return nullptr;
}

int nibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

bool isHex(const char *text) {
  while (*text) if (nibble(*text++) < 0) return false;
  return true;
}

bool fromHex(const char *hex, char *dest, size_t capacity) {
  const size_t n = strlen(hex);
  if (!n || n % 2 || n / 2 >= capacity) return false;
  for (size_t i = 0; i < n; i += 2) {
    int high = nibble(hex[i]), low = nibble(hex[i + 1]);
    if (high < 0 || low < 0 || (high == 0 && low == 0)) return false;
    dest[i / 2] = char(high * 16 + low);
  }
  dest[n / 2] = '\0';
  return true;
}

void wifiJoinWorker(void *) {
  WifiJoin request{};
  uint32_t appliedRevision = 0;
  for (;;) {
    xQueueReceive(wifiJoins, &request, portMAX_DELAY);
    while (radioBusy.test_and_set()) vTaskDelay(pdMS_TO_TICKS(40));
    // Replace an older retry with the latest USB provisioning request, including
    // one that arrived while a passive scan had exclusive use of the radio.
    WifiJoin newer{};
    if (xQueueReceive(wifiJoins, &newer, 0) == pdTRUE) request = newer;
    const bool replace = appliedRevision != request.revision;
    if (replace || WiFi.status() != WL_CONNECTED) {
      WiFi.mode(WIFI_STA);
      WiFi.setAutoReconnect(true);
      if (replace) WiFi.disconnect(false, false);
      WiFi.begin(request.ssid, request.password[0] ? request.password : nullptr);
      appliedRevision = request.revision;
    }
    radioBusy.clear();
  }
}
bool connectWifi() {
  wifiAttempt = millis();
  if (!wifiJoins) {
    wifiJoins = xQueueCreate(1,sizeof(WifiJoin));
    if (!wifiJoins) return false;
    if (xTaskCreate(wifiJoinWorker,"wifi-join",4096,nullptr,1,nullptr) != pdPASS) {
      vQueueDelete(wifiJoins);
      wifiJoins = nullptr;
      return false;
    }
  }
  WifiJoin request{};
  memcpy(request.ssid, profile.ssid, sizeof(request.ssid));
  memcpy(request.password, profile.password, sizeof(request.password));
  request.revision = networkRevision;
  return xQueueOverwrite(wifiJoins, &request) == pdTRUE;
}

const char *configureWifi(char *args) {
  char *context = nullptr;
  char *ssid = strtok_r(args, " ", &context);
  char *password = strtok_r(nullptr, " ", &context);
  char *key = strtok_r(nullptr, " ", &context);
  NetworkProfile candidate{};
  if (!ssid || !password || !key || strtok_r(nullptr, " ", &context) ||
      !fromHex(ssid, candidate.ssid, sizeof(candidate.ssid)) ||
      strlen(key) != 32 || !isHex(key)) return "WIFI";
  if (strcmp(password, "-") != 0) {
    if (!fromHex(password, candidate.password, sizeof(candidate.password))) return "PASSWORD";
    size_t n = strlen(candidate.password);
    if (n < 8 || (n == 64 && !isHex(candidate.password))) return "PASSWORD";
  }
  memcpy(candidate.key, key, sizeof(candidate.key));
  // Store all three fields as one NVS blob so power loss cannot mix profiles.
  if (!storageReady || preferences.putBytes("network", &candidate, sizeof(candidate)) != sizeof(candidate)) return "NVS";
  if (strcmp(profile.ssid,candidate.ssid) || strcmp(profile.password,candidate.password)) ++networkRevision;
  portENTER_CRITICAL(&profileMux);
  profile = candidate;
  portEXIT_CRITICAL(&profileMux);
  return connectWifi() ? nullptr : "MEMORY";
}

bool numeric(const char *text, uint32_t maximum, uint32_t &result) {
  if (!text || !*text || strlen(text) > 10 || strspn(text, "0123456789") != strlen(text)) return false;
  errno = 0;
  unsigned long n = strtoul(text, nullptr, 10);
  if (errno || n > maximum) return false;
  result = n;
  return true;
}
bool validInterval(unsigned n) {
  return n <= 60;
}
bool makePage(const char *gen, const char *index, const char *count, const char *axis, PageSpec &spec) {
  uint32_t g, i, n;
  if (!numeric(gen, UINT32_MAX, g) || !numeric(index, MaxPages-1, i) ||
      !numeric(count, MaxPages, n) || !n || i >= n ||
      !axis || (strcmp(axis,"P") && strcmp(axis,"L"))) return false;
  spec = {g, static_cast<uint8_t>(i), static_cast<uint8_t>(n), static_cast<uint8_t>(*axis == 'L')};
  return true;
}
// Caller holds uiLock. Apply and persist the settings as one record.
const char *storePrefs(DisplayPrefs next, bool setInterval) {
  if (next.interval) next.lastInterval = next.interval;
  const bool changed = memcmp(&next, &prefs, sizeof(next)) != 0;
  if (changed && (!storageReady || preferences.putBytes("display", &next, sizeof(next)) != sizeof(next))) {
    saveError = true;
    needsPaint = true;
    return "NVS";
  }
  if (setInterval) intervalOverride = -1;
  const bool rotated = next.quarter != prefs.quarter;
  const bool themed = next.light != prefs.light;
  if (next.scrollReversed != prefs.scrollReversed) mouseStroke.resetWheel();
  prefs = next;
  saveError = false;
  applyPanelBrightness();
  if (rotated || themed) {
    ++inputEpoch;
    cancelPageSlide();
    drawer.phase = DrawerPhase::Idle;
    canvas.setRotation(prefs.quarter);
  }
  needsPaint = true;
  lastPageAt = millis();
  return nullptr;
}
const char *parseSettings(char *cmd, DesktopPath source) {
  if (boardError || !screen) return boardError ? boardError : "DISPLAY";
  char *p = nullptr;
  const char *b = strtok_r(cmd, " ", &p), *i = strtok_r(nullptr, " ", &p), *a = strtok_r(nullptr, " ", &p);
  const char *theme = strtok_r(nullptr, " ", &p);
  const char *speed = strtok_r(nullptr, " ", &p);
  const char *scroll = strtok_r(nullptr, " ", &p);
  uint32_t brightness = 0, interval = 0, angle = 0, mouseSpeed = 0, scrollReversed = 0;
  if (!b || !i || strtok_r(nullptr, " ", &p)) return "SETTINGS";
  if (strcmp(b,"-") && (!numeric(b,100,brightness) || brightness < 10)) return "SETTINGS";
  if (strcmp(i,"-") && (!numeric(i,60,interval) || !validInterval(interval))) return "SETTINGS";
  if (a && strcmp(a,"-") && (!numeric(a,270,angle) || angle % 90)) return "SETTINGS";
  if (theme && strcmp(theme,"dark") && strcmp(theme,"light") && strcmp(theme,"-")) return "SETTINGS";
  if (speed && strcmp(speed,"-") && (!numeric(speed,5,mouseSpeed) || mouseSpeed < 1)) return "SETTINGS";
  if (scroll && strcmp(scroll,"-") && !numeric(scroll,1,scrollReversed)) return "SETTINGS";
  xSemaphoreTake(uiLock, portMAX_DELAY);
  DisplayPrefs next = prefs;
  if (strcmp(b,"-")) next.brightness = brightness;
  if (strcmp(i,"-")) next.interval = interval;
  if (a && strcmp(a,"-")) next.quarter = angle / 90;
  if (theme && strcmp(theme,"-")) next.light = !strcmp(theme,"light");
  if (mouseSpeed) next.mouseSpeed = mouseSpeed;
  if (scroll && strcmp(scroll,"-")) next.scrollReversed = scrollReversed;
  const char *error = storePrefs(next, strcmp(i,"-") != 0);
  const bool changingSlider = (brightnessPreview >= 0 && strcmp(b,"-")) ||
                              (intervalPreview >= 0 && strcmp(i,"-"));
  if (!error && (brightnessPreview >= 0 || intervalPreview >= 0) &&
      (changingSlider || (a && strcmp(a,"-")) || (theme && strcmp(theme,"-")))) {
    ++inputEpoch;
    cancelSliderPreview();
  }
  if (!error) desktopActive(source,millis());
  xSemaphoreGive(uiLock);
  return error;
}
void settingsLine(char *out, size_t n) {
  xSemaphoreTake(uiLock, portMAX_DELAY);
  snprintf(out, n, "SETTINGS %u %u %u %u\n", prefs.brightness, activeInterval(), current, prefs.quarter*90);
  xSemaphoreGive(uiLock);
}
bool setPanelClock(const char *digits) {
  xSemaphoreTake(uiLock,portMAX_DELAY);
  const int before = boardTelemetry.minuteOfDay();
  const bool ok = boardTelemetry.setClock(digits,millis(),readRegisters,writeRegisters);
  if (view == View::Settings && before != boardTelemetry.minuteOfDay()) needsPaint = true;
  xSemaphoreGive(uiLock);
  return ok;
}
void syncLine(char *out, size_t n, DesktopPath source) {
  xSemaphoreTake(uiLock, portMAX_DELAY);
  desktopActive(source,millis());
  snprintf(out, n, "SYNC/1 %lu %u %u %u %u %u %u %u\n",
           static_cast<unsigned long>(active.generation), hasFrame ? active.count : 0, ready[0], ready[1],
           prefs.brightness, activeInterval(), current, prefs.quarter*90);
  xSemaphoreGive(uiLock);
}
void statusLine(char *out, size_t n) {
  const String ip = boardIp();
  wifi_ps_type_t sleep;
  const int wifiPower = esp_wifi_get_ps(&sleep) == ESP_OK ? int(sleep) : -1;
  xSemaphoreTake(uiLock, portMAX_DELAY);
  const uint32_t now = millis();
  snprintf(out, n,
           "STATUS %s ID=%s LINK=%s LINKAGE=%lu PSRAM=%u FRAMES=%lu VIA=%s ERROR=%s PAGE=%u/%u READY=%u,%u VIEW=%s SWIPES=%lu TAPS=%lu FREE=%u DRAWFRAMES=%lu "
           "DISPLAY=%s PAINTS=%lu SHOWGEN=%lu SHOWPAGE=%u SHOWFRAME=%lu GEN=%lu RXAGE=%lu IP=%s SHOWROT=%u ROT=%u THEME=%s SHOWTHEME=%s MIRROR=%lu PALETTE=1 SCENE=1 SETLAYER=1 SETSTAMP=%lu WIFIPS=%d MOUSESPEED=%u SCROLLREV=%u INTSLIDER=1 CLOCK=1 CLOCKMIN=%d BATTERY=%d CHARGING=%d\n",
           touchAddr == 0x15 ? "CO5300" : touchAddr == 0x38 ? "SH8601" : "UNKNOWN",
           boardId[0] ? boardId : "-", linkName(desktop.current(now)), (unsigned long)desktop.age(now),
           unsigned(ESP.getPsramSize()), (unsigned long)frameCount, lastSource, boardError ? boardError : "-",
           current+1, active.count, ready[0], ready[1], viewName(view),
           (unsigned long)swipeCount, (unsigned long)tapCount, unsigned(ESP.getFreePsram()), (unsigned long)drawerFrames,
           displayKind, (unsigned long)lastPaint.count, (unsigned long)lastPaint.generation, lastPaint.page, (unsigned long)lastPaint.frame,
           (unsigned long)active.generation, (unsigned long)(hasFrame ? millis()-lastReceive : 0), ip.c_str(),
           lastPaint.rotationDegrees(), unsigned(prefs.quarter)*90, prefs.light ? "light" : "dark", displayedLight ? "light" : "dark",
           (unsigned long)mirror.revision,(unsigned long)sheetStamp(sheetInputs(ip.c_str())),wifiPower,prefs.mouseSpeed,prefs.scrollReversed,
           int(boardTelemetry.minuteOfDay()),int(boardTelemetry.batteryPercent()),int(boardTelemetry.charging()));
  xSemaphoreGive(uiLock);
}

// Reuse each transport's receive buffer while it is sending the immutable
// response. Both protocols forbid interleaving a new command with its reply.
const char *mirrorPacket(uint32_t since, uint8_t *buffer, const uint8_t *&start, size_t &length) {
  if (!buffer || !mirror.pixels) return "MEMORY";
  constexpr size_t prefix = 96;
  char header[prefix];
  xSemaphoreTake(mirrorLock, portMAX_DELAY);
  if (!mirror.revision) { xSemaphoreGive(mirrorLock); return "NOTREADY"; }
  const auto frame = mirror;
  const uint32_t startPack = micros();
  const size_t bytes = since == frame.revision ? 0 :
      packMirror(frame.pixels, Pixels, buffer+prefix, MaxPayload-prefix);
  if (bytes) packUs.store(micros()-startPack);
  xSemaphoreGive(mirrorLock);
  if (!bytes && since != frame.revision) return "LENGTH";
  const int n = snprintf(header,sizeof(header),"MIRROR/1 %lu %u %lu %u %u %s %s %u\n",
                         (unsigned long)frame.revision, frame.quarter*90, (unsigned long)frame.generation,
                         frame.page, frame.count, frame.surface, frame.light ? "light" : "dark", unsigned(bytes));
  if (n < 1 || size_t(n) >= sizeof(header)) return "LENGTH";
  start = buffer+prefix-n;
  memcpy(buffer+prefix-n, header, n);
  length = n+bytes;
  return nullptr;
}

bool sceneLine(char *out, size_t capacity) {
  if (!mirror.pixels) return false;
  xSemaphoreTake(mirrorLock, portMAX_DELAY);
  if (!mirror.revision) { xSemaphoreGive(mirrorLock); return false; }
  if (mirror.crcRevision != mirror.revision) {
    mirror.crc = pixelCrc(mirror.pixels);
    mirror.crcRevision = mirror.revision;
  }
  const auto frame = mirror;
  xSemaphoreGive(mirrorLock);
  const auto &m = frame.motion;
  const int n = snprintf(out, capacity,
      "SCENE/1 %lu %lu %lu %u %u %u %s %s %lu %s %d %d %d %d %lu %lu %d\n",
      (unsigned long)bootId, (unsigned long)frame.revision, (unsigned long)frame.generation,
      frame.page, frame.count, frame.quarter*90, frame.light ? "light" : "dark",
      frame.surface, (unsigned long)frame.crc, m.kind, m.extent, m.direction, m.fromPage,
      m.toPage, (unsigned long)m.fromCrc, (unsigned long)m.toCrc, int(frame.overlay));
  return n > 0 && size_t(n) < capacity;
}

void perfLine(char *out, size_t size) {
  xSemaphoreTake(uiLock, portMAX_DELAY);
  snprintf(out,size,"PERF/1 PREP=%lu COMPOSE=%lu OLED=%lu SHADOW=%lu RLE=%lu\n",
           (unsigned long)prepareUs, (unsigned long)composeUs, (unsigned long)oledUs,
           (unsigned long)shadowUs, (unsigned long)packUs.load());
  xSemaphoreGive(uiLock);
}

const char *layerPacket(uint32_t crc, uint8_t *buffer, const uint8_t *&start, size_t &length) {
  if (!buffer) return "MEMORY";
  constexpr size_t prefix = 48;
  xSemaphoreTake(uiLock, portMAX_DELAY);
  const uint16_t *layer = nullptr;
  if (frozenValid) {
    if (frozenMotion.fromCrc == crc) layer = drawerBackdrop;
    else if (frozenMotion.toCrc == crc) layer = drawerSheet;
  }
  if (!layer) { xSemaphoreGive(uiLock); return "LAYER"; }
  const auto size = packMirror(layer, Pixels, buffer+prefix, MaxPayload-prefix);
  xSemaphoreGive(uiLock);
  char header[prefix];
  const int n = snprintf(header, sizeof(header), "LAYER/1 %lu %u\n", (unsigned long)crc, unsigned(size));
  if (!size || n < 1 || size_t(n) >= prefix) return "LENGTH";
  start = buffer+prefix-n;
  memcpy(buffer+prefix-n, header, n);
  length = n+size;
  return nullptr;
}

struct SheetCache { bool valid = false; uint32_t stamp = 0, crc = 0; };
// Each worker owns its cache and transport buffer until the reply completes.
SheetCache netSheet, usbSheet;
const char *settingsLayerPacket(bool conditional, uint32_t since, SheetCache &cache,
                                uint8_t *buffer, const uint8_t *&start, size_t &length) {
  if (!buffer) return "MEMORY";
  const String ip = boardIp();
  xSemaphoreTake(uiLock, portMAX_DELAY);
  const auto state = sheetInputs(ip.c_str());
  xSemaphoreGive(uiLock);
  const uint32_t stamp = sheetStamp(state);
  const bool sendPixels = !conditional || stamp != since;
  size_t bytes = 0;
  constexpr size_t prefix = 96;
  constexpr size_t rasterBytes = Pixels*sizeof(uint16_t);
  // Pack forwards into the independent transport buffer. Its raw raster
  // starts far enough ahead for the worst-case literal header expansion.
  static_assert(MaxPayload % alignof(uint16_t) == 0);
  static_assert(MaxPayload-rasterBytes > prefix+(Pixels+127)/128+1);
  if (sendPixels || !cache.valid || cache.stamp != stamp) {
    PanelCanvas art;
    art.buffer = reinterpret_cast<uint16_t *>(buffer+MaxPayload-rasterBytes);
    art.setRotation(state.quarter);
    art.setTextWrap(false);
    LocalArt{art,state}.render(View::Settings);
    cache = {true, stamp, pixelCrc(art.buffer)};
    if (sendPixels) {
      bytes = packMirror(art.buffer, Pixels, buffer+prefix, MaxPayload-prefix);
      if (!bytes) return "LENGTH";
    }
  }
  char header[prefix];
  const int n = snprintf(header,sizeof(header),"SETLAYER/1 %lu %u %s %u %u %lu %lu %u\n",
                         (unsigned long)bootId, state.quarter*90, state.light ? "light" : "dark",
                         state.brightness, state.interval, (unsigned long)stamp, (unsigned long)cache.crc, unsigned(bytes));
  if (n < 1 || size_t(n) >= prefix) return "LENGTH";
  start = buffer+prefix-n;
  memcpy(buffer+prefix-n, header, n);
  length = n+bytes;
  return nullptr;
}

esp_err_t httpError(httpd_req_t *req, const char *status, const char *reason) {
  httpd_resp_set_status(req, status);
  httpd_resp_set_type(req, "text/plain");
  httpd_resp_sendstr(req, reason);
  return ESP_FAIL;  // drop socket, also discarding unread request bytes
}

bool authorized(httpd_req_t *req) {
  char target[sizeof(boardId)];
  const esp_err_t result = httpd_req_get_hdr_value_str(req, "X-Panel-Device", target, sizeof(target));
  if (result != ESP_ERR_NOT_FOUND && (result != ESP_OK || !boardId[0] || strcasecmp(boardId,target))) return false;
  char key[33];
  if (httpd_req_get_hdr_value_str(req, "X-Panel-Key", key, sizeof(key)) != ESP_OK)
    return false;
  char expected[sizeof(profile.key)];
  portENTER_CRITICAL(&profileMux);
  memcpy(expected, profile.key, sizeof(expected));
  portEXIT_CRITICAL(&profileMux);
  return strlen(key) == 32 && strcasecmp(expected, key) == 0;
}
esp_err_t receiveHttp(httpd_req_t *req) {
  if (!authorized(req)) return httpError(req, "403 Forbidden", "ERR KEY\n");
  PageSpec spec;
  const char *fields[] = {"X-Panel-Generation", "X-Panel-Page", "X-Panel-Pages", "X-Panel-Orientation"};
  char values[4][16]{};
  int found = 0;
  for (int i=0; i<4; ++i) {
    if (!httpd_req_get_hdr_value_len(req, fields[i])) continue;
    if (httpd_req_get_hdr_value_str(req, fields[i], values[i], sizeof(values[i])) != ESP_OK)
      return httpError(req, "400 Bad Request", "ERR PAGE\n");
    found++;
  }
  if (found && (found != 4 || !makePage(values[0],values[1],values[2],values[3],spec)))
    return httpError(req, "400 Bad Request", "ERR PAGE\n");
  char media[40];
  if (httpd_req_get_hdr_value_str(req, "Content-Type", media, sizeof(media)) != ESP_OK ||
      strcasecmp(media, "application/octet-stream") != 0)
    return httpError(req, "415 Unsupported Media Type", "ERR TYPE\n");
  if (!req->content_len || req->content_len > MaxPayload)
    return httpError(req, "413 Content Too Large", "ERR LENGTH\n");
  if (boardError || !netData) return httpError(req, "503 Service Unavailable", boardError ? boardError : "PSRAM");
  size_t received = 0;
  const uint32_t start = millis();
  while (received < req->content_len) {
    if (millis() - start > 30000) return httpError(req, "408 Request Timeout", "ERR TIMEOUT\n");
    int n = httpd_req_recv(req, reinterpret_cast<char *>(netData + received),
                           std::min(size_t(4096), req->content_len - received));
    if (n <= 0) return httpError(req, "408 Request Timeout", "ERR TIMEOUT\n");
    received += n;
  }
  if (const char *error = submitFrame(netData, received, DesktopPath::Wifi, spec))
    return httpError(req, "400 Bad Request", error);
  httpd_resp_set_type(req, "text/plain");
  return httpd_resp_sendstr(req, "OK\n");
}
esp_err_t handleControl(httpd_req_t *req) {
  if (!authorized(req)) return httpError(req, "403 Forbidden", "ERR KEY\n");
  httpd_resp_set_type(req, "text/plain");
  if (!strcmp(req->uri, "/caps3")) return httpd_resp_sendstr(req, "CAPS/3 PAGES 8\n");
  if (!strcmp(req->uri, "/caps")) return httpd_resp_sendstr(req, "CAPS/2 PAGES\n");
  if (!strcmp(req->uri, "/status")) {
    char status[640];
    statusLine(status,sizeof(status));
    return httpd_resp_sendstr(req,status);
  }
  if (!strcmp(req->uri, "/scene")) {
    wifiMirrorRequested.store(true);
    char scene[192];
    if (!sceneLine(scene,sizeof(scene))) return httpError(req,"503 Service Unavailable","ERR NOTREADY\n");
    return httpd_resp_sendstr(req,scene);
  }
  if (!strcmp(req->uri, "/perf")) {
    char perf[128];
    perfLine(perf,sizeof(perf));
    return httpd_resp_sendstr(req,perf);
  }
  if (!strcmp(req->uri, "/layer")) {
    char value[12];
    uint32_t crc;
    if (httpd_req_get_hdr_value_str(req,"X-Panel-CRC",value,sizeof(value)) != ESP_OK || !numeric(value,UINT32_MAX,crc))
      return httpError(req,"400 Bad Request","ERR CRC\n");
    const uint8_t *packet = nullptr;
    size_t size = 0;
    if (const char *error = layerPacket(crc,netData,packet,size)) {
      if (!strcmp(error,"LAYER")) return httpError(req,"404 Not Found","ERR LAYER\n");
      return httpError(req,"503 Service Unavailable","ERR MEMORY\n");
    }
    httpd_resp_set_type(req,"application/octet-stream");
    return httpd_resp_send(req,reinterpret_cast<const char *>(packet),size);
  }
  if (!strcmp(req->uri, "/settings-layer")) {
    const bool conditional = httpd_req_get_hdr_value_len(req,"X-Panel-Stamp") != 0;
    char value[12];
    uint32_t since = 0;
    if (conditional && (httpd_req_get_hdr_value_str(req,"X-Panel-Stamp",value,sizeof(value)) != ESP_OK ||
                        !numeric(value,UINT32_MAX,since))) return httpError(req,"400 Bad Request","ERR STAMP\n");
    const uint8_t *packet = nullptr;
    size_t size = 0;
    if (settingsLayerPacket(conditional,since,netSheet,netData,packet,size))
      return httpError(req,"503 Service Unavailable","ERR SETLAYER\n");
    httpd_resp_set_type(req,"application/octet-stream");
    return httpd_resp_send(req,reinterpret_cast<const char *>(packet),size);
  }
  if (!strcmp(req->uri, "/mirror")) {
    uint32_t since = 0;
    if (httpd_req_get_hdr_value_len(req,"X-Panel-Since")) {
      char value[12];
      if (httpd_req_get_hdr_value_str(req,"X-Panel-Since",value,sizeof(value)) != ESP_OK || !numeric(value,UINT32_MAX,since))
        return httpError(req,"400 Bad Request","ERR MIRROR\n");
    }
    const uint8_t *packet = nullptr;
    size_t length = 0;
    wifiMirrorRequested.store(true);
    if (mirrorPacket(since,netData,packet,length)) return httpError(req,"503 Service Unavailable","ERR NOTREADY\n");
    httpd_resp_set_type(req, "application/octet-stream");
    return httpd_resp_send(req,reinterpret_cast<const char *>(packet),length);
  }
  char line[64]{};
  if (req->method == HTTP_GET) {
    if (!strcmp(req->uri, "/sync")) syncLine(line, sizeof(line), DesktopPath::Wifi);
    else settingsLine(line, sizeof(line));
    return httpd_resp_sendstr(req, line);
  }
  if (!req->content_len || req->content_len >= sizeof(line)) return httpError(req,"400 Bad Request","ERR SETTINGS\n");
  size_t got = 0;
  while (got < req->content_len) {
    int n = httpd_req_recv(req, line + got, req->content_len - got);
    if (n <= 0) return httpError(req,"408 Request Timeout","ERR TIMEOUT\n");
    got += n;
  }
  if (memchr(line, '\0', got)) return httpError(req,"400 Bad Request","ERR SETTINGS\n");
  while (got && (line[got-1]=='\n' || line[got-1]=='\r')) line[--got] = '\0';
  if (!strcmp(req->uri,"/clock")) {
    if (strncmp(line,"CLOCK ",6) || !setPanelClock(line+6)) return httpError(req,"400 Bad Request","ERR CLOCK\n");
    return httpd_resp_sendstr(req,"OK\n");
  }
  if (!strcmp(req->uri, "/view")) {
    const char *error = strncmp(line,"VIEW ",5) ? "VIEW" : remoteView(line+5, DesktopPath::Wifi);
    if (error) {
      char reason[40];
      snprintf(reason,sizeof(reason),"ERR %s\n",error);
      return httpError(req,"409 Conflict",reason);
    }
    return httpd_resp_sendstr(req,"OK\n");
  }
  if (strncmp(line,"SETTINGS ",9) || parseSettings(line+9, DesktopPath::Wifi)) return httpError(req,"400 Bad Request","ERR SETTINGS\n");
  return httpd_resp_sendstr(req,"OK\n");
}

void serviceMirrorRadio(bool connected) {
  static bool awake = false;
  static wifi_ps_type_t previous = WIFI_PS_MIN_MODEM;
  static uint32_t lastRequest = 0, retryAt = 0;
  const uint32_t now = millis();
  if (wifiMirrorRequested.exchange(false) && connected) {
    lastRequest = now;
    if (!awake && WiFi.getSleep() != WIFI_PS_NONE) {
      previous = WiFi.getSleep();
      awake = WiFi.setSleep(WIFI_PS_NONE);
      retryAt = now;
    }
  }
  if (awake && (!connected || now-lastRequest >= 3000) && now-retryAt >= 250) {
    retryAt = now;
    if (WiFi.setSleep(previous)) awake = false;
  }
}

void serviceWifi() {
  if (!profile.ssid[0]) return;
  const bool connected = WiFi.status() == WL_CONNECTED;
  serviceMirrorRadio(connected);
  if (!connected) {
    if (!scanPending && millis() - wifiAttempt >= 20000) connectWifi();
    return;
  }
  if (server) return;
  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  config.recv_wait_timeout = 3;
  config.send_wait_timeout = 3;
  config.stack_size = 8192;
  config.core_id = 1-xPortGetCoreID();
  config.max_uri_handlers = 14;
  config.lru_purge_enable = true;
  config.open_fn = [](httpd_handle_t, int fd) -> esp_err_t {
    // httpd writes headers, CRLF and the body separately, including very
    // short conditional mirror replies and touch acknowledgements.
    const int enabled = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &enabled, sizeof(enabled));
    return ESP_OK;
  };
  if (httpd_start(&server, &config) == ESP_OK) {
    static const httpd_uri_t routes[] = {
      {.uri="/frame", .method=HTTP_POST, .handler=receiveHttp, .user_ctx=nullptr},
      {.uri="/caps", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/caps3", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/sync", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/status", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/mirror", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/scene", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/layer", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/settings-layer", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/perf", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/view", .method=HTTP_POST, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/clock", .method=HTTP_POST, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/settings", .method=HTTP_GET, .handler=handleControl, .user_ctx=nullptr},
      {.uri="/settings", .method=HTTP_POST, .handler=handleControl, .user_ctx=nullptr}
    };
    for (const auto &route : routes) {
      if (httpd_register_uri_handler(server, &route) != ESP_OK) {
        httpd_stop(server);
        server = nullptr;
        return;
      }
    }
  }
}

char line[256];
size_t lineUsed = 0;
bool discardLine = false;
size_t expected = 0;
size_t received = 0;
uint32_t lastUsb = 0;
PageSpec usbSpec;
TaskHandle_t usbMirrorTask = nullptr;
std::atomic<bool> usbMirroring{false};
enum class UsbImage { Mirror, Layer, Sheet, ConditionalSheet };
std::atomic<UsbImage> usbImage{UsbImage::Mirror};

void reply(const char *error) {
  if (error) panelPort.printf("ERR %s\n", error);
  else panelPort.print("OK\n");
}

void usbMirrorWorker(void *) {
  for (;;) {
    uint32_t since;
    xTaskNotifyWait(0, UINT32_MAX, &since, portMAX_DELAY);
    const uint8_t *packet = nullptr;
    size_t length = 0;
    const auto requested = usbImage.load();
    const char *error;
    if (requested == UsbImage::Mirror) error = mirrorPacket(since, usbData, packet, length);
    else if (requested == UsbImage::Layer) error = layerPacket(since, usbData, packet, length);
    else error = settingsLayerPacket(requested == UsbImage::ConditionalSheet, since, usbSheet, usbData, packet, length);
    if (error) {
      reply(error);
    } else {
      uint32_t progress = millis();
      while (length && millis()-progress < 2000) {
        const int room = panelPort.availableForWrite();
        const size_t sent = room > 0 ? panelPort.write(packet, std::min(length, size_t(room))) : 0;
        if (sent) {
          packet += sent;
          length -= sent;
          progress = millis();
        } else {
          vTaskDelay(1);
        }
      }
    }
    // The command parser can now reuse usbData. The CDC TX queue owns any
    // bytes still being delivered, in exactly the same order as other replies.
    usbMirroring.store(false);
  }
}

void finishScan(int16_t result) {
  size_t used = 0;
  if (result >= 0) {
    struct AccessPoint { String ssid; int32_t rssi; bool locked; };
    AccessPoint aps[MaxScanAps];
    size_t count = 0;
    auto weaker = [](const AccessPoint &a, const AccessPoint &b) { return a.rssi < b.rssi; };
    for (int i=0; i<result && i<=UINT8_MAX; ++i) {
      const String ssid = WiFi.SSID(i);
      if (!ssid.length() || ssid.length() > 32 ||
          !validSsidUtf8(reinterpret_cast<const uint8_t *>(ssid.c_str()), ssid.length())) continue;
      AccessPoint ap{ssid, WiFi.RSSI(i), WiFi.encryptionType(i) != WIFI_AUTH_OPEN};
      auto end = aps+count;
      auto slot = std::find_if(aps, end, [&](const AccessPoint &other) {return other.ssid == ssid;});
      if (slot == end && count < MaxScanAps) aps[count++] = ap;
      else {
        if (slot == end) slot = std::min_element(aps,end,weaker);
        if (ap.rssi > slot->rssi) *slot = ap;
      }
    }
    std::sort(aps, aps+count, [&](const AccessPoint &a, const AccessPoint &b) { return weaker(b,a); });
    used = snprintf(scanReply, sizeof(scanReply), "SCAN %u\n", unsigned(count));
    constexpr char Hex[] = "0123456789abcdef";
    for (size_t i=0; i<count; ++i) {
      const String &ssid = aps[i].ssid;
      char encoded[65];
      for (size_t j=0; j<ssid.length(); ++j) {
        const uint8_t c = uint8_t(ssid[j]);
        encoded[2*j] = Hex[c >> 4];
        encoded[2*j+1] = Hex[c & 15];
      }
      encoded[2*ssid.length()] = 0;
      size_t space = sizeof(scanReply)-used;
      int written = snprintf(scanReply+used, space, "AP %s %ld %u\n",
                             encoded, long(aps[i].rssi), unsigned(aps[i].locked));
      if (written < 0 || size_t(written) >= space) { used = 0; break; }
      used += size_t(written);
    }
  }
  if (!used) {
    constexpr char error[] = "ERR SCAN\n";
    memcpy(scanReply, error, sizeof(error));
    used = sizeof(error)-1;
  }
  scanReplySize = used;
  scanReplySent = 0;
  scanReplyStarted = millis();
  WiFi.scanDelete();
  if (disableStaAfterScan && !profile.ssid[0]) WiFi.enableSTA(false);
  scanPending = scanStarted = false;
  radioBusy.clear();
}

void command() {
  if (!strcmp(line, "PANEL?")) {
    panelPort.printf("PANEL/1 %s\n", boardIp().c_str());
  } else if (!strcmp(line, "CAPS?")) {
    panelPort.print("CAPS/2 PAGES\n");
  } else if (!strcmp(line, "CAPS? 3")) {
    panelPort.print("CAPS/3 PAGES 8\n");
  } else if (!strncmp(line,"MIRROR? ",8) || !strncmp(line,"LAYER? ",7) ||
             !strcmp(line,"SETLAYER?") || !strncmp(line,"SETLAYER? ",10)) {
    const char *value = strchr(line,' ');
    uint32_t since = 0;
    const auto requested = line[0]=='M' ? UsbImage::Mirror : line[0]=='L' ? UsbImage::Layer :
                           value ? UsbImage::ConditionalSheet : UsbImage::Sheet;
    if (value && !numeric(value+1,UINT32_MAX,since))
      reply(requested == UsbImage::Mirror ? "MIRROR" : requested == UsbImage::Layer ? "CRC" : "STAMP");
    else if (!usbMirrorTask && xTaskCreatePinnedToCore(usbMirrorWorker, "usb-mirror", 4096, nullptr, 1,
                                                        &usbMirrorTask, 1-xPortGetCoreID()) != pdPASS)
      reply("MEMORY");
    else {
      usbImage.store(requested);
      usbMirroring.store(true);
      xTaskNotify(usbMirrorTask, since, eSetValueWithOverwrite);
    }
  } else if (!strncmp(line,"VIEW ",5)) {
    reply(remoteView(line+5, DesktopPath::Usb));
  } else if (!strncmp(line,"CLOCK ",6)) {
    reply(setPanelClock(line+6) ? nullptr : "CLOCK");
  } else if (!strcmp(line, "SYNC?") || !strcmp(line, "STATUS?") || !strcmp(line, "SCENE?") || !strcmp(line,"PERF?")) {
    if (!strcmp(line,"SYNC?")) syncLine(scanReply,sizeof(scanReply), DesktopPath::Usb);
    else if (!strcmp(line,"SCENE?")) {
      if (!sceneLine(scanReply,sizeof(scanReply))) { reply("NOTREADY"); return; }
    }
    else if (!strcmp(line,"PERF?")) perfLine(scanReply,sizeof(scanReply));
    else statusLine(scanReply,sizeof(scanReply));
    scanReplySize = strlen(scanReply);
    scanReplySent = 0;
    scanReplyStarted = millis();
  } else if (!strcmp(line,"TOUCH?")) {
    // Only the Arduino UI loop updates the contact history. Share the bounded
    // TX buffer with SCAN so a slow CDC reader receives complete lines.
    scanReplySize = touchHistory.format(scanReply,sizeof(scanReply),touchIrqs,touchDrops,touchErrors);
    scanReplySent = 0;
    scanReplyStarted = millis();
    if (!scanReplySize) reply("TOUCH");
  } else if (!strcmp(line, "SCAN?")) {
    scanPending = true;
  } else if (!strcmp(line, "SETTINGS?")) {
    char result[64];
    settingsLine(result,sizeof(result));
    panelPort.print(result);
  } else if (!strncmp(line,"SETTINGS ",9)) {
    reply(parseSettings(line+9, DesktopPath::Usb));
  } else if (!strcmp(line, "KEYS?")) {
    xSemaphoreTake(uiLock, portMAX_DELAY);
    uint8_t pins;
    const int power = readReg(Expander, 0, pins) ? int((pins & PowerKeyBit) != 0) : -1;
    panelPort.printf("KEYS BOOT=%d PWR=%d OFFLEVEL=%u OFFSRC=%d BS=%lu BL=%lu PS=%lu RINGS=%lu CANCEL=%lu FAIL=%lu MODAL=%d SLIDEFRAMES=%lu PAGE=%u INTERVAL=%u BRINGS=%lu BCANCEL=%lu BMODAL=%d\n",
                  digitalRead(BootButtonPin) == LOW, power, pmicOffSeconds, lastPowerOffSource, (unsigned long)bootShorts,
                  (unsigned long)bootHolds, (unsigned long)powerShorts, (unsigned long)powerStarts,
                  (unsigned long)powerCancels, (unsigned long)powerFailures, sideButtons.countdownActive(),
                  (unsigned long)slideFrames, current, activeInterval(), (unsigned long)bootStarts,
                  (unsigned long)bootCancels, sideButtons.bootCountdownActive());
    xSemaphoreGive(uiLock);
  } else if (!strncmp(line,"PAGE ",5)) {
    char *p = nullptr;
    char *g = strtok_r(line+5," ",&p);
    char *i = strtok_r(nullptr," ",&p);
    char *c = strtok_r(nullptr," ",&p);
    char *length = strtok_r(nullptr," ",&p);
    char *orientation = strtok_r(nullptr," ",&p);
    uint32_t n;
    if (!makePage(g,i,c,orientation,usbSpec) || !numeric(length,MaxPayload,n) || !n || strtok_r(nullptr," ",&p)) {
      reply("PAGE");
      return;
    }
    expected = n;
    received = 0;
  } else if (!strncmp(line, "FRAME ", 6)) {
    const char *digits = line + 6;
    if (!*digits || strlen(digits) > 6 || strspn(digits, "0123456789") != strlen(digits)) {
      reply("LENGTH");
      return;
    }
    size_t n = strtoul(digits, nullptr, 10);
    if (!n || n > MaxPayload) {
      reply("LENGTH");
      return;
    }
    expected = n;
    received = 0;
    usbSpec = {};
  } else if (!strncmp(line, "WIFI ", 5)) {
    reply(configureWifi(line + 5));
  } else {
    reply("COMMAND");
  }
}

void serviceUsb() {
  if (usbMirroring.load()) return;
  if (scanPending) {
    int16_t result;
    if (scanStarted) result = WiFi.scanComplete();
    else {
      if (radioBusy.test_and_set()) return;
      disableStaAfterScan = !(WiFi.getMode() & WIFI_MODE_STA);
      WiFi.setScanTimeout(16000);
      scanStarted = true;
      result = WiFi.scanNetworks(true, false, true, 180);
    }
    if (result == WIFI_SCAN_RUNNING) return;
    finishScan(result);
  }
  if (scanReplySize) {
    int available = panelPort.availableForWrite();
    if (available > 0) {
      size_t chunk = std::min({size_t(available), scanReplySize-scanReplySent, size_t(512)});
      size_t sent = panelPort.write(reinterpret_cast<const uint8_t *>(scanReply+scanReplySent), chunk);
      scanReplySent += std::min(sent, chunk);
    }
    // Retry short writes on the next loop. A disconnected host must not hold the command parser.
    if (scanReplySent < scanReplySize && millis()-scanReplyStarted < 3500) return;
    scanReplySize = 0;
  }
  if ((expected || lineUsed || discardLine) && millis() - lastUsb > 2500) {
    expected = received = lineUsed = 0;
    discardLine = false;
    reply("TIMEOUT");
  }
  // Keep touch and reconnection responsive during long wired transfers.
  size_t budget = 16384;
  while (budget && !scanPending && !scanReplySize && !usbMirroring.load() && panelPort.available()) {
    lastUsb = millis();
    if (expected) {
      size_t take = std::min({expected - received, budget, static_cast<size_t>(panelPort.available())});
      uint8_t discard[64];
      if (!usbData) take = std::min(take, sizeof(discard));
      size_t n = panelPort.read(usbData ? usbData + received : discard, take);
      if (!n) break;
      received += n;
      budget -= n;
      if (received == expected) {
        reply(usbData ? submitFrame(usbData, expected, DesktopPath::Usb, usbSpec) : "PSRAM");
        expected = received = 0;
      }
    } else {
      int ch = panelPort.read();
      if (ch < 0) break;
      budget--;
      if (ch == '\n') {
        if (discardLine) reply("LINE");
        else if (lineUsed) {
          line[lineUsed] = 0;
          command();
        }
        lineUsed = 0;
        discardLine = false;
      } else if (ch != '\r' && !discardLine) {
        if (ch < 32 || ch > 126 || lineUsed == sizeof(line) - 1) discardLine = true;
        else line[lineUsed++] = static_cast<char>(ch);
      }
    }
  }
}

bool beginSlideTo(uint8_t selected, int direction, uint32_t now) {
  if (view != View::Data || drawer.phase != DrawerPhase::Idle ||
      !drawerSheet || !drawerBackdrop) return false;
  const uint32_t started = micros();
  if (selected == current) return false;
  frozenValid = false;
  if (!freezePage(current, drawerBackdrop) || !freezePage(selected, drawerSheet)) return false;
  frozenMotion = {"page", 0, direction, current, selected, pixelCrc(drawerBackdrop), pixelCrc(drawerSheet)};
  frozenValid = true;
  prepareUs = micros()-started;
  pageSlide.begin(selected, direction, canvas.width(), now);
  drawnSlide = -1;
  return true;
}
bool beginPageSlide(int direction, uint32_t now) {
  return beginSlideTo(nextReadyPage(current, active.count, ready[0] | ready[1], direction), direction, now);
}

void endPageSlide(uint32_t now) {
  if (pageSlide.motion.target == pageSlide.span) current = pageSlide.destination;
  pageSlide.motion.phase = DrawerPhase::Idle;
  needsPaint = true;
  lastPageAt = now;
}

void animatePageTurn(int direction, uint32_t now) {
  if (beginPageSlide(direction, now)) pageSlide.motion.settle(pageSlide.span, pageSlide.span, millis());
}

void turnPage(int direction, uint32_t now) {
  if (view != View::Data || drawer.phase != DrawerPhase::Idle || !online(desktop.current(now))) return;
  lastPageAt = now;
  if (pageSlide.motion.phase != DrawerPhase::Idle || !queuedTurns.empty()) queuedTurns.push(direction);
  else animatePageTurn(direction, now);
}

void setDrawer(bool open, uint32_t now) {
  const View next = open ? drawerView : hasFrame && online(desktop.current(now)) ? View::Data : View::Waiting;
  if (appView(next) || appView(view)) switchAppView(next,now);
  else view = next;
  needsPaint = true;
  lastPageAt = now;
}

// AXP2101 also has a physical key-off timer. Some boards are configured for
// four seconds, which would cut power while the app is offering a return.
bool appPowerTiming(bool entering) {
  if (!entering && !extendedPowerTiming) return true;
  uint8_t timing;
  if (!readReg(Axp2101, 0x27, timing)) return false;
  if ((entering && !(timing & 0x0c)) || (!entering && extendedPowerTiming)) {
    const uint8_t target = (timing & ~0x0cu) | (entering ? 0x04 : 0);
    if (!writeReg(Axp2101, 0x27, target)) return false;
    extendedPowerTiming = entering;
    if (!readReg(Axp2101, 0x27, timing) || (timing & 0x0c) != (target & 0x0c)) return false;
  }
  pmicOffSeconds = 4 + 2*((timing >> 2) & 3);
  return true;
}

void switchAppView(View next, uint32_t now) {
  if (view == next) return;
  if (appView(next) && !appView(view) && !appPowerTiming(true)) {
    keyFeedback.powerError(now);
    return;
  }
  if (view == View::Mouse) mouseHid::leave();
  if (appView(view) && !appView(next)) appPowerTiming(false);
  cancelPageSlide();
  ++inputEpoch;
  drawer.phase = DrawerPhase::Idle;
  sideButtons = {};
  mouseKeys = {};
  keyFeedback.clearPower();
  keyFeedback.clearBootCountdown();
  view = next;
  lastPageAt = now;
  needsPaint = true;
  if (next == View::Mouse) {
    uint8_t powerStatus, battery = 0;
    if (readReg(Axp2101, 0, powerStatus) && (powerStatus & 0x08)) {
      uint8_t measured;
      if (readReg(Axp2101, 0xa4, measured) && measured <= 100) battery = measured;
    }
    mouseHid::enter(battery);
    mouseReady = mouseHid::ready();
    mouseAvailable = mouseHid::available();
    mouseWired = mouseHid::wired();
  }
}

void closeLocalDrawer(uint32_t now) {
  if (drawer.phase == DrawerPhase::Settling && drawer.target == 0) return;
  cancelSliderPreview();
  if (drawer.phase == DrawerPhase::Idle) {
    drawerView = view;
    captureDrawerLayers(now);
    drawer.grab(canvas.height(),now);
  }
  ++inputEpoch;
  drawer.settle(0,canvas.height(),millis());
}

void stageUiFrame(uint16_t *pixels, const char *kind) {
  // The presenter sends the new background and any visible feedback together.
  basePixels = pixels;
  fullFramePending = true;
  stagedKind = kind;
  stagedLight = prefs.light;
}

void paintKeyFeedback(uint32_t now) {
  if (!basePixels) return;
  if (sideButtons.countdownActive())
    keyFeedback.powerCountdown(SideButtons::CountdownMs - sideButtons.countdownElapsed(now));
  else if (sideButtons.bootCountdownActive())
    keyFeedback.bootCountdown(bootTargetPlaying, SideButtons::BootHoldMs - sideButtons.bootCountdownElapsed(now));
  if (keyFeedback.paint(mirror, basePixels, prefs.quarter, now, fullFramePending, prefs.light))
    sideButtons.countdownPainted(millis());
  if (fullFramePending) {
    displayKind = stagedKind;
    displayedLight = stagedLight;
    mirror.generation = hasFrame ? active.generation : 0;
    mirror.page = current;
    mirror.count = hasFrame ? active.count : 0;
    mirror.surface = displayKind;
    mirror.light = displayedLight;
    mirror.quarter = prefs.quarter;
    mirror.motion = {};
    if (!strcmp(displayKind, "transition") && frozenValid) {
      mirror.motion = frozenMotion;
      mirror.motion.extent = drawer.phase != DrawerPhase::Idle ? drawnExtent : drawnSlide;
    }
    if (!strcmp(displayKind, "data")) {
      lastPaint.completed(active.generation, current, pageFrames[pageSource(current,prefs.quarter%2,ready)][current],
                          prefs.quarter);
    }
  }
  if (mirror.changed) {
    mirror.overlay = keyFeedback.paintedOverlay();
    // Seed each boot independently so an old conditional request cannot mask
    // the first presentation after a reboot. Zero always asks for all pixels.
    if (!mirror.revision) mirror.revision = esp_random() | 1U;
    else if (++mirror.revision == 0) mirror.revision = 1;
    mirror.changed = false;
    xSemaphoreGive(mirrorLock);
  }
  fullFramePending = false;
}

void finishPowerHold(uint32_t epoch) {
  uint8_t common, pins;
  if (view == View::Mouse) keyFeedback.mousePowerCountdown(MouseKeys::ShutdownMs+1);
  else keyFeedback.powerCountdown(0);
  keyFeedback.paint(mirror, basePixels, prefs.quarter, millis(), false, prefs.light);
  // Read the key again after drawing. A release, a new press, or a missing
  // sample during rendering invalidates the gesture that reached the deadline.
  if (!readReg(Axp2101, 0x10, common) || !readReg(Expander, 0, pins)) {
    ++powerFailures;
    keyFeedback.powerError(millis());
  } else if (!(pins & PowerKeyBit) || powerReleaseEpoch.load() != epoch || digitalRead(BootButtonPin) == LOW) {
    ++powerCancels;
    keyFeedback.clearPower();
  } else if (!writeReg(Axp2101, 0x10, common | 1u)) {
    ++powerFailures;
    keyFeedback.powerError(millis());
  } else {
    keyFeedback.clearPower();
  }
  needsPaint = true;
}

void feedbackEdge(FeedbackKey key, bool before, bool after, uint32_t now) {
  if (before == after) return;
  if (after) keyFeedback.press(key, now);
  else keyFeedback.release(key, now);
}

void appKeySample(const KeySample &s) {
  const bool wheelBefore = mouseKeys.wheel(), powerBefore = mouseKeys.powerDown();
  const bool bootBefore = mouseKeys.bootDown(), hintBefore = mouseKeys.powerHintMs() != 0;
  const bool launcher = view == View::Functions;
  const auto action = mouseKeys.poll(s.at,s.boot,s.valid,s.power,s.gap,launcher);
  if (s.boot || s.power || !s.valid || s.gap) mouseStroke.cancelTap();
  feedbackEdge(FeedbackKey::Boot,bootBefore,mouseKeys.bootDown(),s.at);
  feedbackEdge(FeedbackKey::Power,powerBefore,mouseKeys.powerDown(),s.at);
  if (wheelBefore != mouseKeys.wheel()) {
    mouseStroke.resetWheel();
    needsPaint = true;
  }
  if (mouseKeys.powerHintMs()) {
    if (launcher) keyFeedback.powerCountdown(MouseKeys::MenuShutdownMs - std::min(mouseKeys.powerHintMs(), MouseKeys::MenuShutdownMs));
    else keyFeedback.mousePowerCountdown(mouseKeys.powerHintMs());
  }
  else if (hintBefore) keyFeedback.clearPower();
  if (hintBefore != (mouseKeys.powerHintMs() != 0)) ++inputEpoch;
  if (action == MouseAction::Back) {
    if (launcher) closeLocalDrawer(s.at);
    else switchAppView(View::Functions,s.at);
  }
  else if (action == MouseAction::Shutdown) finishPowerHold(s.powerEpoch);
  else if (view == View::Mouse && mouseReady) {
    if (action == MouseAction::Left || action == MouseAction::Right) mouseHid::click(action == MouseAction::Right);
    else if (action == MouseAction::Middle) mouseHid::middleClick();
  }
}

bool serviceSideKeys(uint32_t now) {
  KeySample sample;
  bool modal = sideButtons.countdownActive() || sideButtons.bootCountdownActive();
  bool confirm = false, toggle = false;
  uint32_t confirmEpoch = 0, toggleEpoch = 0;
  for (int budget=64; keyQueue && budget && xQueueReceive(keyQueue, &sample, 0) == pdTRUE; --budget) {
    const bool bootBefore = sideButtons.bootDown(), powerBefore = sideButtons.powerDown();
    if (sample.gap) {
      if (sideButtons.countdownActive()) ++powerCancels;
      if (sideButtons.bootCountdownActive() || toggle) ++bootCancels;
      sideButtons = {};
      keyFeedback.clearPower();
      keyFeedback.clearBootCountdown();
      toggle = false;
      confirm = false;
    }
    const ButtonEvents event = sideButtons.poll(sample.at, sample.boot, sample.valid, sample.power);
    feedbackEdge(FeedbackKey::Boot, bootBefore, sideButtons.bootDown(), now);
    feedbackEdge(FeedbackKey::Power, powerBefore, sideButtons.powerDown(), now);
    switch (event.boot) {
      case BootEvent::Short:
        if (!modal) {
          ++bootShorts;
          turnPage(1, now);
        }
        break;
      case BootEvent::StartRing:
        ++bootStarts;
        bootTargetPlaying = activeInterval() == 0;
        modal = true;
        cancelPageSlide();
        break;
      case BootEvent::CancelRing:
        ++bootCancels;
        keyFeedback.clearBootCountdown();
        lastPageAt = now;
        break;
      case BootEvent::Toggle:
        toggleEpoch = sample.bootEpoch;
        toggle = true;
        break;
      default: break;
    }
    switch (event.power) {
      case PowerEvent::Short:
        ++powerShorts;
        if (!modal) {
          if (settingsPowerBack(view, drawerView, drawer.phase)) closeLocalDrawer(now);
          else turnPage(-1, now);
        }
        break;
      case PowerEvent::StartCountdown:
        ++powerStarts;
        modal = true;
        cancelPageSlide();
        break;
      case PowerEvent::CancelCountdown:
        ++powerCancels;
        keyFeedback.clearPower();
        lastPageAt = now;
        needsPaint = true;
        break;
      case PowerEvent::Confirm:
        confirm = true;
        confirmEpoch = sample.powerEpoch;
        break;
      default: break;
    }
  }
  if (toggle) {
    uint8_t pins;
    const bool powerDown = readReg(Expander, 0, pins) && (pins & PowerKeyBit);
    if (!powerDown && digitalRead(BootButtonPin) == LOW && toggleEpoch == bootReleaseEpoch.load()) {
      ++bootHolds;
      intervalOverride = bootTargetPlaying ? prefs.lastInterval : 0;
      keyFeedback.bootToggle(bootTargetPlaying, now);
      needsPaint = true;
    } else {
      ++bootCancels;
      keyFeedback.clearBootCountdown();
    }
    lastPageAt = now;
  }
  if (confirm) finishPowerHold(confirmEpoch);
  return modal;
}

void saveBrightness(int percent) {
  DisplayPrefs next = prefs;
  next.brightness = percent;
  brightnessPreview = -1;
  if (storePrefs(next, false)) applyPanelBrightness();
}

void saveInterval(uint8_t seconds) {
  DisplayPrefs next = prefs;
  next.interval = seconds;
  intervalPreview = -1;
  storePrefs(next,true);
}

void tapped(Point start, Point end) {
  ++tapCount;
  if (view == View::Functions) {
    const auto box = mouseEntryBox(canvas.width(),canvas.height());
    if (box.contains(start) && box.contains(end)) switchAppView(View::Mouse, millis());
    return;
  }
  if (view != View::Settings) return;
  const SettingsControls controls{canvas.width(), canvas.height()};
  if (controls.railHit().contains(start) && controls.railHit().contains(end)) {
    saveBrightness(controls.brightnessAt(end.x));
    return;
  }
  DisplayPrefs next = prefs;
  const int theme = controls.themeHit(start,end);
  if (theme >= 0) {
    next.light = theme;
    storePrefs(next,false);
    return;
  }
  if (controls.intervalRailHit().contains(start) && controls.intervalRailHit().contains(end)) {
    saveInterval(controls.intervalAt(end.x));
    return;
  }
  const int quarter = controls.rotationHit(start, end);
  if (quarter >= 0) {
    next.quarter = quarter;
    storePrefs(next, false);
  }
}

enum class SettingsSlider { None, Brightness, Interval };
struct Contact {
  bool down = false, consumed = false, horizontal = false, moved = false, blocked = false;
  SettingsSlider slider = SettingsSlider::None;
  int mouseSpeedButton = 0;
  Point start{}, end{};
  uint8_t quarter = 0, id = 0;
  uint32_t started = 0, stillAt = 0, revision = 0;
  uint32_t irqStart = 0;
  TouchTrace trace{};
} touch;

// Serial commands run on the Arduino loop; HTTP may call concurrently from the
// server task. All touch, navigation and cache state is protected by uiLock.
const char *remoteView(char *args, DesktopPath source) {
  char *p = nullptr;
  const char *gen = strtok_r(args," ",&p), *action = strtok_r(nullptr," ",&p);
  const char *first = strtok_r(nullptr," ",&p);
  uint32_t generation, value, y=0, angle=0;
  if (!numeric(gen,UINT32_MAX,generation) || !action || !numeric(first,Height-1,value)) return "VIEW";
  const bool page = !strcmp(action,"page"), tap = !strcmp(action,"tap"), open = !strcmp(action,"settings");
  if (tap) {
    if (!numeric(strtok_r(nullptr," ",&p),Height-1,y) ||
        !numeric(strtok_r(nullptr," ",&p),270,angle) || angle%90) return "VIEW";
  } else if (!page && ((!open && strcmp(action,"data")) || value)) return "VIEW";
  if (strtok_r(nullptr," ",&p)) return "VIEW";
  xSemaphoreTake(uiLock,portMAX_DELAY);
  const char *error = nullptr;
  const uint32_t now = millis();
  if (boardError || !screen) error = "DISPLAY";
  else if (generation != (hasFrame ? active.generation : 0)) error = "GEN";
  else if (appView(view) || (drawerView == View::Functions && drawer.phase != DrawerPhase::Idle) ||
           touch.down || sideButtons.countdownActive() || sideButtons.bootCountdownActive()) error = "BUSY";
  else if (tap) {
    if (view != View::Settings || drawer.phase != DrawerPhase::Idle ||
        strcmp(mirror.surface,"settings") || angle != prefs.quarter*90 || mirror.quarter != prefs.quarter) error = "BUSY";
    else if (value >= unsigned(canvas.width()) || y >= unsigned(canvas.height())) error = "VIEW";
    else {
      Point pt{int(value),int(y)};
      tapped(pt,pt);
    }
  } else if (page) {
    if (!hasFrame || value >= active.count || !((ready[0] | ready[1]) & (1u << value))) error = "PAGE";
    else if (pageSlide.motion.phase != DrawerPhase::Idle && pageSlide.destination == value &&
             pageSlide.motion.target == pageSlide.span) {
      // An acknowledged absolute destination can be sent again during easing.
    } else {
      desktopActive(source,now);
      cancelPageSlide();
      if (drawer.phase != DrawerPhase::Idle || view != View::Data) {
        drawer.phase = DrawerPhase::Idle;
        view = View::Data;
        current = uint8_t(value);
        needsPaint = true;
      } else if (value != current) {
        int forward = (value+active.count-current) % active.count;
        if (beginSlideTo(value,forward*2 <= active.count ? 1 : -1,now))
          pageSlide.motion.settle(pageSlide.span,pageSlide.span,millis());
      }
      lastPageAt = now;
    }
  } else {
    const int height = canvas.height(), target = open ? height : 0;
    if (drawer.phase != DrawerPhase::Idle) {
      if (drawer.target != target) drawer.settle(target,height,now);
    } else if (open != (view == View::Settings)) {
      drawerView = View::Settings;
      captureDrawerLayers(now);
      drawer.grab(open ? 0 : height,now);
      drawer.settle(target,height,millis());
    }
    lastPageAt = now;
  }
  if (!error) desktopActive(source,now);
  xSemaphoreGive(uiLock);
  return error;
}

void trackContact(uint32_t now) {
  if (touch.blocked || !drawerSheet || !drawerBackdrop || touch.quarter != prefs.quarter) return;
  const int dx = touch.end.x-touch.start.x, dy = touch.end.y-touch.start.y;
  if (view == View::Mouse) {
    if (distance(dx)>16 || distance(dy)>16) touch.moved = true;
    if (!touch.mouseSpeedButton && mouseReady && touch.revision == inputEpoch.load()) {
      const auto delta = mouseStroke.move(touch.end, mouseKeys.wheel(), mouseKeys.blockPointer(), prefs.mouseSpeed, prefs.scrollReversed);
      if (delta.scrolling) mouseKeys.scrolled();
      if (delta.wheel) mouseHid::scroll(delta.wheel);
      else if (delta.x || delta.y) mouseHid::move(delta.x,delta.y);
    }
    return;
  }
  if (view == View::Settings && !touch.consumed) {
    const SettingsControls controls{canvas.width(), canvas.height()};
    if (touch.slider == SettingsSlider::None) {
      if (controls.claimsSlider(touch.start, touch.end)) touch.slider = SettingsSlider::Brightness;
      else if (controls.claimsIntervalSlider(touch.start, touch.end)) touch.slider = SettingsSlider::Interval;
    }
    if (touch.slider == SettingsSlider::Brightness) {
      const int value = controls.brightnessAt(touch.end.x);
      if (value != brightnessPreview) {
        brightnessPreview = value;
        applyPanelBrightness();
        sliderDirty = true;
      }
      return;
    }
    if (touch.slider == SettingsSlider::Interval) {
      const int value = controls.intervalAt(touch.end.x);
      if (value != intervalPreview) {
        intervalPreview = value;
        sliderDirty = true;
      }
      return;
    }
  }
  if (distance(dx)>16 || distance(dy)>16) touch.moved = true;
  if (!touch.consumed && !touch.horizontal && distance(dx)<=2 && distance(dy)<=2) touch.stillAt = now;
  if (!touch.consumed && !touch.horizontal) {
    const bool launcher = functionsGesture(view,touch.start,touch.end,canvas.height());
    const bool settings = view != View::Functions && drawerGesture(view == View::Settings,touch.start,touch.end);
    if (launcher || settings) {
      drawerView = launcher ? View::Functions : View::Settings;
      touch.consumed = true;
      ++swipeCount;
      captureDrawerLayers(millis());
      drawer.grab(view == drawerView ? canvas.height() : 0, touch.stillAt);
    }
  }
  if (touch.consumed) {
    if (drawer.phase == DrawerPhase::Dragging) drawer.drag(drawerView == View::Functions ? -dy : dy, canvas.height(), now);
    return;
  }
  if (view != View::Data || touch.revision != inputEpoch.load()) return;
  if (!touch.horizontal && horizontalPageGesture(dx, dy)) {
    touch.horizontal = true;
    touch.moved = true;
    // A new stroke may arrive before the preceding released stroke finishes easing.
    if (pageSlide.motion.phase == DrawerPhase::Settling) endPageSlide(millis());
    beginPageSlide(dx < 0 ? 1 : -1, touch.stillAt);
  }
  if (touch.horizontal) pageSlide.drag(dx, now);
}

int finishTouch(uint32_t now) {
  touch.down = false;
  if (touch.blocked || touch.quarter != prefs.quarter) return 5;
  trackContact(now);
  if (view == View::Mouse) {
    const uint32_t elapsed = now-touch.started;
    if (touch.mouseSpeedButton) {
      if (!touch.moved && mouseStroke.isTap(elapsed) &&
          MouseControls{prefs.quarter}.speedHit(touch.end) == touch.mouseSpeedButton && !mouseKeys.blockPointer()) {
        DisplayPrefs next = prefs;
        next.mouseSpeed = std::clamp(int(prefs.mouseSpeed) + touch.mouseSpeedButton, 1, 5);
        storePrefs(next,false);
        return 1;
      }
    } else if (mouseReady && !mouseKeys.blockPointer() && mouseStroke.isTap(elapsed)) {
      mouseHid::click(false);
      ++tapCount;
      return 1;
    }
    return 0;
  }
  if (touch.slider != SettingsSlider::None) {
    if (touch.slider == SettingsSlider::Brightness) saveBrightness(displayedBrightness());
    else saveInterval(displayedInterval());
    return 1;
  }
  if (touch.consumed) {
    int height = canvas.height();
    const bool vertical = distance(touch.end.y-touch.start.y)*3 > distance(touch.end.x-touch.start.x)*4;
    touch.trace.flick = vertical ? drawer.flickDirection(now) : 0;
    const bool open = touch.trace.flick ? touch.trace.flick > 0 : drawer.position*2 >= height;
    drawer.settle(open ? height : 0, height, millis());
    return 4;
  }
  const int dx = touch.end.x-touch.start.x, dy = touch.end.y-touch.start.y;
  if (touch.horizontal) {
    if (pageSlide.motion.phase != DrawerPhase::Dragging || touch.revision != inputEpoch.load()) return 5;
    const bool commit = pageSlide.commitOnRelease(now);
    pageSlide.motion.settle(commit ? pageSlide.span : 0, pageSlide.span, millis());
    if (commit) ++swipeCount;
    return commit ? (pageSlide.direction < 0 ? 2 : 3) : 5;
  } else if (!touch.moved && abs(dx)<=16 && abs(dy)<=16 && now-touch.started<=1100) {
    tapped(touch.start, touch.end);
    return 1;
  }
  return 0;
}
void touchPoint(Point p) {
  auto &t = touch.trace;
  if (t.samples && (p.x != touch.end.x || p.y != touch.end.y)) ++t.moves;
  ++t.samples;
  touch.end = p;
  t.ex = p.x; t.ey = p.y;
  const int dx = p.x-t.sx, dy = p.y-t.sy;
  t.minDx = std::min(t.minDx,dx); t.maxDx = std::max(t.maxDx,dx);
  t.minDy = std::min(t.minDy,dy); t.maxDy = std::max(t.maxDy,dy);
}
void recordEnd(TouchTrace &t, const TouchReport &r, int result) {
  t.result = result;
  t.viewTarget = int(view);
  if (drawer.phase == DrawerPhase::Settling) {
    t.viewTarget = int(drawer.target ? drawerView :
                       hasFrame && online(desktop.current(millis())) ? View::Data : View::Waiting);
  }
  t.lastEvent = r.event; t.lastCount = r.count;
  t.rawLastX = r.x; t.rawLastY = r.y; t.gestureReg = r.gesture;
  touchHistory.append(t);
}
void handleTouch(const TouchReport &r, bool modal) {
  static uint32_t lastIrq = 0, lastEnd = 0;
  static bool awaitCleanLift = false;
  const uint32_t previousIrq = lastIrq, now = r.at;
  lastIrq = r.irq;
  if (touch.down && (modal || touch.revision != inputEpoch.load())) touch.blocked = true;
  const bool point = r.count == 1 && (r.event == 0 || r.event == 2) &&
                     r.x >= 0 && r.x < Width && r.y >= 0 && r.y < Height;
  if (touch.down && (r.gap || r.ioError || r.count > 1 || (point && r.id != touch.id))) {
    touch.trace.ms = now-touch.started;
    touch.trace.irqDelta = r.irq-touch.irqStart;
    touch.down = false;
    awaitCleanLift = touch.slider != SettingsSlider::None || appView(view);
    cancelSliderPreview();
    if (pageSlide.motion.phase == DrawerPhase::Dragging) cancelPageSlide();
    if (drawer.phase == DrawerPhase::Dragging) {
      drawer.phase = DrawerPhase::Idle;
      setDrawer(view == drawerView,millis());
    }
    recordEnd(touch.trace,r,5);
    lastEnd = now;
  }
  // Wait for a real lift after a broken contact in a slider or local app.
  if (awaitCleanLift) {
    if (!r.ioError && (r.count == 0 || (r.count == 1 && r.event == 1))) awaitCleanLift = false;
    return;
  }
  if (point) {
    Point p = logicalPoint({r.x,r.y}, prefs.quarter);
    if (!touch.down) {
      touch.start = p;
      touch.mouseSpeedButton = 0;
      if (view == View::Mouse) {
        touch.mouseSpeedButton = MouseControls{prefs.quarter}.speedHit(p);
        mouseStroke.begin(p);
        if (mouseKeys.blockPointer()) mouseStroke.cancelTap();
      }
      touch.quarter = prefs.quarter;
      touch.id = r.id;
      touch.irqStart = previousIrq;
      touch.trace = {};
      touch.trace.sx = p.x; touch.trace.sy = p.y;
      touch.trace.rotationDeg = 90*prefs.quarter;
      touch.trace.firstEvent = r.event;
      touch.trace.viewStart = int(view);
      touch.stillAt = touch.started = now;
      touch.revision = r.epoch;
      touch.down = true;
      touch.consumed = false;
      touch.horizontal = false;
      touch.slider = SettingsSlider::None;
      touch.moved = false;
      touch.blocked = modal || r.epoch != inputEpoch.load() || r.gap || r.ioError;
      if (!touch.blocked && drawer.phase == DrawerPhase::Settling) {
        touch.consumed = true;
        drawer.grab(drawer.position, now);
      }
    }
    touchPoint(p);
    trackContact(now);
  } else if (touch.down && (r.count == 0 || r.event == 1)) {
    if (r.id == touch.id && usableLiftPoint(touchAddr,r.count,r.event==1,r.x,r.y)) {
      const Point final = logicalPoint({r.x,r.y}, touch.quarter);
      if (distance(final.x-touch.end.x)>2 || distance(final.y-touch.end.y)>2) touchPoint(final);
    }
    touch.trace.ms = now-touch.started;
    touch.trace.irqDelta = r.irq-touch.irqStart;
    recordEnd(touch.trace,r,finishTouch(now));
    lastEnd = now;
  } else if (!touch.down && r.irqChanged && now-lastEnd >= 35) {
    TouchTrace orphan{};
    orphan.sx = orphan.sy = orphan.ex = orphan.ey = -1;
    orphan.rotationDeg = 90*prefs.quarter;
    orphan.viewStart = int(view);
    orphan.irqDelta = r.irq-previousIrq;
    orphan.firstEvent = r.event;
    recordEnd(orphan,r,6);
    lastEnd = now;
  }
}
void finishUiFrame(bool modal) {
  paintKeyFeedback(millis());
  // Once the prompt is physically gone, accept the next fresh finger. A finger
  // that started while it was visible retains its old stamp until a real lift.
  if (modal && !sideButtons.countdownActive() && !sideButtons.bootCountdownActive()) ++inputEpoch;
  xSemaphoreGive(uiLock);
}

void serviceUi() {
  if (!screen || !uiLock || !canvas.buffer) return;
  if (xSemaphoreTake(uiLock, 0) != pdTRUE) return;
  const bool modal = !appView(view) && serviceSideKeys(millis());
  static uint32_t lastPowerCheck = uint32_t(-125);
  const uint32_t powerCheckAt = millis();
  if (boardTelemetry.poll(powerCheckAt,readRegisters) && view == View::Settings) needsPaint = true;
  if (powerCheckAt-lastPowerCheck >= 125) {
    lastPowerCheck = powerCheckAt;
    uint8_t supply;
    if (readReg(Axp2101,0,supply)) mouseHid::sampleUsbPower((supply & 0x20) != 0);
  }
  mouseHid::service();
  if (view == View::Mouse) {
    const bool readyNow = mouseHid::ready(), availableNow = mouseHid::available();
    const bool wiredNow = mouseHid::wired();
    if (mouseReady != readyNow || mouseAvailable != availableNow || mouseWired != wiredNow) {
      ++inputEpoch;
      if (mouseWired != wiredNow || mouseReady != readyNow) {
        mouseKeys = {};
        keyFeedback.clearPower();
      }
      mouseReady = readyNow;
      mouseAvailable = availableNow;
      mouseWired = wiredNow;
      needsPaint = true;
    }
  }
  if (touch.down && (modal || touch.revision != inputEpoch.load())) {
    touch.blocked = true;
    cancelSliderPreview();
    if (drawer.phase == DrawerPhase::Dragging) {
      drawer.phase = DrawerPhase::Idle;
      setDrawer(view == drawerView, millis());
    }
    if (pageSlide.motion.phase == DrawerPhase::Dragging) cancelPageSlide();
  }
  TouchReport sample;
  KeySample key;
  // OLED transfers can leave both queues backlogged. Apply modifier changes in
  // sample order so movement made while BOOT was held stays wheel movement.
  for (int budget=128; budget; --budget) {
    const bool hasTouch = touchQueue && xQueuePeek(touchQueue,&sample,0)==pdTRUE;
    if (appView(view) && keyQueue && xQueuePeek(keyQueue,&key,0)==pdTRUE &&
        (!hasTouch || int32_t(key.at-sample.at)<=0)) {
      if (xQueueReceive(keyQueue,&key,0)==pdTRUE) appKeySample(key);
    } else if (hasTouch) {
      if (xQueueReceive(touchQueue,&sample,0)==pdTRUE)
        handleTouch(sample, modal || mouseKeys.powerHintMs()!=0);
    } else break;
  }
  const uint32_t now = millis();
  desktop.expire(now);
  if (desktop.path != paintedLink) {
    paintedLink = desktop.path;
    needsPaint = true;
    if (drawer.phase != DrawerPhase::Idle) captureDrawerLayers(now);
  }
  if (drawer.phase == DrawerPhase::Settling) {
    drawer.advance(now);
    if (drawer.phase == DrawerPhase::Idle) setDrawer(drawer.target != 0, now);
  }
  if (drawer.phase != DrawerPhase::Idle) {
    if (drawnExtent != drawer.position && (drawnExtent < 0 || now-lastDrawerPaint >= 16)) {
      paintDrawer();
      lastDrawerPaint = now;
    }
    finishUiFrame(modal);
    return;
  }
  if (view == View::Data && !online(desktop.path)) {
    ++inputEpoch;
    cancelPageSlide();
    view = View::Waiting;
    needsPaint = true;
  }
  if (!modal && pageSlide.motion.phase == DrawerPhase::Settling) {
    pageSlide.motion.advance(now);
    if (pageSlide.motion.phase == DrawerPhase::Idle) endPageSlide(now);
  }
  if (!modal && view == View::Data && !touch.down && pageSlide.motion.phase == DrawerPhase::Idle) {
    if (!queuedTurns.empty()) {
      animatePageTurn(queuedTurns.pop(), now);
    } else if (!sideButtons.bootDown() && activeInterval() && now-lastPageAt >= activeInterval()*1000u) turnPage(1, now);
  }
  if (pageSlide.motion.phase != DrawerPhase::Idle) {
    const int extent = pageSlide.motion.position;
    if (drawnSlide != extent && (drawnSlide < 0 || now-lastSlidePaint >= 16)) {
      const uint32_t started = micros();
      composePageSlide(canvas.buffer, drawerBackdrop, drawerSheet, prefs.quarter, pageSlide.direction, extent);
      composeUs = micros()-started;
      stageUiFrame(canvas.buffer, "transition");
      drawnSlide = extent;
      lastSlidePaint = now;
      ++slideFrames;
    }
    finishUiFrame(modal);
    return;
  }
  if (view != View::Data && (needsPaint || sliderDirty || now-lastInfoPaint >= 1000)) {
    String ip = boardIp();
    if (needsPaint || ip != shownIp) {
      renderLocal(view, ip);
      stageUiFrame(canvas.buffer, viewName(view));
    } else if (sliderDirty && view == View::Settings) {
      const auto state = sheetInputs("");
      LocalArt art{canvas,state};
      const SettingsControls controls{canvas.width(),canvas.height()};
      if (brightnessPreview >= 0) art.drawBrightness(controls);
      if (intervalPreview >= 0) art.drawInterval(controls);
      stageUiFrame(canvas.buffer, "settings");
    }
    shownIp = ip;
    lastInfoPaint = now;
  } else if (view == View::Data && needsPaint) {
    if (uint16_t *page = pagePixels(current, canvas.buffer)) stageUiFrame(page, "data");
  }
  needsPaint = false;
  sliderDirty = false;
  finishUiFrame(modal);
}
}

void setup() {
  uint8_t mac[6];
  if (esp_efuse_mac_get_default(mac) == ESP_OK)
    snprintf(boardId,sizeof(boardId),"%02x%02x%02x%02x%02x%02x",mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
  do { bootId = esp_random(); } while (!bootId);
  panelPort.setRxBufferSize(32768);
  panelPort.begin(115200);
  panelPort.setTxTimeoutMs(20);
  mouseHid::beginUsb(boardId);
  uiLock = xSemaphoreCreateMutex();
  i2cLock = xSemaphoreCreateMutex();
  mirrorLock = xSemaphoreCreateMutex();
  if (!uiLock || !i2cLock || !mirrorLock) { boardError = "MEMORY"; return; }
  storageReady = preferences.begin("desk-panel", false);
  const size_t storedSize = storageReady ? preferences.getBytesLength("display") : 0;
  if (storedSize >= 3 && storedSize <= sizeof(prefs)) {
    DisplayPrefs saved;
    if (preferences.getBytes("display", &saved, storedSize) == storedSize &&
        saved.brightness >= 10 && saved.brightness <= 100 && validInterval(saved.interval) && saved.quarter < 4) {
      if (saved.interval) saved.lastInterval = saved.interval;
      if (!saved.lastInterval || !validInterval(saved.lastInterval)) saved.lastInterval = 10;
      if (saved.light > 1) saved.light = 0;
      if (saved.mouseSpeed < 1 || saved.mouseSpeed > 5) saved.mouseSpeed = DefaultMouseSpeed;
      if (saved.scrollReversed > 1) saved.scrollReversed = DefaultScrollReversed;
      prefs = saved;
    }
  }
  pinMode(BootButtonPin, INPUT_PULLUP);
  if (!beginScreen()) boardError = "DISPLAY";
  uint8_t timing;
  if (readReg(Axp2101, 0x27, timing)) pmicOffSeconds = 4 + 2*((timing >> 2) & 3);
  uint8_t offSource;
  if (readReg(Axp2101, 0x21, offSource)) lastPowerOffSource = offSource;
  usbData = static_cast<uint8_t *>(ps_malloc(panel::MaxPayload));
  netData = static_cast<uint8_t *>(ps_malloc(panel::MaxPayload));
  for (auto &orientation : pages) for (auto &page : orientation) {
    page = static_cast<uint16_t *>(ps_malloc(panel::Pixels*sizeof(uint16_t)));
    if (!page) boardError = "PSRAM";
  }
  drawerSheet = static_cast<uint16_t *>(ps_malloc(panel::Pixels*sizeof(uint16_t)));
  drawerBackdrop = static_cast<uint16_t *>(ps_malloc(panel::Pixels*sizeof(uint16_t)));
  if (!canvas.begin() || !usbData || !netData || !drawerSheet || !drawerBackdrop) boardError = "PSRAM";
  canvas.setRotation(prefs.quarter);
  canvas.setTextWrap(false);
  mirror.pixels = static_cast<uint16_t *>(ps_malloc(Pixels*sizeof(uint16_t)));
  if (screen && !boardError) {
    touchQueue = xQueueCreate(64,sizeof(TouchReport));
    keyQueue = xQueueCreate(64,sizeof(KeySample));
    if (!touchQueue || !keyQueue || xTaskCreatePinnedToCore(captureTouch,"touch-sample",4096,nullptr,3,
                                               &touchTask,xPortGetCoreID()) != pdPASS) boardError = "TOUCH";
  }
  WiFi.persistent(false);
  if (storageReady && preferences.getBytesLength("network") == sizeof(profile)) {
    if (preferences.getBytes("network", &profile, sizeof(profile)) == sizeof(profile) &&
        profile.ssid[32] == 0 && profile.password[64] == 0 && profile.key[32] == 0 &&
        strlen(profile.key) == 32 && isHex(profile.key)) connectWifi();
    else profile = {};
  }
  serviceUi();
}

void loop() {
  if (uiLock) {
    serviceUsb();
    serviceWifi();
    serviceUi();
  }
  delay(1);
}
