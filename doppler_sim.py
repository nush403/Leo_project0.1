"""Doppler shift of a ground beacon as seen from a LEO satellite.

For every pass of EOS-04 and Sentinel-1A over a target position, the script
computes the carrier frequency shift at the beacon frequency, its rate of
change, and checks both against LoRa tolerance thresholds. It reuses the
satellite list and orbital-element loading from ``leo_passes.py``.

    python doppler_sim.py                       # target from sar_metrics.json
    python doppler_sim.py --lat 13.06 --lon 83.01 --hours 24
    python doppler_sim.py --offline             # stored orbital elements only

Model
-----
With ``rr`` the range rate (km/s, positive when the satellite moves away),
the one-way Doppler shift at carrier frequency ``f0`` is

    delta_f = -f0 * rr / c

The range rate is taken from the relative position and velocity vectors of
satellite and ground point, so Earth rotation is included.

Thresholds (from the LoRa direct-to-satellite literature, configurable)
-----------------------------------------------------------------------
* Carrier offset: a Doppler shift up to about 10 % of the bandwidth is
  reported as tolerable without degrading the error rate.
* Change within one packet: the shift should not change by more than
  ``BW / 2^(SF+1)`` while the packet is on the air.

These are literature values, not datasheet guarantees. Confirm them on the
bench with the real modules before relying on them.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np
from skyfield.api import EarthSatellite, load, wgs84

import leo_passes

ROOT = Path(__file__).resolve().parent
C_KM_S = 299_792.458


# --------------------------------------------------------------------------
# LoRa helpers
# --------------------------------------------------------------------------
def lora_airtime_s(
    payload_bytes: int,
    sf: int,
    bw_hz: float,
    coding_rate: int = 1,
    preamble_symbols: int = 8,
    crc: bool = True,
    explicit_header: bool = True,
) -> float:
    """Time on air of one LoRa packet (Semtech formula). ``coding_rate`` 1 means 4/5."""
    t_sym = (2**sf) / bw_hz
    low_data_rate = 1 if (sf >= 11 and t_sym >= 0.016) else 0
    implicit = 0 if explicit_header else 1
    numerator = 8 * payload_bytes - 4 * sf + 28 + (16 if crc else 0) - 20 * implicit
    payload_symbols = 8 + max(math.ceil(numerator / (4 * (sf - 2 * low_data_rate))) * (coding_rate + 4), 0)
    return (preamble_symbols + 4.25 + payload_symbols) * t_sym


def in_packet_tolerance_hz(sf: int, bw_hz: float) -> float:
    """Largest frequency change during one packet, ``BW / 2^(SF+1)``."""
    return bw_hz / 2 ** (sf + 1)


# --------------------------------------------------------------------------
# Doppler for one pass
# --------------------------------------------------------------------------
def doppler_profile(satellite, observer, ts, aos, los, freq_hz: float, step_s: float = 1.0) -> dict[str, np.ndarray]:
    """Sampled Doppler shift, its rate, range and elevation between AOS and LOS."""
    duration_s = (los.tt - aos.tt) * 86400.0
    n = max(int(round(duration_s / step_s)) + 1, 3)
    times = ts.tt_jd(np.linspace(aos.tt, los.tt, n))
    relative = (satellite - observer).at(times)
    position = relative.position.km
    velocity = relative.velocity.km_per_s
    distance = np.linalg.norm(position, axis=0)
    range_rate = np.sum(position * velocity, axis=0) / distance  # km/s, + when receding
    doppler = -freq_hz * range_rate / C_KM_S
    seconds = (times.tt - aos.tt) * 86400.0
    rate = np.gradient(doppler, seconds)
    elevation = relative.altaz()[0].degrees
    return {
        "seconds": seconds,
        "doppler_hz": doppler,
        "rate_hz_s": rate,
        "range_km": distance,
        "elevation_deg": np.asarray(elevation),
    }


def summarise_pass(
    name: str,
    profile: dict[str, np.ndarray],
    aos_iso: str,
    peak_second: float,
    airtime_s: float,
    offset_tol_hz: float,
    packet_tol_hz: float,
    tle_source: str,
) -> dict[str, Any]:
    doppler = profile["doppler_hz"]
    rate = profile["rate_hz_s"]
    max_offset = float(np.max(np.abs(doppler)))
    max_rate = float(np.max(np.abs(rate)))
    change_in_packet = max_rate * airtime_s
    return {
        "satellite": name,
        "aos_utc": aos_iso,
        "duration_s": round(float(profile["seconds"][-1]), 1),
        "max_elevation_deg": round(float(np.max(profile["elevation_deg"])), 2),
        "doppler_at_aos_hz": round(float(doppler[0]), 1),
        "doppler_at_los_hz": round(float(doppler[-1]), 1),
        "max_abs_doppler_hz": round(max_offset, 1),
        "max_abs_rate_hz_s": round(max_rate, 2),
        "change_in_one_packet_hz": round(change_in_packet, 1),
        "offset_within_tolerance": bool(max_offset <= offset_tol_hz),
        "packet_change_within_tolerance": bool(change_in_packet <= packet_tol_hz),
        "peak_time_s": round(float(peak_second), 1),
        "tle_source": tle_source,
    }


# --------------------------------------------------------------------------
# Whole run
# --------------------------------------------------------------------------
def run(
    lat: float,
    lon: float,
    start: Optional[datetime] = None,
    hours: float = 24.0,
    min_elevation_deg: float = 10.0,
    freq_hz: float = 865.5e6,
    sf: int = 10,
    bw_hz: float = 125_000.0,
    payload_bytes: int = 27,
    offset_tol_frac: float = 0.10,
    offline: bool = False,
    step_s: float = 1.0,
) -> dict[str, Any]:
    ts = load.timescale()
    window_start = (start or datetime.now(timezone.utc)).astimezone(timezone.utc)
    t0 = ts.from_datetime(window_start)
    t1 = ts.from_datetime(window_start + timedelta(hours=hours))
    observer = wgs84.latlon(lat, lon)

    airtime = lora_airtime_s(payload_bytes, sf, bw_hz)
    offset_tol = offset_tol_frac * bw_hz
    packet_tol = in_packet_tolerance_hz(sf, bw_hz)

    summaries: list[dict[str, Any]] = []
    curves: list[dict[str, Any]] = []
    for spec in leo_passes.SATELLITES:
        if offline:
            line1, line2, source = spec.fallback_tle[0], spec.fallback_tle[1], "offline_fallback"
        else:
            line1, line2, source = leo_passes.fetch_tle(spec)
        satellite = EarthSatellite(line1, line2, spec.name, ts)
        times, events = satellite.find_events(observer, t0, t1, altitude_degrees=min_elevation_deg)
        for aos, culminations, los in leo_passes._complete_passes(times, events):
            peak = leo_passes._peak_culmination(satellite, observer, culminations)
            profile = doppler_profile(satellite, observer, ts, aos, los, freq_hz, step_s)
            peak_second = (peak.tt - aos.tt) * 86400.0
            aos_iso = leo_passes._iso_utc(aos)
            summary = summarise_pass(
                spec.name, profile, aos_iso, peak_second, airtime, offset_tol, packet_tol, source
            )
            summaries.append(summary)
            curves.append({"satellite": spec.name, "aos_utc": aos_iso, "peak_second": peak_second, **profile})

    order = sorted(range(len(summaries)), key=lambda i: summaries[i]["aos_utc"])
    summaries = [summaries[i] for i in order]
    curves = [curves[i] for i in order]

    worst_offset = max((s["max_abs_doppler_hz"] for s in summaries), default=0.0)
    worst_change = max((s["change_in_one_packet_hz"] for s in summaries), default=0.0)
    return {
        "target": {"lat": lat, "lon": lon},
        "window_start_utc": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hours": hours,
        "link": {
            "freq_mhz": freq_hz / 1e6,
            "sf": sf,
            "bw_khz": bw_hz / 1e3,
            "payload_bytes": payload_bytes,
            "airtime_s": round(airtime, 4),
        },
        "thresholds": {
            "offset_tolerance_hz": offset_tol,
            "offset_tolerance_note": f"{offset_tol_frac:.0%} of bandwidth (literature value)",
            "in_packet_change_tolerance_hz": round(packet_tol, 1),
            "in_packet_note": "BW / 2^(SF+1) (literature value)",
        },
        "worst_case": {
            "max_abs_doppler_hz": worst_offset,
            "max_change_in_one_packet_hz": worst_change,
            "passes": len(summaries),
            "all_offsets_within_tolerance": all(s["offset_within_tolerance"] for s in summaries),
            "all_packet_changes_within_tolerance": all(s["packet_change_within_tolerance"] for s in summaries),
        },
        "passes": summaries,
        "_curves": curves,
    }


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------
def save_outputs(report: dict[str, Any], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    curves = report.pop("_curves")
    written: list[Path] = []

    summary_path = out_dir / "doppler_summary.json"
    summary_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    written.append(summary_path)

    csv_path = out_dir / "doppler_samples.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["satellite", "aos_utc", "seconds_since_aos", "doppler_hz", "rate_hz_s", "range_km", "elevation_deg"])
        for curve in curves:
            for i in range(len(curve["seconds"])):
                writer.writerow(
                    [
                        curve["satellite"],
                        curve["aos_utc"],
                        f"{curve['seconds'][i]:.1f}",
                        f"{curve['doppler_hz'][i]:.1f}",
                        f"{curve['rate_hz_s'][i]:.3f}",
                        f"{curve['range_km'][i]:.1f}",
                        f"{curve['elevation_deg'][i]:.2f}",
                    ]
                )
    written.append(csv_path)

    png_path = _plot(report, curves, out_dir / "doppler_curves.png")
    if png_path is not None:
        written.append(png_path)
    report["_curves"] = curves
    return written


def _plot(report: dict[str, Any], curves: list[dict[str, Any]], path: Path) -> Optional[Path]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib is not installed, skipping the plot (pip install matplotlib).")
        return None

    tol_khz = report["thresholds"]["offset_tolerance_hz"] / 1e3
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(8, 7), sharex=True)
    styles = {"EOS-04": "-", "SENTINEL-1A": "--"}
    for curve in curves:
        t = curve["seconds"] - curve["peak_second"]
        style = styles.get(curve["satellite"], "-")
        ax1.plot(t, curve["doppler_hz"] / 1e3, style, color="0.25", linewidth=1.0)
        ax2.plot(t, curve["rate_hz_s"], style, color="0.25", linewidth=1.0)
    for level in (tol_khz, -tol_khz):
        ax1.axhline(level, color="black", linestyle=":", linewidth=1.2)
    ax1.text(
        0.99, 0.97, f"dotted: +/-{tol_khz:.1f} kHz offset tolerance",
        transform=ax1.transAxes, ha="right", va="top", fontsize=8,
    )
    ax1.set_ylabel("Doppler shift (kHz)")
    ax2.set_ylabel("Doppler rate (Hz/s)")
    ax2.set_xlabel("Time relative to closest approach (s)")
    link = report["link"]
    ax1.set_title(
        f"Doppler at {link['freq_mhz']:.1f} MHz, {report['passes'] and len(report['passes'])} passes "
        f"(solid: EOS-04, dashed: Sentinel-1A)"
    )
    for ax in (ax1, ax2):
        ax.grid(True, color="0.85", linewidth=0.6)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


def print_summary(report: dict[str, Any]) -> None:
    link, thr, worst = report["link"], report["thresholds"], report["worst_case"]
    print(
        f"Link: {link['freq_mhz']:.1f} MHz, SF{link['sf']}, {link['bw_khz']:.0f} kHz, "
        f"{link['payload_bytes']} bytes, airtime {link['airtime_s']:.3f} s"
    )
    print(
        f"Tolerances: offset {thr['offset_tolerance_hz']:.0f} Hz ({thr['offset_tolerance_note']}), "
        f"change in one packet {thr['in_packet_change_tolerance_hz']:.0f} Hz"
    )
    headers = ("Satellite", "AOS (UTC)", "MaxEl", "MaxDoppler(Hz)", "MaxRate(Hz/s)", "Change/pkt(Hz)", "Offset", "In-packet")
    rows = [
        (
            p["satellite"], p["aos_utc"], f"{p['max_elevation_deg']:.1f}", f"{p['max_abs_doppler_hz']:.0f}",
            f"{p['max_abs_rate_hz_s']:.1f}", f"{p['change_in_one_packet_hz']:.0f}",
            "ok" if p["offset_within_tolerance"] else "EXCEEDS", "ok" if p["packet_change_within_tolerance"] else "EXCEEDS",
        )
        for p in report["passes"]
    ]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    fmt = lambda cells: "  ".join(c.ljust(w) for c, w in zip(cells, widths))
    print(fmt(headers))
    print(fmt(tuple("-" * w for w in widths)))
    for row in rows:
        print(fmt(row))
    print(
        f"Worst case over {worst['passes']} passes: {worst['max_abs_doppler_hz']:.0f} Hz offset, "
        f"{worst['max_change_in_one_packet_hz']:.0f} Hz change in one packet"
    )


def _default_target() -> tuple[float, float]:
    for candidate in (ROOT / "output" / "sar_metrics.json", ROOT / "sar_metrics.json"):
        if candidate.is_file():
            data = json.loads(candidate.read_text(encoding="utf-8"))
            return float(data["mean_lat"]), float(data["mean_lon"])
    return 13.0, 83.0


def main() -> None:
    default_lat, default_lon = _default_target()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lat", type=float, default=default_lat, help="target latitude (default: from sar_metrics.json)")
    p.add_argument("--lon", type=float, default=default_lon, help="target longitude (default: from sar_metrics.json)")
    p.add_argument("--start", help="window start, ISO UTC (default: now)")
    p.add_argument("--hours", type=float, default=24.0)
    p.add_argument("--min-elev", type=float, default=10.0, help="elevation mask in degrees")
    p.add_argument("--freq-mhz", type=float, default=865.5)
    p.add_argument("--sf", type=int, default=10)
    p.add_argument("--bw-khz", type=float, default=125.0)
    p.add_argument("--payload", type=int, default=27, help="packet length in bytes")
    p.add_argument("--offset-tol-frac", type=float, default=0.10, help="offset tolerance as a fraction of bandwidth")
    p.add_argument("--offline", action="store_true", help="use the stored orbital elements, no download")
    p.add_argument("--out", default=str(ROOT / "output" / "doppler"))
    args = p.parse_args()

    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc) if args.start else None
    report = run(
        args.lat, args.lon, start, args.hours, args.min_elev, args.freq_mhz * 1e6, args.sf,
        args.bw_khz * 1e3, args.payload, args.offset_tol_frac, args.offline,
    )
    print(f"Target {args.lat:.4f} N, {args.lon:.4f} E, window from {report['window_start_utc']}")
    print_summary(report)
    for path in save_outputs(report, Path(args.out)):
        print(f"  wrote {path}")


if __name__ == "__main__":
    main()
