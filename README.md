# LEO Maritime Search and Rescue

Project for Ingenium'27, Space Technology track, problem statement PS-03 (LEO satellite based maritime search and rescue).

A vessel in distress carries a small battery powered beacon. The beacon sends its GNSS position over LoRa. A ground receiver, standing in for a satellite payload, decodes the packet. Software then predicts where the vessel will drift and which SAR satellite passes can cover that search area.

**Team**

| Name | Roll no. | Department |
|---|---|---|
| Anushka Nath | 25JE0201 | Mechanical Engineering, IIT (ISM) Dhanbad |
| Subrat Panda | 24JE0177 | Electrical Engineering, IIT (ISM) Dhanbad |

## System overview

![System architecture](docs/architecture.png)

The system has three parts.

1. **Beacon (firmware).** An ESP32 reads a GNSS module, builds a 27 byte packet and sends it with an SX1276 LoRa radio. It sleeps between transmissions and switches to one packet per minute when the SOS button is pressed.
2. **Payload replica (firmware).** A second ESP32 with an SX1276 receives the packet, checks the CRC and prints one JSON line per packet over USB serial, together with RSSI, SNR and carrier frequency error.
3. **Ground software (Python).** The drift simulator, search area metrics and satellite pass forecast, plus a bridge that feeds the receiver output into them.

## Repository layout

```
.
├── env_data.py            Ocean current and wind sampling from NetCDF files
├── boat_drift_sim.py      Monte Carlo leeway drift simulator, writes CSV and map
├── sar_metrics.py         Centroid and 95% search radius from the particle CSV
├── leo_passes.py          EOS-04 and Sentinel-1A pass forecast over the search area
├── beacon_to_drift.py     Bridge: receiver JSON lines -> drift -> metrics -> passes
├── fake_beacon.py         Generates receiver style JSON without hardware
├── tests/                 Tests for the bridge (synthetic forcing data)
├── firmware/
│   ├── common/            Packet format, CRC, radio settings (shared)
│   ├── beacon/            Beacon firmware (PlatformIO)
│   └── receiver/          Receiver firmware (PlatformIO)
├── docs/
│   ├── architecture.png
│   └── proposal/          Submitted proposal (PDF and LaTeX source)
├── drift_results.csv      Example output of boat_drift_sim.py
├── sar_metrics.json       Example output of sar_metrics.py
├── leo_passes.json        Example output of leo_passes.py
├── drift_map.html         Example map
└── requirements.txt
```

The ground software is a chain of four modules, each reading the output of the previous one. `beacon_to_drift.py` connects the beacon receiver to that chain, and `fake_beacon.py` lets the chain be tested without hardware.

## Ground software pipeline

```
ocean_currents.nc + era5_wind.nc
            |
      env_data.py              interpolated current and wind at (lat, lon, time)
            |
      boat_drift_sim.py        50 particles, drift = current + leeway * wind + turbulence
            |                  -> drift_results.csv, drift_map.html
      sar_metrics.py           centroid and 95% radius
            |                  -> sar_metrics.json
      leo_passes.py            passes of EOS-04 and Sentinel-1A over the centroid
                               -> leo_passes.json
```

**Drift model.** Each particle moves with the surface current plus a fraction of the 10 m wind (the leeway coefficient, default 0.03), with a small random turbulent velocity. The spread of the final particle positions gives the search area.

**Satellite passes.** `leo_passes.py` uses Skyfield with live CelesTrak elements, and falls back to stored elements when the download fails. It reports rise, peak and set times, maximum elevation, and whether one swath covers the 95% circle.

## Setup

```
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-bridge.txt
```

The forcing files are not stored in the repository (`*.nc` is ignored). Place these in the project root:

* `ocean_currents.nc`: CMEMS surface currents, variables `uo` and `vo`
* `era5_wind.nc`: ERA5 10 m wind, variables `u10` and `v10`

They must cover the drift period. The simulator returns no data for positions outside the grid or over land.

## Running it

**Each stage on its own**

```
python boat_drift_sim.py      # writes drift_results.csv and drift_map.html
python sar_metrics.py         # writes sar_metrics.json
python leo_passes.py          # writes leo_passes.json
```

**From beacon data (no hardware needed)**

```
python fake_beacon.py --packets 20 --start 2026-12-11T06:00:00 --sos-after 5 > beacon_log.jsonl
python beacon_to_drift.py --log beacon_log.jsonl
```

**From the real receiver**

```
python beacon_to_drift.py --port /dev/ttyUSB0 --seconds 120      # COM3 on Windows
```

`beacon_to_drift.py` takes the latest usable position as the last known position, runs the three modules, and writes everything to `output/`, so the example results in the project root are kept as a reference. Useful options:

| Option | Meaning |
|---|---|
| `--start` | Override the drift start time (ISO, UTC). Use it when the forcing files cover other dates than the packet time. |
| `--hours` | Forecast length, default 48 |
| `--particles` | Ensemble size, default 50 |
| `--leeway` | Leeway coefficient, default 0.03 |
| `--ocean`, `--wind` | Paths to the forcing files |
| `--no-passes` | Skip the satellite pass forecast |

**Tests**

```
python -m pytest tests -q
```

The tests generate small synthetic forcing files, so they run without any download.

## Message format

One JSON line per decoded packet, as printed by the receiver:

```json
{"event":"rx","id":"1A2B3C4D","seq":12,"sos":1,"fix":1,"last_known":0,"low_batt":0,
 "utc":1796970000,"lat":13.0827000,"lon":80.2707000,"hdop":1.2,"sats":9,
 "batt_mv":3987,"rssi":-97.0,"snr":6.5,"ferr_hz":-420}
```

| Field | Meaning |
|---|---|
| `seq` | Counter, increases with every transmission |
| `sos` | SOS button pressed (stays set until the beacon is restarted) |
| `fix` | Fresh GNSS fix. If 0 and `last_known` is 1, the position is the last stored fix |
| `utc` | GNSS time, Unix seconds (0 if unknown) |
| `hdop`, `sats` | Fix quality |
| `rssi`, `snr`, `ferr_hz` | Radio link measurements at the receiver |

## Firmware

See [firmware/README.md](firmware/README.md) for wiring, build steps and behaviour.

## Status

| Part | State |
|---|---|
| Drift simulator, metrics, pass forecast | Working, example outputs included |
| Bridge (`beacon_to_drift.py`) and fake beacon | Working, tested on synthetic forcing data |
| Packet format and CRC | Tested on a PC |
| Beacon and receiver firmware | Written, **not yet compiled or run on hardware** |

Known limitations:

* The pass forecast in `leo_passes.py` always starts at the current time, not at the beacon time. For a past scenario the listed passes are for today.
* Both satellites in `leo_passes.py` are SAR imaging satellites and are used as examples of LEO coverage. The beacon uplink itself is a terrestrial LoRa link standing in for a satellite receiver.
* The search area currently comes from the particle ensemble. An Extended Kalman Filter tracker that updates it with every new packet is planned as an extension (see `docs/proposal`).

## Next steps

1. Compile and flash both firmware projects, and confirm a decoded packet appears as JSON on the serial port.
2. Run `beacon_to_drift.py` on live packets from the receiver.
3. Measure GNSS accuracy (CEP50 and CEP95) with static logs, and beacon current draw for the power estimate.
4. Show the live position, track and search area on a dashboard.
5. Optional: Doppler experiment using the carrier frequency error and `leo_passes.py` geometry, and an EKF tracker to update the search area with every new packet.
