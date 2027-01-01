// SAR distress beacon firmware (ESP32 + SX1276 LoRa + u-blox/ATGM GNSS)
//
// Cycle: wake -> power GNSS -> wait for fix (bounded) -> transmit -> power down -> deep sleep.
// SOS button (EXT0 wake) latches SOS mode: the beacon then transmits more often until power-cycled.
//
// Pin map (change to match your wiring):
//   LoRa SX1276 : NSS=5 SCK=18 MISO=19 MOSI=23 DIO0=26 RST=14 DIO1=33
//   GNSS UART2  : RX=16 (GNSS TX) TX=17 (GNSS RX), power via MOSFET on GPIO 25
//   SOS button  : GPIO 4 to GND (internal pull-up; must be an RTC-capable pin)
//   Battery     : divider (100k/100k) into GPIO 34 (ADC1)

#include <Arduino.h>
#include <RadioLib.h>
#include <TinyGPSPlus.h>
#include <esp_sleep.h>
#include <esp_system.h>   // esp_read_mac (also pulls in esp_mac.h on newer cores)
#include <cmath>
#include <time.h>
#include "packet.h"

// ---- pins ----
#define PIN_LORA_NSS  5
#define PIN_LORA_DIO0 26
#define PIN_LORA_RST  14
#define PIN_LORA_DIO1 33
#define PIN_GNSS_RX   16
#define PIN_GNSS_TX   17
#define PIN_GNSS_PWR  25
#define PIN_SOS       GPIO_NUM_4
#define PIN_BATT_ADC  34

// ---- timing / power policy ----
#define NORMAL_INTERVAL_S   600     // heartbeat every 10 min when not in SOS
#define SOS_INTERVAL_S      60      // every minute in SOS mode
#define GNSS_FIX_TIMEOUT_MS 60000   // give up waiting for a fresh fix after 60 s
#define GNSS_MAX_HDOP_X10   50      // accept fix only if HDOP <= 5.0 ...
#define GNSS_SETTLE_MS      3000    // ... and keep listening briefly after first fix to improve it
#define LOW_BATT_MV         3500
#define BATT_DIVIDER        2.0f    // 100k/100k

// State kept across deep sleep (RTC slow memory)
RTC_DATA_ATTR static uint16_t g_seq = 0;
RTC_DATA_ATTR static bool     g_sos = false;
RTC_DATA_ATTR static bool     g_have_last = false;
RTC_DATA_ATTR static int32_t  g_last_lat_e7 = 0;
RTC_DATA_ATTR static int32_t  g_last_lon_e7 = 0;
RTC_DATA_ATTR static uint32_t g_last_epoch = 0;

SX1276 radio = new Module(PIN_LORA_NSS, PIN_LORA_DIO0, PIN_LORA_RST, PIN_LORA_DIO1);
TinyGPSPlus gps;
HardwareSerial gnssSerial(2);

static uint32_t beaconId() {
  uint8_t mac[6];
  esp_read_mac(mac, ESP_MAC_WIFI_STA);
  return ((uint32_t)mac[2] << 24) | ((uint32_t)mac[3] << 16) | ((uint32_t)mac[4] << 8) | mac[5];
}

static uint16_t readBatteryMv() {
  analogSetPinAttenuation(PIN_BATT_ADC, ADC_11db);
  uint32_t acc = 0;
  for (int i = 0; i < 16; i++) acc += analogReadMilliVolts(PIN_BATT_ADC);
  return (uint16_t)((acc / 16.0f) * BATT_DIVIDER);
}

static uint32_t gpsEpoch() {
  if (!gps.date.isValid() || !gps.time.isValid() || gps.date.year() < 2024) return 0;
  struct tm t = {};
  t.tm_year = gps.date.year() - 1900;
  t.tm_mon  = gps.date.month() - 1;
  t.tm_mday = gps.date.day();
  t.tm_hour = gps.time.hour();
  t.tm_min  = gps.time.minute();
  t.tm_sec  = gps.time.second();
  // timegm equivalent without TZ side effects
  static const int cum[] = {0,31,59,90,120,151,181,212,243,273,304,334};
  int y = t.tm_year + 1900;
  long days = (y - 1970) * 365L + ((y - 1969) / 4) - ((y - 1901) / 100) + ((y - 1601) / 400);
  days += cum[t.tm_mon] + (t.tm_mday - 1);
  if (t.tm_mon > 1 && ((y % 4 == 0 && y % 100 != 0) || y % 400 == 0)) days++;
  return (uint32_t)(days * 86400L + t.tm_hour * 3600L + t.tm_min * 60L + t.tm_sec);
}

