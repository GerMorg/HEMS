"""Physics-based PV power conversion for GeoSphere forecast weather inputs."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from math import atan2, cos, pi, radians, sin, tan
from typing import Any

SOLAR_CONSTANT_W_M2 = 1367.0


def _clamp(value: float, lower: float, upper: float) -> float:
    return min(upper, max(lower, value))


def acos_safe(value: float) -> float:
    """Return arccos in degrees with numerical clipping."""
    from math import acos

    return acos(_clamp(value, -1.0, 1.0)) * 180 / pi


def solar_position(timestamp: datetime, latitude: float, longitude: float) -> dict[str, float]:
    """Approximate apparent solar zenith and azimuth (degrees, clockwise from north)."""
    utc_timestamp = timestamp.astimezone(UTC)
    utc = utc_timestamp.utctimetuple()
    day = utc.tm_yday
    hour = (
        utc_timestamp.hour
        + utc_timestamp.minute / 60
        + utc_timestamp.second / 3600
        + utc_timestamp.microsecond / 3_600_000_000
    )
    gamma = 2 * pi / 365 * (day - 1 + (hour - 12) / 24)

    equation_time = 229.18 * (
        0.000075
        + 0.001868 * cos(gamma)
        - 0.032077 * sin(gamma)
        - 0.014615 * cos(2 * gamma)
        - 0.040849 * sin(2 * gamma)
    )
    declination = (
        0.006918
        - 0.399912 * cos(gamma)
        + 0.070257 * sin(gamma)
        - 0.006758 * cos(2 * gamma)
        + 0.000907 * sin(2 * gamma)
        - 0.002697 * cos(3 * gamma)
        + 0.00148 * sin(3 * gamma)
    )
    true_solar_minutes = (hour * 60 + equation_time + 4 * longitude) % 1440
    hour_angle = radians(true_solar_minutes / 4 - 180)
    lat = radians(latitude)

    cos_zenith = _clamp(
        sin(lat) * sin(declination)
        + cos(lat) * cos(declination) * cos(hour_angle),
        -1.0,
        1.0,
    )
    zenith = acos_safe(cos_zenith)
    azimuth = (
        atan2(
            sin(hour_angle),
            cos(hour_angle) * sin(lat) - tan(declination) * cos(lat),
        )
        * 180
        / pi
        + 180
    ) % 360
    return {"zenith_deg": zenith, "azimuth_deg": azimuth}


def estimate_plane_of_array_irradiance(
    *,
    ghi_w_m2: float,
    timestamp: datetime,
    latitude: float,
    longitude: float,
    tilt_deg: float,
    azimuth_deg: float,
    albedo: float = 0.20,
) -> float:
    """Transpose global horizontal irradiance onto a fixed tilted array.

    The Erbs diffuse-fraction model and isotropic-sky transposition form a
    deterministic engineering approximation, not a ray-tracing model.
    """
    ghi = _clamp(float(ghi_w_m2), 0.0, 1500.0)
    if ghi <= 0:
        return 0.0

    position = solar_position(timestamp, latitude, longitude)
    zenith = radians(position["zenith_deg"])
    solar_azimuth = radians(position["azimuth_deg"])
    tilt = radians(_clamp(tilt_deg, 0.0, 90.0))
    panel_azimuth = radians(azimuth_deg % 360)
    cos_zenith = max(0.0, cos(zenith))
    if cos_zenith <= 0:
        return 0.0

    utc_timestamp = timestamp.astimezone(UTC)
    day_angle = 2 * pi * (utc_timestamp.timetuple().tm_yday - 1) / 365
    extraterrestrial = SOLAR_CONSTANT_W_M2 * (1 + 0.033 * cos(day_angle))
    clearness_index = _clamp(
        ghi / max(1.0, extraterrestrial * cos_zenith), 0.0, 1.2
    )

    if clearness_index <= 0.22:
        diffuse_fraction = 1 - 0.09 * clearness_index
    elif clearness_index <= 0.80:
        diffuse_fraction = (
            0.9511
            - 0.1604 * clearness_index
            + 4.388 * clearness_index**2
            - 16.638 * clearness_index**3
            + 12.336 * clearness_index**4
        )
    else:
        diffuse_fraction = 0.165

    diffuse_fraction = _clamp(diffuse_fraction, 0.05, 1.0)
    dhi = ghi * diffuse_fraction
    dni = min(1200.0, max(0.0, (ghi - dhi) / max(cos_zenith, 0.065)))

    cos_incidence = (
        cos(zenith) * cos(tilt)
        + sin(zenith) * sin(tilt) * cos(solar_azimuth - panel_azimuth)
    )
    beam = dni * max(0.0, cos_incidence)
    sky_diffuse = dhi * (1 + cos(tilt)) / 2
    ground_reflected = ghi * _clamp(albedo, 0.0, 0.9) * (1 - cos(tilt)) / 2
    return max(0.0, beam + sky_diffuse + ground_reflected)


def forecast_pv_power(
    weather: Iterable[dict[str, Any]],
    *,
    latitude: float,
    longitude: float,
    arrays: list[dict[str, float]],
    system_losses_pct: float = 14.0,
    temperature_coefficient_pct_per_c: float = -0.35,
    inverter_max_ac_kw: float = 0.0,
    noct_c: float = 45.0,
    albedo: float = 0.20,
) -> list[dict[str, Any]]:
    """Calculate AC-side PV power for one or more differently oriented arrays.

    GeoSphere timestamps are treated as the beginning of each hourly interval.
    Irradiance is an interval mean; solar position is evaluated at the interval
    midpoint. The output timestamp remains the interval start for energy sums.
    """
    active_arrays = [
        item for item in arrays if float(item.get("capacity_kw", 0.0)) > 0
    ]
    if not active_arrays:
        return []

    total_capacity_kw = sum(float(item.get("capacity_kw", 0.0)) for item in active_arrays)
    loss_factor = 1 - _clamp(system_losses_pct, 0.0, 60.0) / 100
    temp_coeff = _clamp(temperature_coefficient_pct_per_c, -1.5, 0.0) / 100
    effective_noct = _clamp(noct_c, 25.0, 65.0)
    effective_albedo = _clamp(albedo, 0.0, 0.9)
    forecasts: list[dict[str, Any]] = []

    for row in weather:
        timestamp_raw = row.get("timestamp")
        try:
            timestamp = (
                timestamp_raw
                if isinstance(timestamp_raw, datetime)
                else datetime.fromisoformat(str(timestamp_raw).replace("Z", "+00:00"))
            )
        except (TypeError, ValueError):
            continue
        if timestamp.tzinfo is None:
            continue

        try:
            ghi = float(row.get("ghi_w_m2"))
            ambient_c = float(row.get("temperature_c", 15.0))
        except (TypeError, ValueError):
            continue
        if not (0 <= ghi <= 1500 and -80 <= ambient_c <= 60):
            continue

        midpoint = timestamp + timedelta(minutes=30)
        total_dc_w = 0.0
        total_poa_capacity = 0.0
        for array in active_arrays:
            capacity_kw = float(array.get("capacity_kw", 0.0))
            tilt = float(array.get("tilt_deg", 30.0))
            azimuth = float(array.get("azimuth_deg", 180.0))
            poa = estimate_plane_of_array_irradiance(
                ghi_w_m2=ghi,
                timestamp=midpoint,
                latitude=latitude,
                longitude=longitude,
                tilt_deg=tilt,
                azimuth_deg=azimuth,
                albedo=effective_albedo,
            )
            cell_temp = ambient_c + (effective_noct - 20.0) * poa / 800.0
            thermal_factor = _clamp(
                1 + temp_coeff * (cell_temp - 25.0), 0.65, 1.08
            )
            dc_w = (
                capacity_kw * 1000 * (poa / 1000) * thermal_factor * loss_factor
            )
            total_dc_w += max(0.0, dc_w)
            total_poa_capacity += poa * capacity_kw

        ac_w = total_dc_w
        if inverter_max_ac_kw > 0:
            ac_w = min(ac_w, inverter_max_ac_kw * 1000)

        forecasts.append(
            {
                "datetime": timestamp.isoformat(),
                "watts": round(max(0.0, ac_w), 1),
                "ghi_w_m2": round(ghi, 1),
                "temperature_c": round(ambient_c, 1),
                "plane_of_array_w_m2": round(
                    total_poa_capacity / total_capacity_kw, 1
                ),
                "model": "geosphere_claef_physics",
            }
        )
    return forecasts
