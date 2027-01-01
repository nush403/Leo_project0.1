// Host-side check of packet.h:  gcc -Wall -I. test_packet.c -o /tmp/test_packet && /tmp/test_packet
#include <stdio.h>
#include <string.h>
#include "packet.h"

int main(void) {
  int fail = 0;

  if (SAR_PACKET_LEN != 27) { printf("FAIL size=%zu (expected 27)\n", SAR_PACKET_LEN); fail = 1; }

  uint16_t c = sar_crc16((const uint8_t *)"123456789", 9);
  if (c != 0x29B1) { printf("FAIL crc check value 0x%04X (expected 0x29B1)\n", c); fail = 1; }

  sar_packet_t p; memset(&p, 0, sizeof p);
  p.beacon_id = 0xDEADBEEF; p.seq = 7; p.flags = FLAG_SOS | FLAG_GNSS_FIX;
  p.lat_e7 = 130827000; p.lon_e7 = 802707000; p.hdop_x10 = 12; p.sats = 9; p.batt_mv = 3987;
  sar_seal(&p);
  if (!sar_verify((uint8_t *)&p, sizeof p)) { printf("FAIL good packet rejected\n"); fail = 1; }

  uint8_t bad[sizeof p]; memcpy(bad, &p, sizeof p); bad[10] ^= 0x01;
  if (sar_verify(bad, sizeof bad)) { printf("FAIL corrupted packet accepted\n"); fail = 1; }
  if (sar_verify((uint8_t *)&p, sizeof p - 1)) { printf("FAIL short packet accepted\n"); fail = 1; }

  printf(fail ? "TESTS FAILED\n" : "all packet tests passed (len=%zu)\n", SAR_PACKET_LEN);
  return fail;
}
