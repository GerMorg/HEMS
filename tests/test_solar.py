from datetime import UTC, datetime

from custom_components.home_energy_manager.hem_core.solar import (
    estimate_plane_of_array_irradiance,
    forecast_pv_power,
    solar_position,
)


def test_solar_position_is_daylight_near_summer_solar_noon_in_vorarlberg() -> None:
    position = solar_position(
        datetime(2026, 6, 21, 10, 30, tzinfo=UTC),
        latitude=47.25,
        longitude=9.6,
    )
    assert 0 <= position["zenith_deg"] < 45
    assert 120 <= position["azimuth_deg"] <= 240


def test_plane_of_array_irradiance_is_zero_at_night_and_positive_in_daylight() -> None:
    night = estimate_plane_of_array_irradiance(
        ghi_w_m2=800,
        timestamp=datetime(2026, 6, 21, 0, 0, tzinfo=UTC),
        latitude=47.25,
        longitude=9.6,
        tilt_deg=30,
        azimuth_deg=180,
    )
    daylight = estimate_plane_of_array_irradiance(
        ghi_w_m2=800,
        timestamp=datetime(2026, 6, 21, 10, 30, tzinfo=UTC),
        latitude=47.25,
        longitude=9.6,
        tilt_deg=30,
        azimuth_deg=180,
    )
    assert night == 0
    assert daylight > 0


def test_pv_forecast_applies_inverter_ac_clipping() -> None:
    points = forecast_pv_power(
        [
            {
                "timestamp": "2026-06-21T10:00:00+00:00",
                "ghi_w_m2": 1000,
                "temperature_c": 25,
            }
        ],
        latitude=47.25,
        longitude=9.6,
        arrays=[
            {"capacity_kw": 10, "tilt_deg": 30, "azimuth_deg": 180},
        ],
        system_losses_pct=0,
        temperature_coefficient_pct_per_c=0,
        inverter_max_ac_kw=3,
    )
    assert len(points) == 1
    assert points[0]["watts"] == 3000
    assert points[0]["model"] == "geosphere_claef_physics"


def test_pv_forecast_skips_naive_timestamps_and_invalid_weather() -> None:
    points = forecast_pv_power(
        [
            {"timestamp": "2026-06-21T10:00:00", "ghi_w_m2": 900, "temperature_c": 20},
            {"timestamp": "2026-06-21T10:00:00+00:00", "ghi_w_m2": 1600, "temperature_c": 20},
        ],
        latitude=47.25,
        longitude=9.6,
        arrays=[{"capacity_kw": 8, "tilt_deg": 30, "azimuth_deg": 180}],
    )
    assert points == []
