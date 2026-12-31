// Wireless CAN logger: ESP32-C3 SuperMini + SN65HVD230 (3.3 V).
//
// Wiring:  SN65HVD230 3V3 -> 3V3, GND -> GND, CTX/D -> GPIO4, CRX/R -> GPIO5,
//          CANH/CANL -> machine CAN bus.
//          microSD (3.3 V module, card FAT32) 3V3 -> 3V3, GND -> GND, SCK -> GPIO6,
//          MOSI/DI -> GPIO7, MISO/DO -> GPIO10, CS -> GPIO3. Works without a card too.
//          Battery + -> 100 kOhm -> GPIO0 -> 100 kOhm -> GND (optional).
//          A capacitor of 10 nF to 1 uF from GPIO0 to GND makes the reading steadier; not required.
//          Power supply and battery: see wiring.svg.
// Arduino IDE: board "ESP32C3 Dev Module", "USB CDC On Boot: Enabled".
//
// The device only listens. It never sends or acknowledges anything on the CAN bus.
// Record format and commands: see wireless.py, which is the other end of the link.

#include <SD.h>
#include <SPI.h>
#include <WiFi.h>
#include <atomic>
#include "driver/twai.h"
#include "esp_timer.h"
#include "lwip/sockets.h"
#include "record_buffer.h"
#include "trc_format.h"

#define WIFI_NAME "CAN-Logger"
#define WIFI_PASSWORD ""  // <-- set your own password, 8 characters or more
static_assert(sizeof(WIFI_PASSWORD) >= 9, "Set WIFI_PASSWORD above: 8 characters or more");

const uint32_t DEFAULT_BITRATE = 250000;  // used until a laptop selects another one

const gpio_num_t PIN_CAN_TX = GPIO_NUM_4;
const gpio_num_t PIN_CAN_RX = GPIO_NUM_5;
const int PIN_SD_SCK = 6, PIN_SD_MOSI = 7, PIN_SD_MISO = 10, PIN_SD_CS = 3;
const int PIN_LED = 8;  // blue LED on the SuperMini, on when LOW
const int PIN_BATTERY = 0;  // -1 if you left out the two battery resistors: a loose pin reads nonsense
const float BATTERY_FACTOR = 2.0;  // two equal resistors; adjust if a multimeter shows another voltage
const int TCP_PORT = 3333;
const uint32_t PROTOCOL_VERSION = 1;

enum : uint8_t { TYPE_FRAME = 1, TYPE_STATUS = 2, TYPE_HELLO = 3, TYPE_ERROR = 4 };
enum : uint32_t { ERROR_BUSY = 1, ERROR_BITRATE = 2 };

// Defined up here because the Arduino IDE declares all functions before the first one.
struct Laptop {
  int fd = -1;
  uint32_t heardMs = 0;
  char line[80];
  size_t length = 0;
};

RecordBuffer buffer;    // the CAN task writes, loop() sends it over Wi-Fi
RecordBuffer sdBuffer;  // the CAN task writes, the SD card task reads
std::atomic<uint32_t> wantedBitrate{DEFAULT_BITRATE};
std::atomic<uint32_t> frameCount{0};  // same as Record.seq
std::atomic<uint32_t> lastFrameMs{0};
std::atomic<uint8_t> battery{0};  // in 20 mV, 0 = not measured
uint32_t bootId = 0;

// ---- microSD card: records all messages as .trc files, with or without a laptop

enum : uint8_t { SD_NONE = 0, SD_RECORDING = 1, SD_ERROR = 2 };
std::atomic<uint8_t> sdState{SD_NONE};
std::atomic<uint32_t> sdLost{0}, sdFileNumber{0};

// The ESP32 has no clock. The laptop sends its local time when it connects.
std::atomic<bool> clockKnown{false};
uint64_t clockOffsetUs = 0;  // written once, before clockKnown is set

