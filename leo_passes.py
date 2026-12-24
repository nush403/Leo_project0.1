"""LEO SAR satellite pass windows over a drift-search centroid.

Reads ``sar_metrics.json`` and propagates EOS-04 and Sentinel-1A with
Skyfield. Live two-line elements come from CelesTrak; hardcoded elements
are used when that fetch fails so the forecast still runs offline.

Off-nadir angle
---------------
``off_nadir_approx_deg`` is the look angle at the satellite between local
nadir and the line of sight to the target, evaluated at culmination. In the
Earth-center / satellite / target triangle the angle at the ground between
local nadir and the satellite is ``90° + elevation``, so the law of sines is:

    sin(off_nadir) = R_target * cos(elevation) / R_satellite

``R_target`` and ``R_satellite`` are geocentric distances in kilometres.
This is the geometric off-nadir angle, not the radar incidence angle.
"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from skyfield.api import EarthSatellite, load, wgs84

ROOT = Path(__file__).resolve().parent
METRICS_PATH = ROOT / "sar_metrics.json"
OUTPUT_PATH = ROOT / "leo_passes.json"

CELESTRAK_TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR={norad_id}&FORMAT=TLE"
USER_AGENT = "leo-passes/1.0 (PS-03 LEO maritime SAR; research)"
TLE_TIMEOUT_S = 8.0

DEFAULT_FORECAST_HOURS = 48.0
DEFAULT_MIN_ELEVATION_DEG = 10.0

# Epochs 2026-12-23 / 2026-12-24, captured from CelesTrak for offline runs.
_EOS04_TLE = (
    "1 51656U 22013A   26357.34765763  .00001279  00000+0  76721-4 0  9990",
    "2 51656  97.5133   1.1321 0001784  81.3529 278.7904 15.12721151268086",
)
_SENTINEL1A_TLE = (
    "1 39634U 14016A   26358.21061681  .00000569  00000+0  12139-3 0  9994",
    "2 39634  98.1573   2.8082 0001361  82.8176 277.3180 14.62520520677749",
)


@dataclass(frozen=True)
class SatelliteSpec:
    """A SAR satellite tracked by this forecast."""

    name: str
    norad_id: int
    swath_km: float
    fallback_tle: tuple[str, str]


SATELLITES: tuple[SatelliteSpec, ...] = (
    SatelliteSpec("EOS-04", 51656, 160.0, _EOS04_TLE),
    SatelliteSpec("SENTINEL-1A", 39634, 250.0, _SENTINEL1A_TLE),
)


def load_metrics(path: Path = METRICS_PATH) -> dict[str, Any]:
    """Load the drift-centroid metrics produced by ``sar_metrics.py``."""
    if not path.is_file():
        raise FileNotFoundError(f"sar_metrics.json not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    missing = [key for key in ("mean_lat", "mean_lon", "r95_km") if key not in data]
    if missing:
        raise ValueError(f"sar_metrics.json is missing keys: {missing}")
    return data


def _parse_tle(text: str) -> tuple[str, str]:
    """Extract the first line-1 / line-2 pair from a CelesTrak body."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines[:-1]):
        nxt = lines[index + 1]
        if line.startswith("1 ") and nxt.startswith("2 ") and len(line) >= 69 and len(nxt) >= 69:
            return line, nxt
    raise ValueError("response did not contain a TLE pair")


def fetch_tle(spec: SatelliteSpec) -> tuple[str, str, str]:
    """Return ``(line1, line2, tle_source)`` for one satellite.

    ``tle_source`` is ``live_celestrak`` when the download succeeds and
    ``offline_fallback`` when the network request or the payload is unusable.
    """
    url = CELESTRAK_TLE_URL.format(norad_id=spec.norad_id)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TLE_TIMEOUT_S) as response:
            payload = response.read().decode("utf-8", errors="replace")
        line1, line2 = _parse_tle(payload)
        return line1, line2, "live_celestrak"
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return spec.fallback_tle[0], spec.fallback_tle[1], "offline_fallback"


