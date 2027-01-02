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

**Status:** the packet code is tested on a PC, and both projects build for the ESP32 with PlatformIO. They have not been run on hardware yet, so pin assignments and radio settings still need to be confirmed on the bench.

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

Two profiles are defined in `common/packet.h`. Both ends must use the same one.

| Profile | PlatformIO environments | Bandwidth | SF | Airtime (27 B) | Use |
|---|---|---|---|---|---|
| Terrestrial (default) | `beacon`, `receiver` | 125 kHz | 10 | 0.41 s | Range tests on the ground |
| Satellite emulation | `beacon_sat`, `receiver_sat` | 250 kHz | 9 | 0.11 s | LEO Doppler emulation |
| Satellite with pre-compensation | `beacon_sat_precomp` | 250 kHz | 9 | 0.11 s | Carrier shifted from a pass table |

Common to both: 865.5 MHz, coding rate 4/5, 14 dBm, sync word 0x12. The 865 to 867 MHz band is licence free in India. Check the current rules for power, duty cycle and channel bandwidth before outdoor tests, in particular for the 250 kHz profile.

The terrestrial profile does not tolerate the Doppler of a LEO pass (up to about 20 kHz and 270 Hz/s, see `doppler_sim.py`). The satellite profile does, according to the literature limits.

**Doppler pre-compensation.** `beacon_sat_precomp` includes `include/doppler_table.inc`, a table of forecast passes. Regenerate it before each deployment, because orbital elements age:

```
python doppler_precomp.py --emit-table firmware/beacon/include/doppler_table.inc
```

With a fresh GNSS fix the beacon looks up the shift for the current time and transmits at nominal minus shift. Outside a pass it transmits at the nominal frequency. The table shipped in the repository is only an example. Not tested on hardware.

## Receiver output

One line per packet on USB serial at 115200 baud. The format is described in the main README and is read by `beacon_to_drift.py`.
