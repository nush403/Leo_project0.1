"""Fake beacon: prints the same JSON lines the receiver firmware prints.

Use it to develop and test the ground software before the hardware works.
The vessel drifts at a constant velocity with GNSS noise, some packets are
lost, and SOS is raised after a chosen packet number.

    python fake_beacon.py --packets 20 > beacon_log.jsonl
    python fake_beacon.py --packets 20 --start 2026-12-11T06:00:00 --sos-after 5
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone

EARTH_RADIUS_M = 6_371_000.0


def generate(
    packets: int = 20,
    lat: float = 13.0,
    lon: float = 83.0,
    start: datetime | None = None,
    interval_s: int = 600,
    drift_east_ms: float = 0.25,
    drift_north_ms: float = 0.10,
    loss_rate: float = 0.2,
    sos_after: int = 5,
    seed: int = 1,
):
    """Yield receiver-style event dicts, one per packet that "arrives"."""
    rng = random.Random(seed)
    when = start or datetime.now(timezone.utc).replace(microsecond=0)
    beacon_id = "1A2B3C4D"
    true_lat, true_lon = lat, lon
    for seq in range(1, packets + 1):
        # move the true position
        true_lat += math.degrees(drift_north_ms * interval_s / EARTH_RADIUS_M)
        true_lon += math.degrees(
            drift_east_ms * interval_s / (EARTH_RADIUS_M * math.cos(math.radians(true_lat)))
        )
        when += timedelta(seconds=interval_s)
        if rng.random() < loss_rate:
            continue  # packet lost on the air

        hdop = round(rng.uniform(0.8, 2.5), 1)
        sigma_m = 2.5 * hdop
        noisy_lat = true_lat + math.degrees(rng.gauss(0, sigma_m) / EARTH_RADIUS_M)
        noisy_lon = true_lon + math.degrees(
            rng.gauss(0, sigma_m) / (EARTH_RADIUS_M * math.cos(math.radians(true_lat)))
        )
        yield {
            "event": "rx",
            "t_ms": seq * interval_s * 1000,
            "id": beacon_id,
            "seq": seq,
            "sos": int(seq >= sos_after),
            "fix": 1,
            "last_known": 0,
            "low_batt": 0,
            "utc": int(when.timestamp()),
            "lat": round(noisy_lat, 7),
            "lon": round(noisy_lon, 7),
            "hdop": hdop,
            "sats": rng.randint(6, 11),
            "batt_mv": 4050 - seq * 3,
            "rssi": round(rng.uniform(-115, -80), 1),
            "snr": round(rng.uniform(-5, 9), 1),
            "ferr_hz": round(rng.uniform(-900, 900)),
        }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--packets", type=int, default=20)
    p.add_argument("--lat", type=float, default=13.0)
    p.add_argument("--lon", type=float, default=83.0)
    p.add_argument("--start", help="ISO time of the first packet, UTC (default: now)")
    p.add_argument("--interval", type=int, default=600, help="seconds between packets")
    p.add_argument("--loss", type=float, default=0.2, help="fraction of packets lost")
    p.add_argument("--sos-after", type=int, default=5, help="packet number where SOS starts")
    p.add_argument("--seed", type=int, default=1)
    args = p.parse_args()

    start = None
    if args.start:
        start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)

    for event in generate(
        packets=args.packets,
        lat=args.lat,
        lon=args.lon,
        start=start,
        interval_s=args.interval,
        loss_rate=args.loss,
        sos_after=args.sos_after,
        seed=args.seed,
    ):
        sys.stdout.write(json.dumps(event) + "\n")


if __name__ == "__main__":
    main()