def _utc_datetime(time):
    """Naive UTC datetime for a Skyfield time, rounded to the nearest second."""
    stamp = time.utc_datetime()
    if isinstance(stamp, (list, tuple)):
        stamp = stamp[0]
    if stamp.microsecond >= 500_000:
        stamp += timedelta(seconds=1)
    return stamp.replace(microsecond=0)


def _iso_utc(time) -> str:
    """Format a Skyfield time as an ISO-8601 UTC string at whole seconds."""
    return _utc_datetime(time).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scalar(value) -> float:
    """Collapse a Skyfield angle or distance sample to one float."""
    try:
        return float(value)
    except TypeError:
        return float(value[0])


def _off_nadir_deg(satellite: EarthSatellite, observer, when, elevation_deg: float) -> float:
    """Geometric off-nadir angle (degrees) at culmination. See module docstring."""
    target_radius_km = _scalar(observer.at(when).distance().km)
    satellite_radius_km = _scalar(satellite.at(when).distance().km)
    if satellite_radius_km <= 0.0:
        return float("nan")
    sine = target_radius_km * math.cos(math.radians(elevation_deg)) / satellite_radius_km
    sine = max(-1.0, min(1.0, sine))
    return math.degrees(math.asin(sine))


def _complete_passes(times, events) -> list[tuple[Any, list[Any], Any]]:
    """Keep only AOS → culmination → LOS triples fully inside the window.

    A pass already above the elevation mask at ``t0``, or still above it at
    ``t1``, has no matching rise or set. Those fragments are discarded.
    Several culminations between one rise and one set are kept so the
    highest peak can be selected later.
    """
    aos = None
    culminations: list[Any] = []
    complete: list[tuple[Any, list[Any], Any]] = []
    for index in range(len(events)):
        kind = int(events[index])
        sample = times[index]
        if kind == 0:
            aos = sample
            culminations = []
        elif kind == 1 and aos is not None:
            culminations.append(sample)
        elif kind == 2:
            if aos is not None and culminations:
                complete.append((aos, culminations, sample))
            aos = None
            culminations = []
    return complete


def _peak_culmination(satellite: EarthSatellite, observer, culminations: Sequence[Any]):
    """Return the culmination time with the greatest elevation."""
    best_time = culminations[0]
    best_alt = -90.0
    topocentric = (satellite - observer).at
    for sample in culminations:
        altitude = _scalar(topocentric(sample).altaz()[0].degrees)
        if altitude > best_alt:
            best_alt = altitude
            best_time = sample
    return best_time


def compute_passes(
    spec: SatelliteSpec,
    line1: str,
    line2: str,
    tle_source: str,
    latitude_deg: float,
    longitude_deg: float,
    r95_km: float,
    t0,
    t1,
    min_elevation_deg: float = DEFAULT_MIN_ELEVATION_DEG,
) -> list[dict[str, Any]]:
    """Propagate one satellite and return complete passes over the target."""
    satellite = EarthSatellite(line1, line2, spec.name, t0.ts)
    observer = wgs84.latlon(latitude_deg, longitude_deg)
    times, events = satellite.find_events(
        observer,
        t0,
        t1,
        altitude_degrees=min_elevation_deg,
    )
    covers = spec.swath_km >= 2.0 * r95_km
    passes: list[dict[str, Any]] = []
    topocentric = (satellite - observer).at

    for aos, culminations, los in _complete_passes(times, events):
        peak = _peak_culmination(satellite, observer, culminations)
        altitude, azimuth, distance = topocentric(peak).altaz()
        max_elev = _scalar(altitude.degrees)
        duration = (_iso_pair_seconds(aos, los))
        passes.append(
            {
                "satellite": spec.name,
                "norad_id": spec.norad_id,
                "swath_km": spec.swath_km,
                "aos_utc": _iso_utc(aos),
                "max_elev_utc": _iso_utc(peak),
                "los_utc": _iso_utc(los),
                "duration_sec": round(duration, 1),
                "max_elev_deg": round(max_elev, 2),
                "azimuth_deg": round(_scalar(azimuth.degrees) % 360.0, 2),
                "slant_range_km": round(_scalar(distance.km), 2),
                "off_nadir_approx_deg": round(_off_nadir_deg(satellite, observer, peak, max_elev), 2),
                "covers_r95_single_pass": covers,
                "tle_source": tle_source,
            }
        )
    return passes


