import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from custom_components.home_energy_manager.forecast_provider import (
    PVForecastProvider,
    _build_quarter_hour_profile,
    _integrate_forecast,
    _normalize_helios_forecast,
    parse_geosphere_timeseries,
)


def test_geosphere_parser_aligns_interval_radiation_and_converts_kelvin() -> None:
    payload = {
        "timestamps": [
            "2026-12-12T10:00:00Z",
            "2026-12-12T11:00:00Z",
            "2026-12-12T12:00:00Z",
        ],
        "features": [
            {
                "properties": {
                    "parameters": {
                        "ssrd_p50": {"data": [100, 500, 700]},
                        "2t_p50": {"data": [280.15, 281.15, 282.15]},
                    }
                }
            }
        ],
    }
    points = parse_geosphere_timeseries(
        payload,
        ghi_parameter="ssrd_p50",
        temperature_parameter="2t_p50",
    )
    assert len(points) == 2
    assert points[0]["timestamp"] == datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
    assert points[0]["ghi_w_m2"] == 500
    assert points[0]["temperature_c"] == 7.0
    assert points[1]["ghi_w_m2"] == 700
    assert points[1]["temperature_c"] == 8.0


def test_helios_normalizer_does_not_invent_missing_uncertainty_bands() -> None:
    points = _normalize_helios_forecast(
        {
            "forecast": [
                {
                    "datetime": "2026-12-12T10:00:00Z",
                    "watts": 1200,
                },
                {
                    "datetime": "2026-12-12T10:15:00Z",
                    "watts": 1000,
                    "p10": 700,
                    "p90": 1300,
                },
            ]
        }
    )
    assert len(points) == 2
    assert "p10" not in points[0]
    assert points[1]["p10"] == 700
    assert points[1]["p90"] == 1300


def test_helios_forecast_integrates_complete_today_and_tomorrow_coverage() -> None:
    now = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
    points = []
    for index in range(64):
        timestamp = now + timedelta(minutes=15 * index)
        points.append(
            {
                "datetime": timestamp.isoformat(),
                "watts": 1000,
                "p10": 500,
                "p90": 1500,
                "model": "Helios Forecast",
            }
        )
    tomorrow_start = datetime(2026, 12, 13, 0, 0, tzinfo=UTC)
    for index in range(96):
        timestamp = tomorrow_start + timedelta(minutes=15 * index)
        points.append(
            {
                "datetime": timestamp.isoformat(),
                "watts": 1000,
                "p10": 500,
                "p90": 1500,
                "model": "Helios Forecast",
            }
        )

    result = _integrate_forecast(points, now=now, timezone_name="UTC")
    assert result["pv_forecast_today_kwh"] == 16.0
    assert result["pv_forecast_tomorrow_kwh"] == 24.0
    assert result["pv_forecast_today_p10_kwh"] == 8.0
    assert result["pv_forecast_today_p90_kwh"] == 24.0
    assert result["pv_forecast_next_hour_w"] == 1000
    assert result["pv_forecast_next_hour_coverage_pct"] == 100.0


def test_incomplete_helios_coverage_does_not_publish_daily_energy() -> None:
    now = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
    result = _integrate_forecast(
        [
            {
                "datetime": now.isoformat(),
                "watts": 1000,
                "model": "Helios Forecast",
            }
        ],
        now=now,
        timezone_name="UTC",
    )
    assert result["pv_forecast_today_kwh"] is None
    assert result["pv_forecast_tomorrow_kwh"] is None