class CardWriter {
 public:
  void run() {
    for (;;) {
      if (!mounted_ && !mount()) {
        sdBuffer.clear();
        haveSeq_ = false;
        vTaskDelay(pdMS_TO_TICKS(5000));
        continue;
      }
      const Record *record = sdBuffer.next();
      if (record) {
        write(*record);
        sdBuffer.freeSent();
      }
      if (mounted_ && millis() - flushedMs_ >= 1000) flush();
      if (!record) vTaskDelay(pdMS_TO_TICKS(5));
    }
  }

 private:
  bool mount() {
    SD.end();
    if (!SD.begin(PIN_SD_CS, SPI, 20000000)) return false;
    // Continue after the highest number on the card; existing files are never changed.
    uint32_t highest = 0;
    File root = SD.open("/");
    for (File entry = root.openNextFile(); entry; entry = root.openNextFile()) {
      unsigned long number;
      if (sscanf(entry.name(), "CAN_%lu.trc", &number) == 1 && number > highest) highest = number;
    }
    number_ = highest;
    mounted_ = true;
    sdState.store(SD_RECORDING);
    return true;
  }

  void fail() {
    sdLost.fetch_add(linesInText_);
    linesInText_ = textLength_ = 0;
    file_.close();
    open_ = mounted_ = false;
    sdState.store(SD_ERROR);  // card full, removed or broken; mount() tries again
  }

  void openFile(const Record &first) {
    char name[24];
    snprintf(name, sizeof(name), "/CAN_%04lu.trc", (unsigned long)++number_);
    file_ = SD.open(name, FILE_WRITE);
    if (!file_) {
      fail();
      return;
    }
    fileClock_ = clockKnown.load();
    fileBitrate_ = wantedBitrate.load();
    startUs_ = first.time_us;
    lines_ = fileSize_ = 0;
    lastCode_ = 0;
    textLength_ = trcHeader(text_, sizeof(text_), fileClock_ ? clockOffsetUs + startUs_ : 0,
                            fileBitrate_);
    open_ = true;
    sdFileNumber.store(number_);
  }

  void write(const Record &record) {
    bool frame = record.type == TYPE_FRAME;
    // A new file when the time of day becomes known, the bit rate changes, or at 100 MB.
    if (open_ && (fileClock_ != clockKnown.load() || fileBitrate_ != wantedBitrate.load() ||
                  fileSize_ >= 100000000UL)) {
      flush();
      if (open_) file_.close();
      open_ = false;
    }
    if (!mounted_) return;
    if (!open_) {
      if (!frame) return;  // no empty files
      openFile(record);
      if (!open_) return;
    }
    uint32_t missing = haveSeq_ ? record.seq - lastSeq_ - (frame ? 1 : 0) : 0;
    haveSeq_ = true;
    lastSeq_ = record.seq;
    if (missing) {
      sdLost.fetch_add(missing);
      add(trcWarning(line_, sizeof(line_), ++lines_, startUs_, record.time_us, 0x40));
    }
    if (frame) {
      add(trcFrame(line_, sizeof(line_), ++lines_, startUs_, record));
    } else if (record.id != lastCode_) {
      lastCode_ = record.id;
      if (record.id) add(trcWarning(line_, sizeof(line_), ++lines_, startUs_, record.time_us, record.id));
    }
  }

  void add(int length) {
    if (textLength_ + length > sizeof(text_)) save();
    if (!open_) return;
    memcpy(text_ + textLength_, line_, length);
    textLength_ += length;
    linesInText_++;
  }

  void save() {
    if (!open_ || !textLength_) return;
    if (file_.write((const uint8_t *)text_, textLength_) != textLength_) {
      fail();
      return;
    }
    fileSize_ += textLength_;
    linesInText_ = textLength_ = 0;
  }

  // Once a second, so that switching the power off loses about one second at most.
  void flush() {
    save();
    if (open_) file_.flush();
    flushedMs_ = millis();
  }