def _iso_pair_seconds(start, end) -> float:
    """Elapsed UTC seconds between two Skyfield times, at whole-second resolution."""
    return float((_utc_datetime(end) - _utc_datetime(start)).total_seconds())


def build_report(
    metrics: dict[str, Any],
    forecast_hours: float = DEFAULT_FORECAST_HOURS,
    min_elevation_deg: float = DEFAULT_MIN_ELEVATION_DEG,
    satellites: Sequence[SatelliteSpec] = SATELLITES,
) -> dict[str, Any]:
    """Fetch elements, propagate every satellite, and assemble the JSON report."""
    timescale = load.timescale()
    window_start = timescale.now().utc_datetime().replace(tzinfo=timezone.utc)
    window_end = window_start + timedelta(hours=forecast_hours)
    t0 = timescale.from_datetime(window_start)
    t1 = timescale.from_datetime(window_end)

    mean_lat = float(metrics["mean_lat"])
    mean_lon = float(metrics["mean_lon"])
    r95_km = float(metrics["r95_km"])

    tle_sources: dict[str, str] = {}
    passes: list[dict[str, Any]] = []
    for spec in satellites:
        line1, line2, source = fetch_tle(spec)
        tle_sources[spec.name] = source
        passes.extend(
            compute_passes(
                spec,
                line1,
                line2,
                source,
                mean_lat,
                mean_lon,
                r95_km,
                t0,
                t1,
                min_elevation_deg,
            )
        )

    passes.sort(key=lambda item: item["aos_utc"])
    return {
        "target_centroid": {"mean_lat": mean_lat, "mean_lon": mean_lon},
        "r95_diameter_km": round(2.0 * r95_km, 6),
        "forecast_hours": forecast_hours,
        "min_elevation_deg": min_elevation_deg,
        "window_start_utc": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_end_utc": window_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tle_sources": tle_sources,
        "total_passes": len(passes),
        "passes": passes,
    }


def save_report(report: dict[str, Any], path: Path = OUTPUT_PATH) -> Path:
    """Write the pass report as pretty JSON."""
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def print_summary(report: dict[str, Any]) -> None:
    """Print an aligned pass table and confirm the JSON file was written."""
    headers = (
        "Satellite",
        "AOS (UTC)",
        "Max Elev",
        "Duration (s)",
        "Slant Range (km)",
        "TLE source",
        "R95 Cover",
    )
    rows = []
    for item in report["passes"]:
        rows.append(
            (
                item["satellite"],
                item["aos_utc"],
                f"{item['max_elev_deg']:.2f}",
                f"{item['duration_sec']:.1f}",
                f"{item['slant_range_km']:.2f}",
                item["tle_source"],
                "YES" if item["covers_r95_single_pass"] else "NO",
            )
        )
    widths = [len(header) for header in headers]
    for row in rows:
        widths = [max(width, len(cell)) for width, cell in zip(widths, row)]

    def _format(cells: tuple[str, ...]) -> str:
        return "  ".join(cell.ljust(width) for cell, width in zip(cells, widths))

    print(_format(headers))
    print(_format(tuple("-" * width for width in widths)))
    if rows:
        for row in rows:
            print(_format(row))
    else:
        print("No complete passes above the elevation mask in this window.")
    print(f"Passes: {report['total_passes']}")
    print(f"Saved {OUTPUT_PATH.name}")


def main() -> None:
    metrics = load_metrics()
    report = build_report(metrics)
    save_report(report)
    print_summary(report)


if __name__ == "__main__":
    main()
