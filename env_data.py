"""Ocean-current and wind forcing for the LEO maritime drift simulator.

Loads CMEMS surface currents and ERA5 10 m wind, normalises their coordinates,
and samples both fields at an arbitrary point with linear interpolation.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
import xarray as xr


class EnvironmentData:
    """Surface current and wind sampled from local NetCDF forcing files.

    Parameters
    ----------
    ocean_path:
        CMEMS current file with variables ``uo`` and ``vo`` (m/s).
    wind_path:
        ERA5 wind file with variables ``u10`` and ``v10`` (m/s).
    """

    def __init__(
        self,
        ocean_path: str = "ocean_currents.nc",
        wind_path: str = "era5_wind.nc",
    ) -> None:
        self.ocean_path = ocean_path
        self.wind_path = wind_path
        self.ocean = self._prepare_ocean(ocean_path)
        self.wind = self._prepare_wind(wind_path)

    @staticmethod
    def _open(path: str) -> xr.Dataset:
        with xr.open_dataset(path) as ds:
            return ds.load()

    @staticmethod
    def _sort_horizontal(ds: xr.Dataset) -> xr.Dataset:
        """Return ``ds`` with latitude and longitude in ascending order."""
        return ds.sortby(["latitude", "longitude"])

    def _prepare_ocean(self, path: str) -> xr.Dataset:
        ds = self._open(path)
        if "depth" in ds.dims or "depth" in ds.coords:
            ds = ds.squeeze("depth", drop=True)
        return self._sort_horizontal(ds)

    def _prepare_wind(self, path: str) -> xr.Dataset:
        ds = self._open(path)
        if "valid_time" in ds.dims or "valid_time" in ds.coords:
            ds = ds.rename({"valid_time": "time"})
        return self._sort_horizontal(ds)

    @staticmethod
    def _axis_numeric(values: np.ndarray) -> np.ndarray:
        arr = np.asarray(values)
        if np.issubdtype(arr.dtype, np.datetime64):
            return arr.astype("datetime64[ns]").astype(np.int64)
        return arr.astype(np.float64)

    @classmethod
    def _bracket(cls, coord: np.ndarray, value: float) -> Optional[tuple[int, int, float]]:
        """Locate the ascending-axis cell containing ``value``.

        Returns ``(lo, hi, weight)`` where ``weight`` is the fraction of the
        way from ``lo`` to ``hi``. Returns None when ``value`` is outside the
        axis, so the caller does not extrapolate.
        """
        axis = cls._axis_numeric(coord)
        if value < axis[0] or value > axis[-1]:
            return None
        hi = int(np.searchsorted(axis, value, side="right"))
        hi = min(max(hi, 1), axis.size - 1)
        lo = hi - 1
        span = axis[hi] - axis[lo]
        weight = 0.0 if span == 0 else float((value - axis[lo]) / span)
        return lo, hi, weight

    @classmethod
    def _interp_component(
        cls,
        field: xr.DataArray,
        lat: float,
        lon: float,
        when_ns: int,
    ) -> Optional[float]:
        time_cell = cls._bracket(field["time"].values, when_ns)
        lat_cell = cls._bracket(field["latitude"].values, lat)
        lon_cell = cls._bracket(field["longitude"].values, lon)
        if time_cell is None or lat_cell is None or lon_cell is None:
            return None

        (t0, t1, wt) = time_cell
        (y0, y1, wy) = lat_cell
        (x0, x1, wx) = lon_cell
        data = field.values
        corners = (
            data[t0, y0, x0],
            data[t1, y0, x0],
            data[t0, y1, x0],
            data[t1, y1, x0],
            data[t0, y0, x1],
            data[t1, y0, x1],
            data[t0, y1, x1],
            data[t1, y1, x1],
        )
        if not np.all(np.isfinite(corners)):
            return None

        c000, c100, c010, c110, c001, c101, c011, c111 = (float(c) for c in corners)
        value = (
            c000 * (1.0 - wt) * (1.0 - wy) * (1.0 - wx)
            + c100 * wt * (1.0 - wy) * (1.0 - wx)
            + c010 * (1.0 - wt) * wy * (1.0 - wx)
            + c110 * wt * wy * (1.0 - wx)
            + c001 * (1.0 - wt) * (1.0 - wy) * wx
            + c101 * wt * (1.0 - wy) * wx
            + c011 * (1.0 - wt) * wy * wx
            + c111 * wt * wy * wx
        )
        if not np.isfinite(value):
            return None
        return value

    def get_conditions(
        self,
        lat: float,
        lon: float,
        timestamp,
    ) -> Optional[dict[str, float]]:
        """Return interpolated current and wind components at one point.

        Parameters
        ----------
        lat, lon:
            Query position in degrees north and degrees east.
        timestamp:
            Time accepted by :class:`pandas.Timestamp` (datetime or ISO string).

        Returns
        -------
        dict or None
            ``u_curr``, ``v_curr``, ``u_wind``, and ``v_wind`` in m/s.
            ``None`` when the point is over land, outside either grid, or
            any interpolated component is NaN.
        """
        try:
            when = pd.Timestamp(timestamp)
        except (TypeError, ValueError, OverflowError):
            return None
        if when.tzinfo is not None:
            when = when.tz_convert("UTC").tz_localize(None)
        when_ns = int(when.to_datetime64().astype("datetime64[ns]").astype(np.int64))

        try:
            u_curr = self._interp_component(self.ocean["uo"], lat, lon, when_ns)
            v_curr = self._interp_component(self.ocean["vo"], lat, lon, when_ns)
            u_wind = self._interp_component(self.wind["u10"], lat, lon, when_ns)
            v_wind = self._interp_component(self.wind["v10"], lat, lon, when_ns)
        except (KeyError, ValueError, TypeError):
            return None

        if None in (u_curr, v_curr, u_wind, v_wind):
            return None
        return {
            "u_curr": u_curr,
            "v_curr": v_curr,
            "u_wind": u_wind,
            "v_wind": v_wind,
        }


if __name__ == "__main__":
    env = EnvironmentData()
    result = env.get_conditions(lat=12.0, lon=83.0, timestamp="2026-12-12T12:00:00")
    print(result)
