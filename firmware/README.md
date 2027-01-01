# Firmware

Two PlatformIO projects that share `common/packet.h`.

```
firmware/
├── common/packet.h        27 byte packet, CRC-16, radio settings
├── common/test_packet.c   Host test for the packet code
├── beacon/                ESP32 + SX1276 + GNSS
└── receiver/              ESP32 + SX1276, prints JSON over USB
```

## Build and flash

```
cd beacon   && pio run -t upload && pio device monitor
cd receiver && pio run -t upload && pio device monitor
```

Host test of the packet code:

```
cd common && gcc -Wall -I. test_packet.c -o /tmp/test_packet && /tmp/test_packet
```

**Status:** the packet code is tested on a PC. The ESP32 code has not been compiled on hardware yet, so small fixes to pins or library calls are likely on the first build.

## Wiring

Both boards use the default SPI pins for the SX1276.

| Signal | ESP32 pin |
|---|---|
| LoRa NSS, SCK, MISO, MOSI | 5, 18, 19, 23 |
| LoRa DIO0, DIO1, RST | 26, 33, 14 |
| GNSS RX (from GNSS TX), TX | 16, 17 |
| GNSS power switch | 25 |
| SOS button to GND | 4 |
| Battery divider (100k/100k) | 34 |

Fit the antenna before powering the radio. Use 3.3 V for the radio and the GNSS module.

## Beacon behaviour

1. Wake from deep sleep (timer, or SOS button).
2. Power the GNSS module and wait up to 60 s for a fix with HDOP of 5 or better.
3. Switch GNSS off, then transmit one packet.
4. Sleep for 10 min, or 60 s once SOS is set. SOS stays set until power is cycled.
5. If there is no fix, send the last stored position with the `last_known` flag.

## Packet

| Field | Bytes |
|---|---|
| magic, version | 2 |
| beacon id | 4 |
| sequence | 2 |
| flags (SOS, fix, low battery, last known) | 1 |
| UTC time | 4 |
| latitude, longitude (degrees x 10^7) | 4 + 4 |
| HDOP x10, satellites | 1 + 1 |
| battery mV | 2 |
| CRC-16/CCITT-FALSE | 2 |

## Radio settings

865.5 MHz, 125 kHz bandwidth, SF10, coding rate 4/5, 14 dBm, sync word 0x12. The 865 to 867 MHz band is licence free in India. Check the current rules for power and duty cycle before outdoor tests.

## Receiver output

One line per packet on USB serial at 115200 baud. The format is described in the main README and is read by `beacon_to_drift.py`.
