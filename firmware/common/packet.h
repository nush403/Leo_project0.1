// Shared distress packet definition. Used by beacon and receiver firmware.
// Little-endian, packed. 27 bytes total, so LoRa airtime stays short (power!).
#pragma once
#include <stdint.h>
#include <stddef.h>

#define SAR_MAGIC   0xA5
#define SAR_VERSION 1

// flags bitfield
#define FLAG_SOS        (1u << 0)  // user pressed SOS (latched until reset/power cycle)
#define FLAG_GNSS_FIX   (1u << 1)  // lat/lon are a valid fresh fix
#define FLAG_LOW_BATT   (1u << 2)  // battery below warning threshold
#define FLAG_LAST_KNOWN (1u << 3)  // lat/lon are the last known fix, not a fresh one

#pragma pack(push, 1)
typedef struct {
  uint8_t  magic;        // SAR_MAGIC
  uint8_t  version;      // SAR_VERSION
  uint32_t beacon_id;    // unique per beacon (derived from chip MAC)
  uint16_t seq;          // increments every transmission (survives deep sleep)
  uint8_t  flags;        // FLAG_*
  uint32_t utc_epoch;    // GNSS UTC time, unix seconds (0 if unknown)
  int32_t  lat_e7;       // latitude  in degrees * 1e7
  int32_t  lon_e7;       // longitude in degrees * 1e7
  uint8_t  hdop_x10;     // HDOP * 10, saturated at 255 (feeds the uncertainty estimate)
  uint8_t  sats;         // satellites used in fix
  uint16_t batt_mv;      // battery millivolts
  uint16_t crc16;        // CRC-16/CCITT-FALSE over all previous bytes
} sar_packet_t;
#pragma pack(pop)

#define SAR_PACKET_LEN ((size_t)sizeof(sar_packet_t))

// CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, no xorout.
// Check value for ASCII "123456789" is 0x29B1.
static inline uint16_t sar_crc16(const uint8_t *data, size_t len) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < len; i++) {
    crc ^= (uint16_t)data[i] << 8;
    for (uint8_t b = 0; b < 8; b++) {
      crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
    }
  }
  return crc;
}

static inline void sar_seal(sar_packet_t *p) {
  p->magic = SAR_MAGIC;
  p->version = SAR_VERSION;
  p->crc16 = sar_crc16((const uint8_t *)p, SAR_PACKET_LEN - sizeof(uint16_t));
}

// Returns 1 if the buffer holds a valid packet.
static inline int sar_verify(const uint8_t *buf, size_t len) {
  if (len != SAR_PACKET_LEN) return 0;
  const sar_packet_t *p = (const sar_packet_t *)buf;
  if (p->magic != SAR_MAGIC || p->version != SAR_VERSION) return 0;
  return sar_crc16(buf, SAR_PACKET_LEN - sizeof(uint16_t)) == p->crc16;
}

// ---- LoRa radio settings shared by both ends ----
// India licence-free band is 865-867 MHz.
#define SAR_FREQ_MHZ     865.5f
#ifdef SAR_PROFILE_SAT
// Satellite emulation profile: wider bandwidth and lower SF keep a LEO Doppler shift
// (up to about 20 kHz, 270 Hz/s) inside the LoRa tolerance. Airtime about 0.11 s.
#define SAR_BW_KHZ       250.0f
#define SAR_SF           9
#else
// Terrestrial profile (default): best range and sensitivity, but SF10 at 125 kHz does
// not tolerate LEO Doppler. Airtime about 0.41 s.
#define SAR_BW_KHZ       125.0f
#define SAR_SF           10        // higher SF = more range/sensitivity, longer airtime
#endif
#define SAR_CR           5         // coding rate 4/5
#define SAR_SYNC_WORD    0x12      // private LoRa network (0x34 is the public LoRaWAN word)
#define SAR_PREAMBLE     8
#define SAR_TX_POWER_DBM 14        // keep within the licence-free limit

// Approximate time on air of one packet, used for Doppler pre-compensation timing.
#ifdef SAR_PROFILE_SAT
#define SAR_AIRTIME_S 0.113f
#else
#define SAR_AIRTIME_S 0.412f
#endif
