"""Connect the beacon receiver to the drift and satellite-pass pipeline.

The receiver firmware prints one JSON line per decoded packet. This script
reads those lines (from a log file or the USB serial port), takes the latest
usable position as the last known position (LKP), and then runs the existing
modules unchanged:

    boat_drift_sim.simulate_drift  ->  sar_metrics  ->  leo_passes

Results go to an output folder, so the committed example files in the
project root are not overwritten.

Examples
--------
    python fake_beacon.py --packets 20 --start 2026-12-11T06:00:00 > beacon_log.jsonl
    python beacon_to_drift.py --log beacon_log.jsonl --ocean ocean_currents.nc --wind era5_wind.nc

    python beacon_to_drift.py --port /dev/ttyUSB0 --seconds 120 --ocean ocean_currents.nc --wind era5_wind.nc
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

ROOT = Path(__file__).resolve().parent


# --------------------------------------------------------------------------
# Reading beacon messages
# --------------------------------------------------------------------------
def parse_events(lines: Iterable[str]) -> list[dict]:
    """Keep only well-formed ``rx`` events. Boot messages and noise are skipped."""
    events = []
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") != "rx":
            continue
        if not all(key in event for key in ("lat", "lon", "seq", "id")):
            continue
        events.append(event)
    return events


def read_serial(port: str, baud: int, seconds: float) -> list[str]:
    """Collect raw lines from the receiver for a fixed time."""
    import serial  # imported here so file mode works without pyserial

    lines = []
    deadline = time.monotonic() + seconds
    with serial.Serial(port, baud, timeout=1) as ser:
        while time.monotonic() < deadline:
            raw = ser.readline()
            if raw:
                lines.append(raw.decode("utf-8", errors="replace"))
    return lines


def pick_lkp(events: list[dict]) -> Optional[dict]:
    """Choose the last known position.

    Latest packet with a usable position wins (fresh fix or last-known fix).
    Packets with no position (lat and lon both zero) are ignored.
    """
    usable = [
        e
        for e in events
        if (e.get("fix") or e.get("last_known")) and not (e["lat"] == 0 and e["lon"] == 0)
    ]
    if not usable:
        return None
    return max(usable, key=lambda e: (e.get("utc", 0), e["seq"]))


def lkp_start_time(lkp: dict, override: Optional[str]) -> str:
    """Start time for the drift run, as an ISO string in UTC (no offset)."""
    if override:
        return datetime.fromisoformat(override).replace(tzinfo=None).isoformat()
    utc = int(lkp.get("utc", 0))
    if utc > 0:
        return datetime.fromtimestamp(utc, tz=timezone.utc).replace(tzinfo=None).isoformat()
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat()


# --------------------------------------------------------------------------
# Running the existing pipeline
# --------------------------------------------------------------------------
def run_pipeline(
    lkp: dict,
    start: str,
    ocean: str,
    wind: str,
    out_dir: Path,
    hours: int,
    particles: int,
    leeway: float,
    passes: bool = True,
) -> dict:
    # Imported here so parsing helpers can be used without the heavy dependencies.
    import boat_drift_sim
    import leo_passes
    import sar_metrics
    from env_data import EnvironmentData

    out_dir.mkdir(parents=True, exist_ok=True)
    env = EnvironmentData(ocean_path=ocean, wind_path=wind)
    result = boat_drift_sim.simulate_drift(
        env,
        lat=float(lkp["lat"]),
        lon=float(lkp["lon"]),
        start=start,
        hours=hours,
        n_particles=particles,
        leeway_factor=leeway,
    )
    csv_path = boat_drift_sim.save_results_csv(result, out_dir / "drift_results.csv")
    map_path = boat_drift_sim.save_drift_map(result, out_dir / "drift_map.html")

    metrics = sar_metrics.build_report(csv_path)
    sar_metrics.save_report(metrics, out_dir / "sar_metrics.json")

    report = None
    if passes:
        report = leo_passes.build_report(metrics)
        leo_passes.save_report(report, out_dir / "leo_passes.json")

    return {
        "result": result,
        "metrics": metrics,
        "passes": report,
        "files": [csv_path, map_path, out_dir / "sar_metrics.json"]
        + ([out_dir / "leo_passes.json"] if passes else []),
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--log", help="JSON lines file from the receiver or fake_beacon.py")
    src.add_argument("--port", help="serial port of the receiver, e.g. /dev/ttyUSB0 or COM3")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--seconds", type=float, default=60, help="how long to listen on the serial port")
    p.add_argument("--ocean", default="ocean_currents.nc", help="CMEMS current file")
    p.add_argument("--wind", default="era5_wind.nc", help="ERA5 wind file")
    p.add_argument("--start", help="override drift start time, ISO UTC (use when forcing files cover other dates)")
    p.add_argument("--hours", type=int, default=48)
    p.add_argument("--particles", type=int, default=50)
    p.add_argument("--leeway", type=float, default=0.03)
    p.add_argument("--out", default=str(ROOT / "output"), help="output folder")
    p.add_argument("--no-passes", action="store_true", help="skip the satellite pass forecast")
    args = p.parse_args()

    if args.log:
        lines = Path(args.log).read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        lines = read_serial(args.port, args.baud, args.seconds)

    events = parse_events(lines)
    lkp = pick_lkp(events)
    print(f"Packets decoded: {len(events)}")
    if lkp is None:
        raise SystemExit("No packet with a usable position. Nothing to simulate.")

    start = lkp_start_time(lkp, args.start)
    print(
        f"LKP: {lkp['lat']:.5f} N, {lkp['lon']:.5f} E  "
        f"(beacon {lkp['id']}, seq {lkp['seq']}, sos={lkp.get('sos', 0)})  start {start} UTC"
    )

    out = run_pipeline(
        lkp,
        start,
        args.ocean,
        args.wind,
        Path(args.out),
        args.hours,
        args.particles,
        args.leeway,
        passes=not args.no_passes,
    )
    m = out["metrics"]
    print(f"Mean predicted position: {m['mean_lat']:.5f} N, {m['mean_lon']:.5f} E")
    print(f"95% search radius: {m['r95_km']:.2f} km  ({m['r95_area_km2']:.1f} km^2)")
    if out["passes"] is not None:
        import leo_passes

        leo_passes.print_summary(out["passes"])
    print("Files written:")
    for f in out["files"]:
        print(f"  {f}")


if __name__ == "__main__":
    main()
