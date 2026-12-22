"""Monte Carlo leeway drift simulator for maritime search and rescue.

Total drift is the vector sum of the surface current and a fraction of the
10 m wind. An ensemble of particles, each with a slightly different leeway
and a small turbulent kick, outlines a search area rather than a single track.
"""

from __future__ import annotations

from pathlib import Path

import folium
import numpy as np
import pandas as pd

from env_data import EnvironmentData

EARTH_RADIUS_M = 6_371_000.0
N_PARTICLES = 50
DEFAULT_LEEWAY = 0.03
DEFAULT_DT_S = 3600
DEFAULT_HOURS = 48
# Spread of the leeway coefficient and RMS turbulent velocity (m/s).
LEEWAY_SIGMA = 0.0075
TURBULENCE_SIGMA = 0.04
RNG_SEED = 42


def velocity_to_degrees(lat_deg: float, u_ms: float, v_ms: float, dt_s: float) -> tuple[float, float]:
    """Convert an east/north velocity into a latitude/longitude step.

    ``u_ms`` is eastward and ``v_ms`` is northward. Longitude is scaled by
    ``cos(latitude)`` so a metre of eastward motion is shorter in degrees
    as latitude increases.
    """
    dlat = (v_ms * dt_s / EARTH_RADIUS_M) * (180.0 / np.pi)
    cos_lat = float(np.cos(np.deg2rad(lat_deg)))
    cos_lat = max(cos_lat, 1e-6)
    dlon = (u_ms * dt_s / (EARTH_RADIUS_M * cos_lat)) * (180.0 / np.pi)
    return dlat, dlon