  File file_;
  bool mounted_ = false, open_ = false, fileClock_ = false, haveSeq_ = false;
  uint32_t number_ = 0, fileBitrate_ = 0, lines_ = 0, fileSize_ = 0, lastSeq_ = 0, lastCode_ = 0;
  uint32_t flushedMs_ = 0, linesInText_ = 0;
  uint64_t startUs_ = 0;
  size_t textLength_ = 0;
  char text_[4096], line_[128];
};

CardWriter card;

void cardTask(void *) { card.run(); }

// ---- CAN

bool startCan(uint32_t bitrate) {
  twai_general_config_t general =
      TWAI_GENERAL_CONFIG_DEFAULT(PIN_CAN_TX, PIN_CAN_RX, TWAI_MODE_LISTEN_ONLY);
  general.rx_queue_len = 128;
  general.tx_queue_len = 0;
  twai_timing_config_t timing;
  switch (bitrate) {
    case 125000: timing = TWAI_TIMING_CONFIG_125KBITS(); break;
    case 250000: timing = TWAI_TIMING_CONFIG_250KBITS(); break;
    case 500000: timing = TWAI_TIMING_CONFIG_500KBITS(); break;
    case 1000000: timing = TWAI_TIMING_CONFIG_1MBITS(); break;
    default: return false;
  }
  twai_filter_config_t filter = TWAI_FILTER_CONFIG_ACCEPT_ALL();
  if (twai_driver_install(&general, &timing, &filter) != ESP_OK) return false;
  if (twai_start() != ESP_OK) {
    twai_driver_uninstall();
    return false;
  }
  return true;
}

void canTask(void *) {
  uint32_t running = 0, seq = 0, missedBefore = 0, errorsBefore = 0, lastStatusMs = 0;
  for (;;) {
    uint32_t wanted = wantedBitrate.load();
    if (wanted != running) {
      if (running) {
        twai_stop();
        twai_driver_uninstall();
      }
      running = startCan(wanted) ? wanted : 0;
      missedBefore = errorsBefore = 0;
    }
    if (!running) {
      vTaskDelay(pdMS_TO_TICKS(100));
      continue;
    }

    twai_message_t message;
    if (twai_receive(&message, pdMS_TO_TICKS(50)) == ESP_OK) {
      Record record = {};
      record.type = TYPE_FRAME;
      record.flags = (message.extd ? 1 : 0) | (message.rtr ? 2 : 0);
      record.dlc = message.data_length_code > 8 ? 8 : message.data_length_code;
      record.id = message.identifier;
      record.time_us = esp_timer_get_time();
      record.seq = ++seq;
      if (!message.rtr) memcpy(record.data, message.data, record.dlc);
      buffer.push(record);
      sdBuffer.push(record);
      lastFrameMs.store(millis());
    }

    if (millis() - lastStatusMs >= 500) {
      lastStatusMs = millis();
      twai_status_info_t info;
      if (twai_get_status_info(&info) == ESP_OK) {
        uint32_t missed = info.rx_missed_count + info.rx_overrun_count;
        seq += missed - missedBefore;  // frames the CAN driver had to drop
        missedBefore = missed;
        Record record = {};
        record.type = TYPE_STATUS;
        record.flags = sdState.load();
        record.reserved = battery.load();
        uint32_t lost = sdLost.load(), number = sdFileNumber.load();
        memcpy(record.data, &lost, 4);
        memcpy(record.data + 4, &number, 4);
        if (info.rx_error_counter >= 128) record.id = 0x40000;    // BUSPASSIVE
        else if (info.rx_error_counter >= 96) record.id = 0x8;    // BUSHEAVY
        else if (info.bus_error_count != errorsBefore) record.id = 0x4;  // BUSLIGHT
        errorsBefore = info.bus_error_count;
        record.time_us = esp_timer_get_time();
        record.seq = seq;
        buffer.push(record);
        sdBuffer.push(record);
      }
    }
    frameCount.store(seq);
  }
}

