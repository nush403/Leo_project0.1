// SAR payload-replica receiver firmware (ESP32 + SX1276).
// Receives distress packets, verifies CRC, and prints one JSON line per packet on USB serial.
// The Python ground segment (estimator, drift model, dashboard) reads these lines.
// Radio link metrics (RSSI, SNR, frequency error) are included: frequency error is the
// Doppler-like observable you can feed into the localisation experiments.
//
// Pin map matches the beacon: NSS=5 DIO0=26 RST=14 DIO1=33 (SPI default VSPI pins).

#include <Arduino.h>
#include <RadioLib.h>
#include "packet.h"

#define PIN_LORA_NSS  5
#define PIN_LORA_DIO0 26
#define PIN_LORA_RST  14
#define PIN_LORA_DIO1 33

SX1276 radio = new Module(PIN_LORA_NSS, PIN_LORA_DIO0, PIN_LORA_RST, PIN_LORA_DIO1);

volatile bool g_rxFlag = false;
void IRAM_ATTR onRx() { g_rxFlag = true; }

static uint32_t g_rxCount = 0, g_badCount = 0;

void setup() {
  Serial.begin(115200);
  int st = radio.begin(SAR_FREQ_MHZ, SAR_BW_KHZ, SAR_SF, SAR_CR, SAR_SYNC_WORD,
                       SAR_TX_POWER_DBM, SAR_PREAMBLE);
  if (st != RADIOLIB_ERR_NONE) {
    Serial.printf("{\"event\":\"radio_init_failed\",\"code\":%d}\n", st);
    while (true) delay(1000);
  }
  radio.setCRC(true);
  radio.setPacketReceivedAction(onRx);
  radio.startReceive();
  Serial.println("{\"event\":\"receiver_ready\"}");
}

void loop() {
  if (!g_rxFlag) return;
  g_rxFlag = false;

  uint8_t buf[64];
  size_t len = radio.getPacketLength();
  if (len > sizeof(buf)) len = sizeof(buf);
  int st = radio.readData(buf, len);

  if (st == RADIOLIB_ERR_NONE && sar_verify(buf, len)) {
    sar_packet_t p;
    memcpy(&p, buf, sizeof(p));
    g_rxCount++;
    Serial.printf(
      "{\"event\":\"rx\",\"t_ms\":%lu,\"id\":\"%08lX\",\"seq\":%u,\"sos\":%d,\"fix\":%d,"
      "\"last_known\":%d,\"low_batt\":%d,\"utc\":%lu,\"lat\":%.7f,\"lon\":%.7f,"
      "\"hdop\":%.1f,\"sats\":%u,\"batt_mv\":%u,\"rssi\":%.1f,\"snr\":%.1f,\"ferr_hz\":%.0f}\n",
      (unsigned long)millis(), (unsigned long)p.beacon_id, p.seq,
      !!(p.flags & FLAG_SOS), !!(p.flags & FLAG_GNSS_FIX),
      !!(p.flags & FLAG_LAST_KNOWN), !!(p.flags & FLAG_LOW_BATT),
      (unsigned long)p.utc_epoch, p.lat_e7 / 1e7, p.lon_e7 / 1e7,
      p.hdop_x10 / 10.0, p.sats, p.batt_mv,
      radio.getRSSI(), radio.getSNR(), radio.getFrequencyError());
  } else {
    g_badCount++;
    Serial.printf("{\"event\":\"bad_packet\",\"status\":%d,\"len\":%u,\"bad_total\":%lu}\n",
                  st, (unsigned)len, (unsigned long)g_badCount);
  }
  radio.startReceive();
}
