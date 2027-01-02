"""Tests for the beacon bridge. Run from the project root:  python -m pytest tests -q

The drift run uses small synthetic forcing files written to a temp folder,
so no real CMEMS or ERA5 download is needed.
"""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import beacon_to_drift as b2d  # noqa: E402
import fake_beacon  # noqa: E402


def make_forcing(tmp_path: Path) -> tuple[str, str]:
    """Uniform 0.2 m/s eastward current and 5 m/s northward wind, 3 days hourly."""
    times = pd.date_range("2026-12-11", periods=72, freq="h")
    lats = np.linspace(11.0, 15.0, 17)
    lons = np.linspace(81.0, 85.0, 17)
    shape = (len(times), len(lats), len(lons))
    coords = {"time": times, "latitude": lats, "longitude": lons}

    ocean = xr.Dataset(
        {
            "uo": (("time", "latitude", "longitude"), np.full(shape, 0.2)),
            "vo": (("time", "latitude", "longitude"), np.zeros(shape)),
        },
        coords=coords,
    )
    wind = xr.Dataset(
        {
            "u10": (("time", "latitude", "longitude"), np.zeros(shape)),
            "v10": (("time", "latitude", "longitude"), np.full(shape, 5.0)),
        },
        coords=coords,
    ).rename({"time": "valid_time"})
    ocean_path = tmp_path / "ocean.nc"
    wind_path = tmp_path / "wind.nc"
    ocean.to_netcdf(ocean_path)
    wind.to_netcdf(wind_path)
    return str(ocean_path), str(wind_path)


def test_parse_skips_noise():
    lines = [
        '{"event":"receiver_ready"}',
        "garbage line",
        '{"event":"bad_packet","status":-7}',
        '{"event":"rx","id":"AA","seq":1,"lat":13.0,"lon":83.0,"fix":1}',
        '{"event":"rx","id":"AA","seq":2',  # truncated
    ]
    events = b2d.parse_events(lines)
    assert len(events) == 1 and events[0]["seq"] == 1


def test_pick_lkp_latest_usable():
    events = [
        {"event": "rx", "id": "A", "seq": 1, "utc": 100, "lat": 13.0, "lon": 83.0, "fix": 1},
        {"event": "rx", "id": "A", "seq": 2, "utc": 200, "lat": 0.0, "lon": 0.0, "fix": 0},
        {"event": "rx", "id": "A", "seq": 3, "utc": 300, "lat": 13.1, "lon": 83.1, "fix": 0, "last_known": 1},
    ]
    lkp = b2d.pick_lkp(events)
    assert lkp["seq"] == 3
    assert b2d.pick_lkp([events[1]]) is None


def test_start_time_from_packet_and_override():
    lkp = {"utc": 1765432800}  # 2025-12-11T06:00:00Z
    assert b2d.lkp_start_time(lkp, None) == "2025-12-11T06:00:00"
    assert b2d.lkp_start_time(lkp, "2026-12-11T06:00:00") == "2026-12-11T06:00:00"


def test_fake_beacon_lines_parse():
    lines = [json.dumps(e) for e in fake_beacon.generate(packets=10, seed=3)]
    events = b2d.parse_events(lines)
    assert 1 <= len(events) <= 10
    assert b2d.pick_lkp(events) is not None


def test_end_to_end_and_her_files_untouched(tmp_path):
    before = {p.name: hashlib.md5(p.read_bytes()).hexdigest() for p in ROOT.glob("*.csv")}
    ocean, wind = make_forcing(tmp_path)

    lines = [json.dumps(e) for e in fake_beacon.generate(packets=8, sos_after=2, seed=5)]
    lkp = b2d.pick_lkp(b2d.parse_events(lines))
    out = b2d.run_pipeline(
        lkp,
        start="2026-12-11T06:00:00",
        ocean=ocean,
        wind=wind,
        out_dir=tmp_path / "out",
        hours=6,
        particles=10,
        leeway=0.03,
        passes=True,
    )

    for f in out["files"]:
        assert Path(f).is_file()
    m = out["metrics"]
    # 6 h of 0.2 m/s east plus 3 % of 5 m/s north: roughly 4.3 km east, 3.2 km north.
    result = out["result"]
    assert result["mean_lon"][-1] > lkp["lon"]
    assert result["mean_lat"][-1] > lkp["lat"]
    assert 3.0 < result["distance_km"] < 8.0
    assert m["active_particles"] == 10
    assert out["passes"]["total_passes"] >= 0

    after = {p.name: hashlib.md5(p.read_bytes()).hexdigest() for p in ROOT.glob("*.csv")}
    assert before == after