// ---- Wi-Fi link; all sockets are non-blocking so that loop() never hangs

int listener = -1;
Laptop active;  // gets the CAN data
Laptop guest;   // connected, but has not sent START yet
uint32_t activeSession = 0;
uint8_t out[sizeof(Record) * 40];
size_t outLength = 0, outSent = 0;

void closeClient(Laptop &client) {
  if (client.fd >= 0) close(client.fd);
  client.fd = -1;
  client.length = 0;
}

// Returns true when client.line holds a complete line. Closes the client on errors.
bool readLine(Laptop &client) {
  char c;
  while (client.fd >= 0) {
    int n = recv(client.fd, &c, 1, MSG_DONTWAIT);
    if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return false;
    if (n <= 0) {
      closeClient(client);
      return false;
    }
    if (c == '\n') {
      client.line[client.length] = 0;
      client.length = 0;
      client.heardMs = millis();
      return true;
    }
    if (client.length >= sizeof(client.line) - 1) {
      closeClient(client);
      return false;
    }
    client.line[client.length++] = c;
  }
  return false;
}

void refuse(uint32_t code) {
  Record record = {};
  record.type = TYPE_ERROR;
  record.id = code;
  send(guest.fd, &record, sizeof(record), MSG_DONTWAIT);
  closeClient(guest);
}

void startSession() {
  unsigned long bitrate = 0, session = 0, lastSeq = 0, seconds = 0, millisecond = 0;
  if (sscanf(guest.line, "START %lu %lu %lu %lu %lu", &bitrate, &session, &lastSeq, &seconds,
             &millisecond) != 5) {
    closeClient(guest);
    return;
  }
  if (bitrate != 125000 && bitrate != 250000 && bitrate != 500000 && bitrate != 1000000) {
    refuse(ERROR_BITRATE);
    return;
  }
  bool same = session == activeSession && bitrate == wantedBitrate.load();
  if (active.fd >= 0 && session != activeSession) {
    refuse(ERROR_BUSY);
    return;
  }
  if (!clockKnown.load()) {
    clockOffsetUs = seconds * 1000000ULL + millisecond * 1000ULL - esp_timer_get_time();
    clockKnown.store(true);
  }
  closeClient(active);
  active = guest;
  guest.fd = -1;
  guest.length = 0;
  // The same session after a Wi-Fi dropout continues after the last message it received.
  if (same) buffer.resume(lastSeq);
  else buffer.clear();
  activeSession = session;
  wantedBitrate.store(bitrate);

  Record hello = {};
  hello.type = TYPE_HELLO;
  hello.id = PROTOCOL_VERSION;
  hello.time_us = esp_timer_get_time();
  hello.seq = frameCount.load();
  uint32_t bitrate32 = bitrate;
  memcpy(hello.data, &bitrate32, 4);
  memcpy(hello.data + 4, &bootId, 4);
  memcpy(out, &hello, sizeof(hello));
  outLength = sizeof(hello);
  outSent = 0;
}

void sendRecords() {
  while (active.fd >= 0) {
    if (outSent == outLength) {
      outSent = outLength = 0;
      while (outLength < sizeof(out)) {
        const Record *record = buffer.next();
        if (!record) break;
        memcpy(out + outLength, record, sizeof(Record));
        outLength += sizeof(Record);
      }
      if (!outLength) return;
    }
    int n = send(active.fd, out + outSent, outLength - outSent, MSG_DONTWAIT);
    if (n > 0) {
      outSent += n;
    } else {
      if (errno != EAGAIN && errno != EWOULDBLOCK && errno != ENOMEM) closeClient(active);
      return;
    }
  }
}

