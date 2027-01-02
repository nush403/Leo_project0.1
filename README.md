# LEO Maritime Search and Rescue

Project for Ingenium'27, Space Technology track, problem statement PS-03 (LEO satellite based maritime search and rescue).

A vessel in distress carries a small battery powered beacon. The beacon sends its GNSS position over LoRa. A ground receiver, standing in for a satellite payload, decodes the packet. Software then predicts where the vessel will drift and which SAR satellite passes can cover that search area. Because a real LEO link adds a large Doppler shift, the project also quantifies that shift and shows how the beacon can compensate for it.

**Team**

| Name | Roll no. | Department |
|---|---|---|
| Anushka Nath | 25JE0201 | Mechanical Engineering, IIT (ISM) Dhanbad |
| Subrat Panda | 24JE0177 | Electrical Engineering, IIT (ISM) Dhanbad |

## Results at a glance

| Question | Result | Where |
|---|---|---|
| How large is the search area after 48 h? | 95% radius of about 10 km. If the leeway coefficient is only known to lie between 0.01 and 0.05, a 23 km radius covers every case. | [Drift results](#1-drift-and-search-area) |
| Does one satellite swath cover it? | Yes. The largest circle is 46 km across, the narrowest swath (EOS-04) is 160 km. | [Drift results](#1-drift-and-search-area) |
| How large is the LEO Doppler at 865.5 MHz? | Up to 20 kHz, changing at up to 271 Hz/s. | [Doppler](#3-doppler-of-a-leo-pass) |
| Does the default radio setting (SF10, 125 kHz) cope? | No. Both the carrier offset and the change within a packet exceed the literature limits. | [Doppler](#3-doppler-of-a-leo-pass) |
| What fixes it? | SF9 at 250 kHz, plus optional pre-compensation of the carrier. Residual offset about 3.1 kHz against a 25 kHz limit. | [Pre-compensation](#4-doppler-pre-compensation) |
| Does the firmware build? | Yes, all beacon variants and the receiver build for the ESP32. Not yet run on hardware. | [Firmware](#5-firmware-build) |

## System overview

![System architecture](docs/architecture.png)

The system has three parts.

1. **Beacon (firmware).** An ESP32 reads a GNSS module, builds a 27 byte packet and sends it with an SX1276 LoRa radio. It sleeps between transmissions and switches to one packet per minute when the SOS button is pressed.
2. **Payload replica (firmware).** A second ESP32 with an SX1276 receives the packet, checks the CRC and prints one JSON line per packet over USB serial, together with RSSI, SNR and carrier frequency error.
3. **Ground software (Python).** The drift simulator, search area metrics and satellite pass forecast, a bridge that feeds the receiver output into them, and analysis tools for Doppler and for the sensitivity of the drift model.

The dashed boxes in the diagram (EKF tracker, dashboard, rescue alert) are planned and not implemented yet.

## Repository layout

```
.
├── env_data.py            Ocean current and wind sampling from NetCDF files
├── boat_drift_sim.py      Monte Carlo leeway drift simulator, writes CSV and map
├── sar_metrics.py         Centroid and 95% search radius from the particle CSV
├── leo_passes.py          EOS-04 and Sentinel-1A pass forecast over the search area
├── beacon_to_drift.py     Bridge: receiver JSON lines -> drift -> metrics -> passes
├── fake_beacon.py         Generates receiver style JSON without hardware
├── doppler_sim.py         Doppler shift and rate over the forecast LEO passes
├── doppler_precomp.py     Doppler pre-compensation analysis and beacon pass table
├── sweep_drift.py         Search radius and centre shift against forecast time and leeway
├── download_data.py       Downloads the ocean current and wind files
├── tests/                 Tests for the bridge and the analysis tools
├── firmware/
│   ├── common/            Packet format, CRC, radio profiles, Doppler table reader
│   ├── beacon/            Beacon firmware (PlatformIO)
│   └── receiver/          Receiver firmware (PlatformIO)
├── docs/
│   ├── architecture.png
│   ├── images/            Result figures used in this file
│   └── proposal/          Submitted proposal (PDF and LaTeX source)
├── drift_results.csv      Example output of boat_drift_sim.py
├── sar_metrics.json       Example output of sar_metrics.py
├── leo_passes.json        Example output of leo_passes.py
├── drift_map.html         Example map
├── requirements.txt
└── requirements-bridge.txt
```

## Ground software pipeline

```
ocean_currents.nc + era5_wind.nc
            |
      env_data.py              interpolated current and wind at (lat, lon, time)
            |
      boat_drift_sim.py        particles, drift = current + leeway * wind + turbulence
            |                  -> drift_results.csv, drift_map.html
      sar_metrics.py           centroid and 95% radius
            |                  -> sar_metrics.json
      leo_passes.py            passes of EOS-04 and Sentinel-1A over the centroid
                               -> leo_passes.json
```

`beacon_to_drift.py` sits in front of this chain. It reads the receiver output (or a log file), takes the latest usable position as the last known position and runs the three modules for it.

**Drift model.** Each particle moves with the surface current plus a fraction of the 10 m wind (the leeway coefficient, default 0.03), with a small random turbulent velocity. The spread of the particle positions gives the search area.

**Satellite passes.** `leo_passes.py` uses Skyfield with live CelesTrak elements, and falls back to stored elements when the download fails. It reports rise, peak and set times, maximum elevation, and whether one swath covers the 95% circle.

## Results

All results below were produced on real CMEMS currents and ERA5 wind for 10 to 15 December 2026, with a last known position of 13.011 N, 83.028 E (from the simulated beacon log). The commands that produced them are in [How to reproduce](#how-to-reproduce).

### 1. Drift and search area

![Search area around the predicted position](docs/images/drift_map_search_area.png)

The map shows the last known position (green ship), the path of the mean particle position, the predicted centre after 48 h (red marker), the individual particles (orange dots) and the 95% search circle (red). The predicted centre is 13.057 N, 83.011 E. The 95% radius is 7.2 km, an area of 162 km². Eleven satellite passes were listed in the 48 h window and every one of them covers the circle.

![Drift map at regional scale](docs/images/drift_map_overview.png)

At regional scale the whole search area is a small spot in the Bay of Bengal, far from the coast.

### 2. Sensitivity to the leeway coefficient

The leeway coefficient says how strongly the wind pushes the vessel, and it is not known for a real boat. `sweep_drift.py` repeats the forecast for leeway values from 0 to 0.05 (200 particles, 3 random seeds) and reports both the spread of the particles and the movement of their centre.

![Leeway sweep](docs/images/sweep_plot.png)

Left: the 95% radius grows roughly linearly with time and is almost independent of the leeway value. Middle: the centre of the particle cloud, measured against the default leeway of 0.03. Right: the situation after 48 h.

| Leeway | 95% radius after 24 h | Centre shift after 24 h | 95% radius after 48 h | Centre shift after 48 h |
|---|---|---|---|---|
| 0.00 | 4.1 km | 11.2 km | 7.1 km | 19.1 km |
| 0.01 | 5.4 km | 8.2 km | 9.1 km | 13.7 km |
| 0.02 | 6.1 km | 4.2 km | 10.1 km | 6.9 km |
| 0.03 | 6.1 km | 0 | 9.8 km | 0 |
| 0.04 | 6.0 km | 4.2 km | 9.6 km | 6.7 km |
| 0.05 | 6.0 km | 8.3 km | 9.5 km | 13.4 km |

What this means: a wrong leeway value does not widen the cloud, it moves it. Each 0.01 of error shifts the centre by about 4 km after 24 h and 7 km after 48 h. If the coefficient is only known to lie between 0.01 and 0.05, a circle of about 14 km radius covers every case after 24 h and about 23 km after 48 h. That is less than a third of the 160 km EOS-04 swath, so a single pass covers the search area with a large margin. A leeway of 0 is included for completeness only, because a floating vessel always feels some wind.

### 3. Doppler of a LEO pass

`doppler_sim.py` computes the Doppler shift that a LEO satellite would see from a beacon at 865.5 MHz, for every pass in the next 24 hours (live orbital elements, 10 degree elevation mask).

![Doppler curves](docs/images/doppler_curves.png)

Top: Doppler shift during each pass, with the offset tolerance of the default radio setting dotted. Bottom: rate of change of the shift. The shift reaches +20 kHz at rise, crosses zero at closest approach and reaches about -20 kHz at set. The rate peaks at closest approach, up to 271 Hz/s for a high pass.

| Pass | Max elevation | Peak Doppler | Peak rate | Change in one packet (SF10, 125 kHz) |
|---|---|---|---|---|
| EOS-04, 11:17 UTC | 11 deg | 4.2 kHz | 89 Hz/s | 37 Hz |
| Sentinel-1A, 12:20 UTC | 79 deg | 19.5 kHz | 215 Hz/s | 89 Hz |
| EOS-04, 12:49 UTC | 24 deg | 16.4 kHz | 140 Hz/s | 58 Hz |
| Sentinel-1A, 00:32 UTC next day | 87 deg | 19.5 kHz | 219 Hz/s | 90 Hz |
| EOS-04, 00:36 UTC next day | 65 deg | 20.0 kHz | 271 Hz/s | 112 Hz |

The limits come from published work on LoRa direct to satellite links: a carrier offset up to about 10% of the bandwidth, and a frequency change during one packet of at most BW / 2^(SF+1). For SF10 at 125 kHz that is 12.5 kHz and 61 Hz. Four of the five passes exceed the offset limit and three exceed the packet limit, so the terrestrial radio setting cannot be used for a real LEO link.

These are literature values, not guarantees from the SX1276 datasheet. They need to be confirmed on the bench with the real modules.

### 4. Doppler pre-compensation

The beacon knows the time (from GNSS) and can be given a table of pass predictions made on the ground. It then shifts its transmit frequency by the expected Doppler, so the satellite sees the nominal frequency. `doppler_precomp.py` estimates how well this works, including the errors that remain: a 2 s timing error of the forecast, a beacon 20 km away from the forecast point, and a crystal error of 2 ppm.

| Radio profile | Offset without correction | Offset after correction | Offset limit | Change in one packet | Packet limit | Result |
|---|---|---|---|---|---|---|
| SF10, 125 kHz | 21.7 kHz | 3.1 kHz | 12.5 kHz | 111.5 Hz | 61 Hz | Fails the packet limit |
| SF9, 250 kHz | 21.7 kHz | 3.1 kHz | 25 kHz | 30.7 Hz | 244 Hz | Passes both limits |

Pre-compensation removes the carrier offset but not the change during a packet, because the shift is fixed for the whole packet. The shorter packet of the SF9 profile (0.11 s against 0.41 s) is what keeps that change inside the limit. The firmware therefore has two radio profiles and an optional pre-compensation build, see [firmware/README.md](firmware/README.md). A plain crystal (10 ppm) would add about 8.7 kHz of offset, so a TCXO is recommended for the satellite case.

### 5. Firmware build

All three beacon environments (`beacon`, `beacon_sat`, `beacon_sat_precomp`) build. The pre-compensation variant uses 26.1% of flash and 7.7% of RAM. The receiver builds as well (24.2% flash, 7.4% RAM). The firmware has not been run on hardware yet.

## Setup

Requirements: Python 3.10 or newer. For the firmware also PlatformIO (`pip install platformio`).

**Windows (cmd or PowerShell)**

```
git clone <repository url>
cd <repository folder>
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-bridge.txt
```

**Linux or macOS (bash)**

```
git clone <repository url>
cd <repository folder>
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-bridge.txt
```

Check the installation:

```
python -m pytest tests -q
```

This should report 12 passed. The tests create small synthetic forcing files, so they need no download.

## How to reproduce

The commands are the same on Windows and Linux unless marked. Run them from the repository folder with the virtual environment active.

### Step 1: get the forcing data

The two NetCDF files are not stored in the repository. They need free accounts at Copernicus Marine (currents) and the Copernicus Climate Data Store (wind).

```
pip install copernicusmarine cdsapi
copernicusmarine login
```

For the wind, create the file `.cdsapirc` in your home folder with your CDS API key (Windows: `C:\Users\<name>\.cdsapirc`), and accept the licence once on the dataset page "ERA5 hourly data on single levels from 1940 to present" (tab Download). Then:

```
python download_data.py --start 2026-12-10 --end 2026-12-15
```

This writes `ocean_currents.nc` (variables `uo`, `vo`, CMEMS dataset `cmems_mod_glo_phy_anfc_0.083deg_PT1H-m`) and `era5_wind.nc` (variables `u10`, `v10`) to the repository folder. The default box is 10 to 16 N and 80 to 86 E. Use `--south --north --west --east` for another area, and `--only currents` or `--only wind` to fetch one file.

### Step 2: simulate beacon packets and run the pipeline

```
python fake_beacon.py --packets 20 --start 2026-12-11T06:00:00 --sos-after 5 > beacon_log.jsonl
python beacon_to_drift.py --log beacon_log.jsonl
```

On Windows PowerShell 5 the `>` redirect writes UTF-16. Use this form there instead:

```
cmd /c "python fake_beacon.py --packets 20 --start 2026-12-11T06:00:00 --sos-after 5 > beacon_log.jsonl"
```

The bridge prints the last known position, the predicted centre, the 95% radius and the satellite passes, and writes everything to `output/`: `drift_results.csv`, `drift_map.html`, `sar_metrics.json`, `leo_passes.json`.

### Step 3: view the map

Open the map through a local web server, because OpenStreetMap blocks tile requests from `file://` pages:

```
cd output
python -m http.server 8000
```

Then open `http://localhost:8000/drift_map.html` in a browser. Stop the server with Ctrl+C.

If you see "Access blocked" tiles instead of a map, the page was opened from disk, not through the server.

### Step 4: leeway sweep

```
python sweep_drift.py --log beacon_log.jsonl
```

Defaults: leeway 0 to 0.05, 200 particles, 3 seeds, 48 h. It writes `output/sweep/sweep_results.csv` and `output/sweep/sweep_plot.png`. Use `--lat --lon --start` instead of `--log` to start from a chosen position.

### Step 5: Doppler and pre-compensation

```
python doppler_sim.py --lat 13.057 --lon 83.011 --hours 24
python doppler_precomp.py --lat 13.057 --lon 83.011 --emit-table firmware/beacon/include/doppler_table.inc
```

Results go to `output/doppler/` (`doppler_summary.json`, `doppler_samples.csv`, `doppler_curves.png`, `precomp_summary.json`). Both scripts download current orbital elements from CelesTrak. Add `--offline` to use the stored elements instead. The second command also regenerates the pass table that the pre-compensation firmware uses. Regenerate it before each test, because orbital elements age.

### Step 6: build the firmware

```
cd firmware/beacon
pio run
cd ../receiver
pio run
```

`pio run` builds every environment in the project. To build one, for example the satellite profile with pre-compensation: `pio run -e beacon_sat_precomp`. Upload with `pio run -e beacon -t upload`. If `pio` is not found, use `python -m platformio run`. Wiring and behaviour are described in [firmware/README.md](firmware/README.md).

### Using the real receiver

With the receiver ESP32 connected over USB:

```
python beacon_to_drift.py --port COM3 --seconds 120          # Windows
python beacon_to_drift.py --port /dev/ttyUSB0 --seconds 120  # Linux
```

### Options of the bridge

| Option | Meaning |
|---|---|
| `--log` or `--port` | Read packets from a log file or from the serial port |
| `--start` | Override the drift start time (ISO, UTC). Use it when the forcing files cover other dates than the packet time. |
| `--hours` | Forecast length, default 48 |
| `--particles` | Ensemble size, default 50 |
| `--leeway` | Leeway coefficient, default 0.03 |
| `--ocean`, `--wind` | Paths to the forcing files |
| `--no-passes` | Skip the satellite pass forecast |

The example outputs in the repository root come from the original scripts run on their own. The bridge writes to `output/` so they are not overwritten.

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

See [firmware/README.md](firmware/README.md) for wiring, radio profiles, the pre-compensation build and behaviour.

## Status

| Part | State |
|---|---|
| Drift simulator, metrics, pass forecast | Working on real CMEMS and ERA5 data |
| Bridge (`beacon_to_drift.py`) and fake beacon | Working, tested on synthetic and real forcing data |
| Leeway sweep, Doppler analysis, pre-compensation analysis | Working, results above |
| Packet format and CRC | Tested on a PC |
| Beacon and receiver firmware | Builds for the ESP32 (PlatformIO), **not yet run on hardware** |

Known limitations:

* The pass forecast in `leo_passes.py` always starts at the current time, not at the beacon time. For a past scenario the listed passes are for today.
* Both satellites in `leo_passes.py` are SAR imaging satellites and are used as examples of LEO coverage. The beacon uplink itself is a terrestrial LoRa link standing in for a satellite receiver.
* The Doppler limits are literature values and have not been measured on the SX1276 modules.
* The 250 kHz satellite profile needs a check against the current rules for the 865 to 867 MHz band in India (power, duty cycle, channel width) before outdoor tests.
* The search area comes from the particle ensemble. An Extended Kalman Filter tracker that updates it with every new packet is planned as an extension (see `docs/proposal`).

## Next steps

1. Flash both firmware projects and confirm that a decoded packet appears as JSON on the serial port.
2. Run `beacon_to_drift.py` on live packets from the receiver.
3. Measure GNSS accuracy (CEP50 and CEP95) with static logs, and the beacon current draw for the power estimate.
4. Replay the simulated Doppler profile on the bench and compare it with the logged carrier frequency error.
5. Build the EKF tracker and a dashboard that shows the live position, track and search area.
