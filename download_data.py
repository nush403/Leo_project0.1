"""Download the forcing data used by the drift simulator.

    python download_data.py --start 2026-12-10 --end 2026-12-15

Writes ocean_currents.nc (CMEMS surface currents, uo and vo) and era5_wind.nc
(ERA5 10 m wind, u10 and v10) to the project root. Both services need a free account:

    copernicusmarine login          # once, for the currents
    a ~/.cdsapirc file with a CDS API key, for the wind
                                    # on Windows: C:\\Users\\<name>\\.cdsapirc

The ERA5 dataset licence must be accepted once on the Copernicus CDS website
(dataset "ERA5 hourly data on single levels from 1940 to present", tab Download).
Choose a box that contains the start position and the whole drift.
"""

import argparse
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CMEMS_DATASET = "cmems_mod_glo_phy_anfc_0.083deg_PT1H-m"


def days_between(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def download_currents(start: date, end: date, box: tuple[float, float, float, float], out: Path) -> None:
    import copernicusmarine

    south, north, west, east = box
    copernicusmarine.subset(
        dataset_id=CMEMS_DATASET,
        variables=["uo", "vo"],
        minimum_longitude=west,
        maximum_longitude=east,
        minimum_latitude=south,
        maximum_latitude=north,
        minimum_depth=0,
        maximum_depth=1,
        start_datetime=f"{start.isoformat()}T00:00:00",
        end_datetime=f"{end.isoformat()}T00:00:00",
        output_directory=str(out.parent),
        output_filename=out.name,
        overwrite=True,
    )


def download_wind(start: date, end: date, box: tuple[float, float, float, float], out: Path) -> None:
    import cdsapi

    south, north, west, east = box
    days = days_between(start, end)
    request = {
        "product_type": "reanalysis",
        "variable": ["10m_u_component_of_wind", "10m_v_component_of_wind"],
        "year": sorted({f"{d.year}" for d in days}),
        "month": sorted({f"{d.month:02d}" for d in days}),
        "day": sorted({f"{d.day:02d}" for d in days}),
        "time": [f"{h:02d}:00" for h in range(24)],
        "area": [north, west, south, east],
        "data_format": "netcdf",
        "download_format": "unarchived",
    }
    cdsapi.Client().retrieve("reanalysis-era5-single-levels", request, str(out))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", required=True, help="first day, YYYY-MM-DD")
    p.add_argument("--end", required=True, help="last day, YYYY-MM-DD")
    p.add_argument("--south", type=float, default=10.0)
    p.add_argument("--north", type=float, default=16.0)
    p.add_argument("--west", type=float, default=80.0)
    p.add_argument("--east", type=float, default=86.0)
    p.add_argument("--only", choices=["currents", "wind"], help="download just one of the two files")
    args = p.parse_args()

    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    box = (args.south, args.north, args.west, args.east)
    if args.only != "wind":
        download_currents(start, end, box, ROOT / "ocean_currents.nc")
    if args.only != "currents":
        download_wind(start, end, box, ROOT / "era5_wind.nc")
    print("Done. Files are in", ROOT)


if __name__ == "__main__":
    main()