def test_cached_helios_poll_reuses_original_forecast_issue_time() -> None:
    """A 15-second coordinator poll must not manufacture new forecast snapshots."""
    async def exercise() -> None:
        provider = PVForecastProvider(SimpleNamespace())
        issued_at = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
        provider._helios_updated_at = issued_at.isoformat()
        provider._async_helios = AsyncMock(
            return_value=[
                {
                    "datetime": (issued_at + timedelta(hours=lead)).isoformat(),
                    "watts": 1000,
                    "model": "Helios Forecast",
                }
                for lead in (1, 6, 24, 48)
            ]
        )
        first = await provider.async_get_forecast(
            options={"pv_forecast_source": "auto"},
            now=issued_at,
            timezone_name="UTC",
        )
        second = await provider.async_get_forecast(
            options={"pv_forecast_source": "auto"},
            now=issued_at + timedelta(seconds=15),
            timezone_name="UTC",
        )
        assert first["pv_forecast_verification_points"]
        assert first["pv_forecast_verification_points"] == second["pv_forecast_verification_points"]
        assert second["pv_forecast_retrieved_at"] == issued_at.isoformat()

    asyncio.run(exercise())


def test_unexpected_provider_error_returns_explicit_unavailable_result() -> None:
    """A provider error is visible and never filled with synthetic zero forecasts."""
    provider = PVForecastProvider(SimpleNamespace())
    result = provider.unavailable_result("simulated provider failure")
    assert result["pv_forecast_status"] == "provider_error"
    assert result["pv_forecast_error"] == "simulated provider failure"
    assert result["pv_forecast_today_kwh"] is None
    assert result["pv_forecast_tomorrow_kwh"] is None
    assert result["pv_forecast_retrieved_at"] is None


def test_geo_hourly_pv_forecast_expands_to_aligned_quarter_hour_profile() -> None:
    now = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
    points = [
        {
            "datetime": "2026-12-12T08:00:00+00:00",
            "watts": 800,
            "model": "GeoSphere C-LAEF",
        },
        {
            "datetime": "2026-12-12T09:00:00+00:00",
            "watts": 1200,
            "model": "GeoSphere C-LAEF",
        },
    ]
    profile = _build_quarter_hour_profile(points, now=now, slots=8)
    assert len(profile) == 8
    assert [item["watts"] for item in profile[:3]] == [800, 800, 800]
    assert profile[3]["watts"] == 1200
    assert profile[0]["datetime"] == "2026-12-12T08:15:00+00:00"



def test_geosphere_weather_failure_exposes_request_diagnostics(monkeypatch) -> None:
    class FakeResponse:
        status = 200
        headers = {"Date": "Sat, 12 Dec 2026 12:00:00 GMT"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def raise_for_status(self):
            return None

        async def json(self, content_type=None):
            return {"timestamps": [], "features": []}

    class FakeSession:
        def get(self, *_args, **_kwargs):
            return FakeResponse()

    import custom_components.home_energy_manager.forecast_provider as provider_module

    monkeypatch.setattr(
        provider_module, "async_get_clientsession", lambda _hass: FakeSession()
    )
    provider = PVForecastProvider(
        SimpleNamespace(
            config=SimpleNamespace(latitude=47.69, longitude=16.07)
        )
    )

    async def exercise() -> dict:
        return await provider.async_get_forecast(
            options={
                "pv_forecast_source": "geosphere_only",
                "geosphere_model": "nwp-v2-1h-1km",
                "latitude": 47.69,
                "longitude": 16.07,
                "pv_array_1_kwp": 5.0,
                "pv_array_2_kwp": 0.0,
            },
            now=datetime(2026, 12, 12, 12, 0, tzinfo=UTC),
            timezone_name="Europe/Vienna",
        )

    result = asyncio.run(exercise())
    diagnostic = result["pv_forecast_weather_diagnostics"]
    assert result["pv_forecast_status"] == "weather_data_unavailable"
    assert diagnostic["provider"] == "GeoSphere Austria"
    assert diagnostic["http_status"] == 200
    assert diagnostic["model"] == "nwp-v2-1h-1km"
    assert diagnostic["latitude"] == 47.69
    assert diagnostic["longitude"] == 16.07
    assert diagnostic["timestamp_count"] == 0
    assert diagnostic["feature_count"] == 0
    assert diagnostic["weather_point_count"] == 0
    assert "timestamps" in result["pv_forecast_error"]