void measureBattery() {
  static uint32_t measuredMs = 0;
  if (PIN_BATTERY < 0 || (measuredMs && millis() - measuredMs < 2000)) return;
  measuredMs = millis();
  uint32_t sum = 0;
  for (int i = 0; i < 16; i++) sum += analogReadMilliVolts(PIN_BATTERY);
  float millivolts = sum / 16.0f * BATTERY_FACTOR;
  // Outside this range there is no lithium battery, or the resistors are missing.
  battery.store(millivolts > 2400 && millivolts < 4600 ? (uint8_t)(millivolts / 20 + 0.5f) : 0);
}

uint32_t roomFor(uint32_t records) {
  while (records > 256 && records * sizeof(Record) + 60000 > ESP.getFreeHeap()) records /= 2;
  return records;
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, HIGH);
  bootId = esp_random();

  WiFi.mode(WIFI_AP);
  WiFi.softAP(WIFI_NAME, WIFI_PASSWORD, 6, 0, 2);
  WiFi.setSleep(false);  // power saving would add delay
  // If the Wi-Fi is unstable on your SuperMini, try: WiFi.setTxPower(WIFI_POWER_8_5dBm);

  // Leave 60 kB for Wi-Fi. The card buffer covers the pauses that SD cards make.
  if (!sdBuffer.begin(roomFor(2048)) || !buffer.begin(roomFor(4096))) {
    Serial.println("Not enough memory, restarting");
    delay(2000);
    ESP.restart();
  }

  listener = socket(AF_INET, SOCK_STREAM, 0);
  sockaddr_in address = {};
  address.sin_family = AF_INET;
  address.sin_port = htons(TCP_PORT);
  address.sin_addr.s_addr = htonl(INADDR_ANY);
  if (listener < 0 || bind(listener, (sockaddr *)&address, sizeof(address)) != 0 ||
      listen(listener, 2) != 0) {
    Serial.println("Cannot open the network port, restarting");
    delay(2000);
    ESP.restart();
  }
  fcntl(listener, F_SETFL, fcntl(listener, F_GETFL, 0) | O_NONBLOCK);

  SPI.begin(PIN_SD_SCK, PIN_SD_MISO, PIN_SD_MOSI, PIN_SD_CS);
  xTaskCreate(canTask, "can", 4096, nullptr, 20, nullptr);
  xTaskCreate(cardTask, "card", 6144, nullptr, 1, nullptr);
  Serial.printf("Wi-Fi %s, address %s, port %d, buffer %u messages, card buffer %u\n", WIFI_NAME,
                WiFi.softAPIP().toString().c_str(), TCP_PORT, (unsigned)buffer.size(),
                (unsigned)sdBuffer.size());
}

void loop() {
  if (guest.fd < 0) {
    int fd = accept(listener, nullptr, nullptr);
    if (fd >= 0) {
      int yes = 1;
      setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof(yes));
      guest.fd = fd;
      guest.length = 0;
      guest.heardMs = millis();
    }
  }
  if (guest.fd >= 0) {
    if (readLine(guest)) startSession();
    else if (guest.fd >= 0 && millis() - guest.heardMs > 2000) closeClient(guest);
  }
  while (readLine(active)) {  // also shows that the laptop is still there
    unsigned long seq;
    if (sscanf(active.line, "ACK %lu", &seq) == 1) buffer.confirm(seq);
  }
  if (active.fd >= 0 && millis() - active.heardMs > 4000) closeClient(active);
  sendRecords();
  measureBattery();

  // LED on: CAN messages arrive and are saved on the card. Fast blinking: they arrive, but are
  // not saved on a card. Short flash every 2 s: running, but no CAN messages.
  bool receiving = lastFrameMs.load() && millis() - lastFrameMs.load() < 500;
  bool on = !receiving ? millis() % 2000 < 50
                       : sdState.load() == SD_RECORDING || millis() % 250 < 125;
  digitalWrite(PIN_LED, on ? LOW : HIGH);
  delay(1);
}
