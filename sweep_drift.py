"""Parameter sweep of the drift model: search area against forecast time and leeway.

One simulation per leeway value (and random seed) is enough for every forecast
hour, because the particle histories already hold the position at each step.
For each hour the script applies the same containment metrics as
``sar_metrics.py`` (centroid and 95 % radius) to the whole ensemble.

    python sweep_drift.py --lat 13.0 --lon 83.0 --start 2026-12-11T06:00:00
    python sweep_drift.py --log beacon_log.jsonl --seeds 3
    python sweep_drift.py --hours 24 --leeways 0,0.02,0.04

Outputs (in ``output/sweep`` by default):
    sweep_results.csv   r95 radius, circle area, drift distance and centre shift per leeway and hour
    sweep_plot.png      r95 and centre shift against forecast hour, and final values against leeway

Stopped particles (land or outside the forcing grid) stay in the ensemble, as in
``boat_drift_sim.simulate_drift``.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
import pandas as pd

import boat_drift_sim
import sar_metrics
from env_data import EnvironmentData

ROOT = Path(__file__).resolve().parent
CHECKPOINT_HOURS = (6, 12, 24, 36, 48, 72)
SWATH_KM = {"EOS-04": 160.0, "SENTINEL-1A": 250.0}


def metrics_at_step(result: dict, step: int) -> dict[str, float]:
    """95 % radius, circle area and mean drift distance at one time step."""
    frame = pd.DataFrame(
        {"latitude": result["lat_hist"][step], "longitude": result["lon_hist"][step]}
    )
    m = sar_metrics.containment_metrics(frame)
    drift_km = float(
        boat_drift_sim.haversine_m(result["lat0"], result["lon0"], m["mean_lat"], m["mean_lon"]) / 1000.0
    )
    return {
        "r95_km": m["r95_km"],
        "r95_area_km2": m["r95_area_km2"],
        "mean_drift_km": drift_km,
        "mean_lat": float(m["mean_lat"]),
        "mean_lon": float(m["mean_lon"]),
    }


def run_sweep(
    env: EnvironmentData,
    lat: float,
    lon: float,
    start: str,
    hours: int,
    leeways: Sequence[float],
    seeds: Sequence[int],
    particles: int,
) -> pd.DataFrame:
    """One row per (leeway, seed, hour)."""
    rows = []
    for leeway in leeways:
        for seed in seeds:
            result = boat_drift_sim.simulate_drift(
                env,
                lat=lat,
                lon=lon,
                start=start,
                hours=hours,
                n_particles=particles,
                leeway_factor=leeway,
                seed=seed,
            )
            steps = result["lat_hist"].shape[0]
            for step in range(steps):
                hour = step * boat_drift_sim.DEFAULT_DT_S / 3600.0
                rows.append({"leeway": leeway, "seed": seed, "hour": hour, **metrics_at_step(result, step)})
    return pd.DataFrame(rows)


def aggregate(table: pd.DataFrame, ref_leeway: Optional[float] = None) -> pd.DataFrame:
    """Mean, min and max over seeds for each leeway and hour.

    ``centroid_shift_km`` is the distance between the ensemble centre for a leeway value
    and the centre for the reference leeway (same seed and hour). It shows how far a wrong
    leeway coefficient moves the search centre, which ``r95`` alone does not show.
    """
    leeways = sorted(table["leeway"].unique())
    if ref_leeway is None:
        ref_leeway = min(leeways, key=lambda v: abs(v - boat_drift_sim.DEFAULT_LEEWAY))
    ref = table[np.isclose(table["leeway"], ref_leeway)].set_index(["seed", "hour"])[["mean_lat", "mean_lon"]]
    keyed = table.set_index(["seed", "hour"])
    joined = keyed.join(ref.rename(columns={"mean_lat": "mean_lat_ref", "mean_lon": "mean_lon_ref"}))
    joined["centroid_shift_km"] = boat_drift_sim.haversine_m(
        joined["mean_lat"].to_numpy(), joined["mean_lon"].to_numpy(),
        joined["mean_lat_ref"].to_numpy(), joined["mean_lon_ref"].to_numpy(),
    ) / 1000.0
    table = joined.reset_index()
    grouped = table.groupby(["leeway", "hour"])
    out = grouped[["r95_km", "r95_area_km2", "mean_drift_km", "centroid_shift_km"]].mean()
    out["r95_km_min"] = grouped["r95_km"].min()
    out["r95_km_max"] = grouped["r95_km"].max()
    out = out.reset_index()
    out.attrs["ref_leeway"] = ref_leeway
    return out


def plot(summary: pd.DataFrame, path: Path) -> Optional[Path]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib is not installed, skipping the plot (pip install matplotlib).")
        return None

    ref = summary.attrs.get("ref_leeway")
    leeways = sorted(summary["leeway"].unique())
    greys = np.linspace(0.05, 0.7, len(leeways))
    styles = ["-", "--", "-.", ":", (0, (5, 1)), (0, (3, 1, 1, 1))]
    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(15, 4.2))

    for i, leeway in enumerate(leeways):
        part = summary[summary["leeway"] == leeway]
        kw = dict(linestyle=styles[i % len(styles)], color=str(greys[i]), linewidth=1.6, label=f"leeway {leeway:g}")
        ax1.plot(part["hour"], part["r95_km"], **kw)
        ax2.plot(part["hour"], part["centroid_shift_km"], **kw)
        if (part["r95_km_max"] > part["r95_km_min"]).any():
            ax1.fill_between(part["hour"], part["r95_km_min"], part["r95_km_max"], color=str(greys[i]), alpha=0.12)
    ax1.set_xlabel("Forecast time (h)")
    ax1.set_ylabel("95% search radius (km)")
    ax1.set_title("Spread: search radius")
    ax1.legend(fontsize=8, frameon=False)
    ax2.set_xlabel("Forecast time (h)")
    ax2.set_ylabel("km")
    ax2.set_title(f"Centre shift against leeway {ref:g}" if ref is not None else "Centre shift")

    last_hour = summary["hour"].max()
    final = summary[summary["hour"] == last_hour].sort_values("leeway")
    ax3.plot(final["leeway"], final["r95_km"], "o-", color="0.1", label="95% radius")
    ax3.plot(final["leeway"], final["centroid_shift_km"], "s--", color="0.45", label="centre shift")
    ax3.plot(final["leeway"], final["r95_km"] + final["centroid_shift_km"], "^:", color="0.25", label="radius + shift")
    ax3.set_xlabel("Leeway coefficient")
    ax3.set_ylabel("km")
    ax3.set_title(f"After {last_hour:g} h")
    ax3.legend(fontsize=8, frameon=False)
    for ax in (ax1, ax2, ax3):
        ax.grid(True, color="0.88", linewidth=0.6)

    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


def print_tables(summary: pd.DataFrame) -> None:
    hours = sorted(summary["hour"].unique())
    shown = [h for h in CHECKPOINT_HOURS if h in hours] or [hours[-1]]
    ref = summary.attrs.get("ref_leeway")
    print("95% search radius (km), and centre shift from the reference leeway" + (f" {ref:g}" if ref is not None else "") + " (km):")
    print("leeway  " + "  ".join(f"r95@{h:g}h" for h in shown) + "   " + "  ".join(f"shift@{h:g}h" for h in shown))
    for leeway in sorted(summary["leeway"].unique()):
        part = summary[summary["leeway"] == leeway].set_index("hour")
        r = "  ".join(f"{part.loc[h, 'r95_km']:>7.2f}" for h in shown)
        d = "  ".join(f"{part.loc[h, 'centroid_shift_km']:>9.2f}" for h in shown)
        print(f"{leeway:<6g}  {r}   {d}")
    last = summary[summary["hour"] == summary["hour"].max()]
    envelope = float((last["r95_km"] + last["centroid_shift_km"]).max())
    print(f"Radius that covers every leeway value in the sweep at {summary['hour'].max():g} h: {envelope:.1f} km "
          f"(95% radius plus centre shift, diameter {2 * envelope:.1f} km)")
    for name, swath in SWATH_KM.items():
        verdict = "one swath covers it" if swath >= 2 * envelope else "needs more than one swath"
        print(f"  {name} swath {swath:.0f} km: {verdict}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_argument_group("starting point (use --log, or --lat and --lon)")
    src.add_argument("--log", help="beacon JSON lines file; the last known position is used")
    src.add_argument("--lat", type=float, default=13.0)
    src.add_argument("--lon", type=float, default=83.0)
    src.add_argument("--start", help="start time, ISO UTC (default: from the log, or 2026-12-11T06:00:00)")
    p.add_argument("--ocean", default="ocean_currents.nc")
    p.add_argument("--wind", default="era5_wind.nc")
    p.add_argument("--hours", type=int, default=48)
    p.add_argument("--leeways", default="0,0.01,0.02,0.03,0.04,0.05", help="comma separated")
    p.add_argument("--particles", type=int, default=200)
    p.add_argument("--seeds", type=int, default=3, help="number of random seeds to average")
    p.add_argument("--ref-leeway", type=float, help="leeway the centre shift is measured against (default 0.03)")
    p.add_argument("--out", default=str(ROOT / "output" / "sweep"))
    args = p.parse_args()

    lat, lon, start = args.lat, args.lon, args.start
    if args.log:
        import beacon_to_drift

        events = beacon_to_drift.parse_events(Path(args.log).read_text(encoding="utf-8", errors="replace").splitlines())
        lkp = beacon_to_drift.pick_lkp(events)
        if lkp is None:
            raise SystemExit("No packet with a usable position in the log.")
        lat, lon = float(lkp["lat"]), float(lkp["lon"])
        start = beacon_to_drift.lkp_start_time(lkp, args.start)
    start = start or "2026-12-11T06:00:00"

    leeways = [float(x) for x in args.leeways.split(",") if x.strip()]
    seeds = [boat_drift_sim.RNG_SEED + i for i in range(args.seeds)]
    print(f"Start {lat:.4f} N, {lon:.4f} E at {start} UTC, {args.hours} h, "
          f"{len(leeways)} leeway values x {len(seeds)} seed(s), {args.particles} particles")

    env = EnvironmentData(ocean_path=args.ocean, wind_path=args.wind)
    table = run_sweep(env, lat, lon, start, args.hours, leeways, seeds, args.particles)
    summary = aggregate(table, args.ref_leeway)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "sweep_results.csv"
    summary.round(4).to_csv(csv_path, index=False)
    print_tables(summary)
    print(f"Wrote {csv_path}")
    png = plot(summary, out / "sweep_plot.png")
    if png:
        print(f"Wrote {png}")


if __name__ == "__main__":
    main()