def haversine_m(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Great-circle distance in metres. Inputs may be scalars or arrays."""
    phi1 = np.radians(lat1)
    phi2 = np.radians(lat2)
    dphi = np.radians(np.asarray(lat2) - np.asarray(lat1))
    dlam = np.radians(np.asarray(lon2) - np.asarray(lon1))
    a = np.sin(dphi / 2.0) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlam / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def simulate_drift(
    env: EnvironmentData,
    lat: float = 13.0,
    lon: float = 83.0,
    start: str = "2026-12-11T06:00:00",
    hours: int = DEFAULT_HOURS,
    dt_s: int = DEFAULT_DT_S,
    n_particles: int = N_PARTICLES,
    leeway_factor: float = DEFAULT_LEEWAY,
    seed: int = RNG_SEED,
) -> dict:
    """Advance an ensemble from the last known position.

    A particle is frozen at its last ocean position when forcing is missing
    (land or outside the dataset). Stopped particles stay in the ensemble so
    the mean and the search radius still account for them.
    """
    rng = np.random.default_rng(seed)
    leeway = np.clip(
        rng.normal(leeway_factor, LEEWAY_SIGMA, size=n_particles),
        0.0,
        0.15,
    )

    n_steps = int(round(hours * 3600 / dt_s))
    lat_hist = np.full((n_steps + 1, n_particles), lat, dtype=np.float64)
    lon_hist = np.full((n_steps + 1, n_particles), lon, dtype=np.float64)
    active = np.ones(n_particles, dtype=bool)
    when = pd.Timestamp(start)

    for step in range(n_steps):
        stamp = when.isoformat()
        for i in range(n_particles):
            if not active[i]:
                lat_hist[step + 1, i] = lat_hist[step, i]
                lon_hist[step + 1, i] = lon_hist[step, i]
                continue

            cond = env.get_conditions(lat_hist[step, i], lon_hist[step, i], stamp)
            if cond is None:
                active[i] = False
                lat_hist[step + 1, i] = lat_hist[step, i]
                lon_hist[step + 1, i] = lon_hist[step, i]
                continue

            u_turb, v_turb = rng.normal(0.0, TURBULENCE_SIGMA, size=2)
            u = cond["u_curr"] + leeway[i] * cond["u_wind"] + u_turb
            v = cond["v_curr"] + leeway[i] * cond["v_wind"] + v_turb
            dlat, dlon = velocity_to_degrees(lat_hist[step, i], u, v, dt_s)
            lat_hist[step + 1, i] = lat_hist[step, i] + dlat
            lon_hist[step + 1, i] = lon_hist[step, i] + dlon

        when += pd.Timedelta(seconds=dt_s)

    mean_lat = lat_hist.mean(axis=1)
    mean_lon = lon_hist.mean(axis=1)
    final_lat = lat_hist[-1]
    final_lon = lon_hist[-1]
    spread_m = haversine_m(mean_lat[-1], mean_lon[-1], final_lat, final_lon)
    radius_m = float(np.percentile(spread_m, 95))
    distance_m = float(haversine_m(lat, lon, mean_lat[-1], mean_lon[-1]))

    return {
        "lat0": lat,
        "lon0": lon,
        "start": pd.Timestamp(start),
        "lat_hist": lat_hist,
        "lon_hist": lon_hist,
        "active": active,
        "mean_lat": mean_lat,
        "mean_lon": mean_lon,
        "radius_m": radius_m,
        "distance_km": distance_m / 1000.0,
        "leeway": leeway,
    }


def save_results_csv(result: dict, path: str | Path = "drift_results.csv") -> Path:
    """Write final particle positions and the mean predicted position."""
    path = Path(path)
    n = result["lat_hist"].shape[1]
    particles = pd.DataFrame(
        {
            "record": "particle",
            "particle_id": np.arange(n, dtype=int),
            "latitude": result["lat_hist"][-1],
            "longitude": result["lon_hist"][-1],
            "active": result["active"],
            "leeway_factor": result["leeway"],
        }
    )
    mean_row = pd.DataFrame(
        [
            {
                "record": "mean",
                "particle_id": -1,
                "latitude": result["mean_lat"][-1],
                "longitude": result["mean_lon"][-1],
                "active": bool(result["active"].any()),
                "leeway_factor": float(np.mean(result["leeway"])),
            }
        ]
    )
    pd.concat([particles, mean_row], ignore_index=True).to_csv(path, index=False)
    return path


def save_drift_map(result: dict, path: str | Path = "drift_map.html") -> Path:
    """Interactive map of the LKP, mean track, particles, and 95% search circle."""
    path = Path(path)
    mean_track = list(zip(result["mean_lat"].tolist(), result["mean_lon"].tolist()))
    centre = mean_track[len(mean_track) // 2]
    fmap = folium.Map(location=centre, zoom_start=8, tiles="OpenStreetMap")

    folium.Marker(
        [result["lat0"], result["lon0"]],
        tooltip="Last known position",
        popup=f"LKP<br>{result['lat0']:.4f} N, {result['lon0']:.4f} E<br>{result['start']}",
        icon=folium.Icon(color="green", icon="ship", prefix="fa"),
    ).add_to(fmap)

    folium.PolyLine(
        mean_track,
        color="#1f4e79",
        weight=3,
        opacity=0.9,
        tooltip="Mean drift trajectory",
    ).add_to(fmap)

    finals = folium.FeatureGroup(name="Final particle positions")
    for i, (plat, plon, still_active) in enumerate(
        zip(result["lat_hist"][-1], result["lon_hist"][-1], result["active"])
    ):
        folium.CircleMarker(
            [float(plat), float(plon)],
            radius=4,
            color="#c45c26",
            fill=True,
            fill_opacity=0.85,
            tooltip=f"Particle {i}" + ("" if still_active else " (stopped)"),
        ).add_to(finals)
    finals.add_to(fmap)

    folium.Circle(
        [float(result["mean_lat"][-1]), float(result["mean_lon"][-1])],
        radius=result["radius_m"],
        color="red",
        weight=2,
        fill=True,
        fill_color="red",
        fill_opacity=0.15,
        tooltip="95% search area",
        popup=(
            f"Mean predicted position<br>"
            f"{result['mean_lat'][-1]:.4f} N, {result['mean_lon'][-1]:.4f} E<br>"
            f"95% radius {result['radius_m'] / 1000.0:.2f} km"
        ),
    ).add_to(fmap)

    folium.Marker(
        [float(result["mean_lat"][-1]), float(result["mean_lon"][-1])],
        tooltip="Mean predicted position",
        icon=folium.Icon(color="red", icon="crosshairs", prefix="fa"),
    ).add_to(fmap)

    folium.LayerControl().add_to(fmap)
    fmap.save(path)
    return path


def main() -> None:
    env = EnvironmentData()
    result = simulate_drift(env)
    save_results_csv(result, "drift_results.csv")
    save_drift_map(result, "drift_map.html")

    print(f"Mean final latitude:  {result['mean_lat'][-1]:.5f}")
    print(f"Mean final longitude: {result['mean_lon'][-1]:.5f}")
    print(f"Total distance drifted: {result['distance_km']:.2f} km")
    print("Saved drift_map.html")


if __name__ == "__main__":
    main()