// Returns true if a fresh, good-quality fix was obtained within the timeout.
static bool acquireFix() {
  digitalWrite(PIN_GNSS_PWR, HIGH);
  gnssSerial.begin(9600, SERIAL_8N1, PIN_GNSS_RX, PIN_GNSS_TX);
  uint32_t start = millis();
  uint32_t goodSince = 0;
  while (millis() - start < GNSS_FIX_TIMEOUT_MS) {
    while (gnssSerial.available()) gps.encode(gnssSerial.read());
    bool good = gps.location.isValid() && gps.location.age() < 2000 &&
                gps.hdop.isValid() && (gps.hdop.value() / 10) <= GNSS_MAX_HDOP_X10;  // value() is HDOP*100
    if (good) {
      if (!goodSince) goodSince = millis();
      if (millis() - goodSince >= GNSS_SETTLE_MS) return true;
    } else {
      goodSince = 0;
    }
    delay(5);
  }
  return false;
}

static void gnssOff() {
  gnssSerial.end();
  digitalWrite(PIN_GNSS_PWR, LOW);
}

static void goToSleep() {
  radio.sleep();
  gnssOff();
  uint32_t interval = g_sos ? SOS_INTERVAL_S : NORMAL_INTERVAL_S;
  esp_sleep_enable_timer_wakeup((uint64_t)interval * 1000000ULL);
  if (!g_sos) {
    // let the button wake us early to enter SOS mode
    esp_sleep_enable_ext0_wakeup(PIN_SOS, 0);
  }
  esp_deep_sleep_start();
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_GNSS_PWR, OUTPUT);
  digitalWrite(PIN_GNSS_PWR, LOW);
  pinMode(PIN_SOS, INPUT_PULLUP);

  if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_EXT0) {
    g_sos = true;  // latch SOS
  }

  uint16_t batt = readBatteryMv();

  sar_packet_t pkt = {};
  pkt.beacon_id = beaconId();
  pkt.seq = ++g_seq;
  pkt.batt_mv = batt;
  if (g_sos) pkt.flags |= FLAG_SOS;
  if (batt < LOW_BATT_MV) pkt.flags |= FLAG_LOW_BATT;

  bool fixed = acquireFix();
  if (fixed) {
    pkt.flags |= FLAG_GNSS_FIX;
    pkt.lat_e7 = (int32_t)llround(gps.location.lat() * 1e7);
    pkt.lon_e7 = (int32_t)llround(gps.location.lng() * 1e7);
    pkt.hdop_x10 = (uint8_t)min<long>(255, gps.hdop.value() / 10);
    pkt.sats = (uint8_t)gps.satellites.value();
    pkt.utc_epoch = gpsEpoch();
    g_have_last = true;
    g_last_lat_e7 = pkt.lat_e7;
    g_last_lon_e7 = pkt.lon_e7;
    g_last_epoch = pkt.utc_epoch;
  } else if (g_have_last) {
    pkt.flags |= FLAG_LAST_KNOWN;
    pkt.lat_e7 = g_last_lat_e7;
    pkt.lon_e7 = g_last_lon_e7;
    pkt.utc_epoch = g_last_epoch;
    pkt.hdop_x10 = 255;
  }
  gnssOff();  // GNSS is the biggest power draw; shut it off before TX

  sar_seal(&pkt);

  int st = radio.begin(SAR_FREQ_MHZ, SAR_BW_KHZ, SAR_SF, SAR_CR, SAR_SYNC_WORD,
                       SAR_TX_POWER_DBM, SAR_PREAMBLE);
  if (st == RADIOLIB_ERR_NONE) {
    radio.setCRC(true);
    int tx = radio.transmit((uint8_t *)&pkt, SAR_PACKET_LEN);
    Serial.printf("TX seq=%u sos=%d fix=%d batt=%umV status=%d\n",
                  pkt.seq, g_sos, fixed, batt, tx);
  } else {
    Serial.printf("radio init failed: %d\n", st);
  }

  Serial.flush();
  goToSleep();
}

void loop() {}  // never reached: every wake runs setup() then sleeps
