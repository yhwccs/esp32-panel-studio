#include "MouseHid.h"
#include "MouseReports.h"
#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEHIDDevice.h>
#include <BLESecurity.h>
#include <USB.h>
#include <USBHIDMouse.h>
#include <tusb.h>
#include <atomic>
#include <host/ble_hs.h>

namespace panel::mouseHid {
namespace {
// Three buttons, followed by signed relative X, Y and wheel counts. In HID
// over GATT the report ID is in the Report Reference descriptor, not the data.
uint8_t reportMap[] = {
  0x05,0x01, 0x09,0x02, 0xa1,0x01, 0x85,0x01, // Generic Desktop / Mouse, report 1
  0x09,0x01, 0xa1,0x00,                       // Pointer / Physical
  0x05,0x09, 0x19,0x01, 0x29,0x03,             // Button 1..3
  0x15,0x00, 0x25,0x01, 0x95,0x03, 0x75,0x01, 0x81,0x02,
  0x95,0x01, 0x75,0x05, 0x81,0x03,             // Five padding bits
  0x05,0x01, 0x09,0x30, 0x09,0x31, 0x09,0x38,   // X, Y, wheel
  0x15,0x81, 0x25,0x7f, 0x75,0x08, 0x95,0x03, 0x81,0x06, 0xc0,0xc0
};

enum class Startup { Idle, Starting, Started, Failed };
std::atomic<Startup> startup{Startup::Idle};
std::atomic<bool> active{false}, encrypted{false}, subscribed{false};
USBHIDRelativeMouse usbMouse;
std::atomic<bool> usbConfigured{false};
std::atomic<uint32_t> usbSession{0};
bool usingUsb = false;
uint32_t selectedUsbSession = 0;
uint8_t usbButtons = 0;
bool usbReleasePending = false;
std::atomic<bool> acceptingPeer{false};
std::atomic<uint8_t> powerLevel{0};
std::atomic<uint16_t> peer{BLE_HS_CONN_HANDLE_NONE};
std::atomic<uint32_t> session{0};
BLEServer *server;
BLEAdvertising *advertising;
BLECharacteristic *input;
BLEHIDDevice *hidDevice;
bool advertisingFailed = false;
uint32_t lastAdCheck;

void usbEvent(void *, esp_event_base_t, int32_t id, void *) {
  if (id == ARDUINO_USB_STARTED_EVENT || id == ARDUINO_USB_STOPPED_EVENT) {
    usbConfigured = id == ARDUINO_USB_STARTED_EVENT;
    ++usbSession;
  }
}

bool bluetoothWanted() { return active.load() && !wired(); }

class Callbacks : public BLEServerCallbacks, public BLECharacteristicCallbacks,
                  public BLESecurityCallbacks {
  void onConnect(BLEServer *s, ble_gap_conn_desc *desc) override {
    uint16_t empty = BLE_HS_CONN_HANDLE_NONE;
    if (!bluetoothWanted() || !peer.compare_exchange_strong(empty, desc->conn_handle)) {
      s->disconnect(desc->conn_handle);
      return;
    }
    acceptingPeer = true;
    if (!bluetoothWanted()) s->disconnect(desc->conn_handle);
  }
  void onDisconnect(BLEServer *, ble_gap_conn_desc *desc) override {
    if (peer.load() != desc->conn_handle) return;
    acceptingPeer = false;
    subscribed = false;
    encrypted = false;
    ++session;
    peer = BLE_HS_CONN_HANDLE_NONE;
  }
  void onSubscribe(BLECharacteristic *, ble_gap_conn_desc *desc, uint16_t flags) override {
    if (peer.load() != desc->conn_handle) return;
    subscribed = (flags & 1) != 0;
    if (!(flags & 1)) ++session;
  }
  bool onSecurityRequest() override { return bluetoothWanted(); }
  void onAuthenticationComplete(ble_gap_conn_desc *desc, int status) override {
    if (peer.load() != desc->conn_handle) return;
    encrypted = !status && desc->sec_state.encrypted;
  }
} callbacks;

bool initialize() {
  if (!BLEDevice::init("Panel Mouse")) return false;
  BLESecurity::setCapability(ESP_IO_CAP_NONE);
  BLESecurity::setAuthenticationMode(true, false, true);
  BLEDevice::setSecurityCallbacks(&callbacks);
  server = BLEDevice::createServer();
  if (!server) return false;
  server->setCallbacks(&callbacks);
  static BLEHIDDevice hid(server);
  hidDevice = &hid;
  hid.hidInfo(0, 0x02); // Normally connectable, no remote wake.
  // PnP ID uses the board chip vendor's Bluetooth SIG company identifier.
  const uint8_t pnp[] = {1, 0xe5, 0x02, 0, 0, 1, 0};
  hid.deviceInfo()->getCharacteristic(BLEUUID(uint16_t(0x2a50)))->setValue(pnp, sizeof(pnp));
  hid.reportMap(reportMap, sizeof(reportMap));
  input = hid.inputReport(1);
  input->setCallbacks(&callbacks);
  const uint8_t neutral[4] = {};
  input->setValue(neutral, sizeof(neutral));
  hid.setBatteryLevel(powerLevel.load());
  hid.startServices();
  advertising = BLEDevice::getAdvertising();
  if (!server->isStarted() || !advertising) return false;
  advertising->addServiceUUID(hid.hidService()->getUUID());
  advertising->setAppearance(HID_MOUSE);
  advertising->setScanResponse(true);
  return true;
}

// The first BLE stack sync waits for the radio. Run it independently of the
// display, touch sampling and USB frame reader.
void initializeTask(void *) {
  startup = initialize() ? Startup::Started : Startup::Failed;
  vTaskDelete(nullptr);
}

// Only the UI task writes the queue. Coalesce adjacent motion samples but keep
// button edges in order, even when a busy radio has to retry a release.
MouseReports reports;
uint32_t queuedSession = 0;

bool currentSession() {
  if (wired() != usingUsb || selectedUsbSession != usbSession.load()) return false;
  if (usingUsb) {
    if (tud_suspended()) {
      // Keep this input on the plugged-in PC even if it disables remote wake.
      tud_remote_wakeup();
      return false;
    }
    return active.load();
  }
  const auto current = session.load();
  if (current != queuedSession || !ready()) {
    reports.clear();
    queuedSession = current;
  }
  return ready();
}

bool sendBluetooth(uint16_t connection, uint8_t buttons, int x, int y, int wheel) {
  const uint8_t bytes[] = {buttons, uint8_t(x), uint8_t(y), uint8_t(wheel)};
  auto *packet = ble_hs_mbuf_from_flat(bytes, sizeof(bytes));
  return packet && ble_gatts_notify_custom(connection, input->getHandle(), packet) == 0;
}

bool sendUsb(uint8_t buttons, int x, int y, int wheel) {
  if (!wired() || !tud_hid_n_ready(0)) return false;
  // Submit once. A busy interrupt endpoint leaves the report in our queue.
  // Waiting for a completion timeout here could replay an accepted delta.
  if (!tud_hid_n_mouse_report(0, HID_REPORT_ID_MOUSE, buttons, x, y, wheel, 0)) return false;
  usbButtons = buttons;
  return true;
}

void startBluetooth() {
  advertisingFailed = false;
  lastAdCheck = millis() - 500;
  const auto state = startup.load();
  if (state == Startup::Started) hidDevice->setBatteryLevel(powerLevel.load());
  if (state == Startup::Idle || state == Startup::Failed) {
    startup = Startup::Starting;
    if (xTaskCreate(initializeTask, "mouse-ble-init", 6144, nullptr, 1, nullptr) != pdPASS)
      startup = Startup::Failed;
  }
}

void stopBluetooth() {
  const uint16_t connection = peer.load();
  if (acceptingPeer.load() && encrypted.load() && subscribed.load())
    sendBluetooth(connection, 0, 0, 0, 0);
  acceptingPeer = false;
  if (startup.load() != Startup::Started) return;
  advertising->stop();
  const auto connected = peer.load();
  if (connected != BLE_HS_CONN_HANDLE_NONE) server->disconnect(connected);
}

void selectTransport() {
  const bool usb = wired();
  const uint32_t generation = usbSession.load();
  if (usingUsb == usb && generation == selectedUsbSession) return;
  selectedUsbSession = generation;
  reports.clear();
  usbButtons = 0;
  usbReleasePending = false;
  if (usingUsb == usb) return;
  usingUsb = usb;
  if (usb) stopBluetooth();
  else if (active.load()) startBluetooth();
}
}

void beginUsb(const char *boardId) {
  USB.PID(0x0002);
  USB.productName("Panel Studio Mouse");
  String serial = String("PANEL") + boardId;
  serial.toUpperCase();
  USB.serialNumber(serial.c_str());
  USB.usbAttributes(TUSB_DESC_CONFIG_ATT_SELF_POWERED | TUSB_DESC_CONFIG_ATT_REMOTE_WAKEUP);
  USB.onEvent(usbEvent);
  usbMouse.begin();
  USB.begin();
}

void sampleUsbPower(bool present) {
  // The S3's internal PHY can report suspend rather than disconnect on this
  // battery-powered board. A new USB configuration is required after VBUS loss.
  if (!present && usbConfigured.exchange(false)) ++usbSession;
}

bool wired() { return usbConfigured.load() && tud_mounted(); }
bool ready() {
  return active.load() && (wired() || (acceptingPeer.load() && encrypted.load() && subscribed.load()));
}
bool available() { return wired() || (startup.load() != Startup::Failed && !advertisingFailed); }

void enter(uint8_t batteryPercent) {
  powerLevel = batteryPercent <= 100 ? batteryPercent : 0;
  selectTransport();
  active = true;
  reports.clear();
  if (!usingUsb) startBluetooth();
}

void leave() {
  if (usingUsb) usbReleasePending = usbButtons != 0;
  else stopBluetooth();
  active = false;
  acceptingPeer = false;
  reports.clear();
}

void service() {
  selectTransport();
  if (usingUsb) {
    if (usbReleasePending) {
      if (sendUsb(0, 0, 0, 0)) usbReleasePending = false;
      return;
    }
    if (!active.load()) return;
    if (tud_suspended()) {
      reports.clear();
      usbReleasePending = usbButtons != 0;
      return;
    }
    reports.flush(sendUsb);
    return;
  }
  if (!active.load() || startup.load() != Startup::Started) return;
  const uint16_t connection = peer.load();
  if (connection == BLE_HS_CONN_HANDLE_NONE && millis() - lastAdCheck >= 500) {
    lastAdCheck = millis();
    advertisingFailed = !advertising->isAdvertising() && !advertising->start();
  }
  if (!currentSession()) return;
  reports.flush([connection](uint8_t buttons, int x, int y, int wheel) {
    return !wired() && sendBluetooth(connection, buttons, x, y, wheel);
  });
}

void move(int dx, int dy) { if (currentSession()) reports.motion(dx, dy, 0); }
void scroll(int steps) { if (currentSession()) reports.motion(0, 0, steps); }
void click(bool right) { if (currentSession()) reports.click(right ? 2 : 1); }
void middleClick() { if (currentSession()) reports.click(4); }
}
