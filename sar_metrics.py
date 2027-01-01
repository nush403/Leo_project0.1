"""Search-area containment metrics from a drift-ensemble CSV.

Reads the particle table written by ``boat_drift_sim.py`` and summarises the
active ensemble: centroid, 95% containment radius, and bounding box. Distances
use a local equirectangular scale of 111.32 km per degree of latitude.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
CSV_PATH = ROOT / "drift_results.csv"
JSON_PATH = ROOT / "sar_metrics.json"
KM_PER_DEG = 111.32


def _active_mask(active: pd.Series) -> pd.Series:
    """True for boolean True and for the strings ``True`` / ``true``."""
    if pd.api.types.is_bool_dtype(active):
        return active.fillna(False)
    text = active.astype(str).str.strip().str.lower()
    return text.eq("true")


def load_active_particles(path: Path = CSV_PATH) -> tuple[pd.DataFrame, int, int]:
    """Return active particles with valid coordinates, plus raw counts.

    The simulator also writes a ``mean`` summary row. Only ``particle`` rows
    are counted, so that summary is not treated as an extra drifter.
    """
    table = pd.read_csv(path)
    required = {"record", "particle_id", "latitude", "longitude", "active", "leeway_factor"}
    missing = required.difference(table.columns)
    if missing:
        raise ValueError(f"drift_results.csv is missing columns: {sorted(missing)}")

    particles = table.loc[table["record"].astype(str).str.strip().eq("particle")].copy()
    total = int(len(particles))
    active = particles.loc[_active_mask(particles["active"])].copy()
    active["latitude"] = pd.to_numeric(active["latitude"], errors="coerce")
    active["longitude"] = pd.to_numeric(active["longitude"], errors="coerce")
    active = active.dropna(subset=["latitude", "longitude"])
    return active, total, int(len(active))


def containment_metrics(particles: pd.DataFrame) -> dict[str, float]:
    """Centroid, 95% radius, and bounding box of an active ensemble."""
    if particles.empty:
        raise ValueError("No active particles with valid coordinates.")

    lat = particles["latitude"].to_numpy(dtype=np.float64)
    lon = particles["longitude"].to_numpy(dtype=np.float64)
    mean_lat = float(lat.mean())
    mean_lon = float(lon.mean())

    km_per_deg_lat = KM_PER_DEG
    km_per_deg_lon = KM_PER_DEG * float(np.cos(np.radians(mean_lat)))
    east_km = (lon - mean_lon) * km_per_deg_lon
    north_km = (lat - mean_lat) * km_per_deg_lat
    radius_km = np.hypot(east_km, north_km)

    r95_km = float(np.percentile(radius_km, 95))
    width_km = float(east_km.max() - east_km.min())
    height_km = float(north_km.max() - north_km.min())

    return {
        "mean_lat": mean_lat,
        "mean_lon": mean_lon,
        "r95_km": r95_km,
        "r95_area_km2": float(np.pi * r95_km**2),
        "bbox_width_km": width_km,
        "bbox_height_km": height_km,
        "bbox_area_km2": float(width_km * height_km),
    }


def build_report(path: Path = CSV_PATH) -> dict:
    particles, total, active_count = load_active_particles(path)
    metrics = containment_metrics(particles)
    return {
        "source": str(path),
        "total_particles": total,
        "active_particles": active_count,
        **metrics,
    }


def save_report(report: dict, path: Path = JSON_PATH) -> Path:
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def print_report(report: dict) -> None:
    print(f"Total particles:       {report['total_particles']}")
    print(f"Active particles:      {report['active_particles']}")
    print(f"Centroid latitude:     {report['mean_lat']:.6f}")
    print(f"Centroid longitude:    {report['mean_lon']:.6f}")
    print(f"95% radius (r95_km):   {report['r95_km']:.4f} km")
    print(f"95% circle area:       {report['r95_area_km2']:.4f} km^2")
    print(f"Bounding-box width:    {report['bbox_width_km']:.4f} km")
    print(f"Bounding-box height:   {report['bbox_height_km']:.4f} km")
    print(f"Bounding-box area:     {report['bbox_area_km2']:.4f} km^2")
    print(f"Saved {JSON_PATH.name}")


def main() -> None:
    report = build_report()
    save_report(report)
    print_report(report)


if __name__ == "__main__":
    main()
