"""Tests for doppler_sim.py and sweep_drift.py.  Run from the project root:  python -m pytest tests -q

No network access is needed: the Doppler test uses the stored orbital elements
and the sweep test uses small synthetic forcing files.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import doppler_sim  # noqa: E402
import sweep_drift  # noqa: E402
from test_bridge import make_forcing  # noqa: E402


def test_lora_airtime_matches_semtech_formula():
    # 27 byte packet, SF10, 125 kHz, CR 4/5, 8 symbol preamble, CRC on: about 0.412 s
    assert doppler_sim.lora_airtime_s(27, 10, 125_000) == pytest.approx(0.4117, abs=0.001)
    # SF7 is much shorter
    assert doppler_sim.lora_airtime_s(27, 7, 125_000) < 0.08


def test_in_packet_tolerance_formula():
    assert doppler_sim.in_packet_tolerance_hz(10, 125_000) == pytest.approx(61.0, abs=0.1)
    assert doppler_sim.in_packet_tolerance_hz(7, 125_000) == pytest.approx(488.3, abs=0.1)


def test_doppler_physics_on_stored_elements():
    report = doppler_sim.run(
        13.057, 83.011,
        start=datetime(2026, 12, 24, tzinfo=timezone.utc),
        hours=24,
        offline=True,
    )
    passes = report["passes"]
    assert passes, "expected at least one pass in 24 h"
    # A 500 to 800 km orbit at 865.5 MHz gives a peak shift of roughly 15 to 22 kHz.
    assert 8_000 < report["worst_case"]["max_abs_doppler_hz"] < 23_000
    for item in passes:
        # Approaching at rise (positive shift), receding at set (negative shift).
        assert item["doppler_at_aos_hz"] > 0 > item["doppler_at_los_hz"]
        assert item["max_abs_rate_hz_s"] > 0
    # the curve zero crossing happens near closest approach
    curve = report["_curves"][0]
    import numpy as np

    zero_idx = int(np.argmin(np.abs(curve["doppler_hz"])))
    assert abs(curve["seconds"][zero_idx] - curve["peak_second"]) < 40


def test_sweep_grows_with_time_and_leeway(tmp_path):
    from env_data import EnvironmentData

    ocean, wind = make_forcing(tmp_path)
    env = EnvironmentData(ocean_path=ocean, wind_path=wind)
    table = sweep_drift.run_sweep(
        env, 13.0, 83.0, "2026-12-11T06:00:00", hours=6, leeways=[0.0, 0.05], seeds=[1], particles=10
    )
    summary = sweep_drift.aggregate(table)
    assert set(summary["leeway"]) == {0.0, 0.05}
    assert summary["hour"].max() == 6.0

    low = summary[summary["leeway"] == 0.0].set_index("hour")
    high = summary[summary["leeway"] == 0.05].set_index("hour")
    # spread grows with time
    assert low.loc[6.0, "r95_km"] > low.loc[1.0, "r95_km"]
    # uniform 5 m/s northward wind: a larger leeway drifts further (clearly further over 6 h)
    assert high.loc[6.0, "mean_drift_km"] > low.loc[6.0, "mean_drift_km"] + 1.5


def test_sweep_centroid_shift_is_zero_for_reference(tmp_path):
    from env_data import EnvironmentData

    ocean, wind = make_forcing(tmp_path)
    env = EnvironmentData(ocean_path=ocean, wind_path=wind)
    table = sweep_drift.run_sweep(
        env, 13.0, 83.0, "2026-12-11T06:00:00", hours=4, leeways=[0.01, 0.03, 0.05], seeds=[1, 2], particles=10
    )
    summary = sweep_drift.aggregate(table, ref_leeway=0.03)
    last = summary[summary["hour"] == summary["hour"].max()].set_index("leeway")
    assert last.loc[0.03, "centroid_shift_km"] == pytest.approx(0.0, abs=1e-6)
    assert last.loc[0.05, "centroid_shift_km"] > 0.5
    assert last.loc[0.01, "centroid_shift_km"] > 0.5


def test_precomp_removes_offset_but_not_packet_change():
    import numpy as np
    import doppler_precomp

    t = np.arange(0.0, 400.0, 1.0)
    d = 20_000.0 * np.tanh(-(t - 200.0) / 60.0)  # +20 kHz to -20 kHz
    raw = doppler_precomp.residual_stats(t, d, 0.113, timing_err_s=0.0)
    off_err = doppler_precomp.residual_stats(t, d, 0.113, timing_err_s=2.0)
    assert raw["offset_hz"] < 200  # centred correction leaves half a packet of drift
    assert off_err["offset_hz"] > raw["offset_hz"]  # a timing error costs offset
    assert raw["packet_change_hz"] > 10  # change during the packet remains


def test_precomp_table_fit_and_overlap(tmp_path):
    import doppler_precomp

    report = doppler_precomp.analyse(
        13.057, 83.011, datetime(2026, 12, 24, tzinfo=timezone.utc), 24, True, 2.0, 20.0, 2.0
    )
    sat = next(r for r in report["profiles"] if r["profile"].startswith("satellite"))
    assert sat["offset_ok_precomp"] and sat["packet_ok"]
    assert report["table_fit_error_hz_max"] < 30
    kept = doppler_precomp.resolve_overlaps(report["_fits"])
    for a, b in zip(kept, kept[1:]):
        assert b["aos_epoch"] >= a["aos_epoch"] + a["duration_s"]
    path = doppler_precomp.emit_table(report["_fits"], tmp_path / "t.inc")
    assert "DOPPLER_TABLE_N" in path.read_text()
