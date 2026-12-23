import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import custom_components.home_energy_manager.forecast_provider as provider_module
from custom_components.home_energy_manager.const import GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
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


def test_geosphere_parser_error_identifies_missing_v2_parameters() -> None:
    payload = {
        "timestamps": ["2026-12-12T10:00:00+00:00", "2026-12-12T11:00:00+00:00"],
        "features": [
            {
                "properties": {
                    "parameters": {
                        "temperature_2m": {"data": [280, 281]},
                        "radiation": {"data": [100, 200]},
                    }
                }
            }
        ],
    }
    with pytest.raises(ValueError, match="requested ssrd_p50, 2t_p50") as err:
        parse_geosphere_timeseries(
            payload,
            ghi_parameter="ssrd_p50",
            temperature_parameter="2t_p50",
        )
    assert "temperature_2m" in str(err.value)
    assert "radiation" in str(err.value)


class _FakeGeoSphereResponse:
    def __init__(self, payload: dict | None = None, error: Exception | None = None):
        self.payload = payload or {}
        self.error = error
        self.status = 200
        self.headers = {"Date": "Sat, 12 Dec 2026 12:00:00 GMT"}

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    def raise_for_status(self) -> None:
        return None

    async def json(self, content_type=None):
        return self.payload


class _FakeGeoSphereSession:
    def __init__(self, payload: dict):
        self.payload = payload
        self.fail_next = False

    def get(self, url, *, params, timeout):
        assert "ensemble-v2-1h-1km" in url
        assert params["parameters"] == "ssrd_p50,2t_p50"
        assert timeout == provider_module.REQUEST_TIMEOUT_SECONDS
        if self.fail_next:
            self.fail_next = False
            return _FakeGeoSphereResponse(error=OSError("temporary network outage"))
        return _FakeGeoSphereResponse(payload=self.payload)


def test_geosphere_transient_failure_preserves_last_good_model_cache(monkeypatch) -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        payload = {
            "timestamps": [
                (now + timedelta(hours=index)).isoformat() for index in range(4)
            ],
            "features": [
                {
                    "properties": {
                        "parameters": {
                            "ssrd_p50": {"data": [0, 100, 300, 500]},
                            "2t_p50": {"data": [280, 281, 282, 283]},
                        }
                    }
                }
            ],
        }
        session = _FakeGeoSphereSession(payload)
        monkeypatch.setattr(
            provider_module, "async_get_clientsession", lambda hass: session
        )
        provider = PVForecastProvider(SimpleNamespace())
        model = GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
        first = await provider._async_geosphere_weather(
            47.2, 9.6, now.timestamp(), model
        )
        assert len(first) == 3
        stored_timestamp = provider._geosphere_updated_at[model]

        session.fail_next = True
        second = await provider._async_geosphere_weather(
            47.2, 9.6, now.timestamp() + 200 * 60, model
        )
        assert second == first
        assert provider._geosphere_updated_at[model] == stored_timestamp
        assert provider._last_error is not None
        assert "temporary network outage" in provider._last_error

        retried = await provider._async_geosphere_weather(
            47.2, 9.6, now.timestamp() + 211 * 60, model
        )
        assert retried == first
        assert provider._geosphere_updated_at[model] != stored_timestamp
        assert model not in provider._geosphere_errors

    asyncio.run(exercise())


def test_geosphere_parameter_value_wrapper_is_supported() -> None:
    payload = {
        "timestamps": [
            "2026-12-12T10:00:00+00:00",
            "2026-12-12T11:00:00+00:00",
            "2026-12-12T12:00:00+00:00",
        ],
        "features": [
            {
                "properties": {
                    "parameters": {
                        "ssrd": {"value": [[0, 250, 500]]},
                        "2t": {"value": [[280, 281, 282]]},
                    }
                }
            }
        ],
    }
    result = parse_geosphere_timeseries(payload)
    assert len(result) == 2
    assert result[0]["ghi_w_m2"] == 250



def test_reset_cache_discards_weather_from_previous_location() -> None:
    provider = PVForecastProvider(SimpleNamespace())
    model = GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
    provider._helios_points = [{"datetime": "2026-12-12T10:00:00+00:00"}]
    provider._helios_updated_at = "2026-12-12T09:00:00+00:00"
    provider._geosphere_points[model] = [{"datetime": "2026-12-12T10:00:00+00:00"}]
    provider._geosphere_attempt[model] = 123.0
    provider._geosphere_updated_at[model] = "2026-12-12T09:00:00+00:00"
    provider._geosphere_errors[model] = "previous location failed"
    provider._last_error = "old forecast error"
    provider._weather_diagnostics = {"model": model, "error": "old request"}

    provider.reset_cache()

    assert provider._helios_points == []
    assert provider._helios_updated_at is None
    assert provider._geosphere_points == {}
    assert provider._geosphere_attempt == {}
    assert provider._geosphere_updated_at == {}
    assert provider._geosphere_errors == {}
    assert provider._last_error is None
    assert provider._weather_diagnostics == {}



def test_geo_failure_exposes_structured_response_and_parameter_diagnostics(monkeypatch) -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        payload = {
            "timestamps": [
                now.isoformat(),
                (now + timedelta(hours=1)).isoformat(),
            ],
            "features": [
                {
                    "properties": {
                        "parameters": {
                            "temperature_2m": {"data": [280, 281]},
                            "radiation": {"data": [100, 200]},
                        }
                    }
                }
            ],
        }
        session = _FakeGeoSphereSession(payload)
        monkeypatch.setattr(
            provider_module, "async_get_clientsession", lambda hass: session
        )
        provider = PVForecastProvider(SimpleNamespace())
        await provider._async_geosphere_weather(
            47.69, 16.07, now.timestamp(), GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
        )
        diagnostics = provider._weather_diagnostics
        assert diagnostics["provider"] == "GeoSphere Austria"
        assert diagnostics["model"] == GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
        assert diagnostics["latitude"] == 47.69
        assert diagnostics["longitude"] == 16.07
        assert diagnostics["http_status"] == 200
        assert diagnostics["response_date"] == "Sat, 12 Dec 2026 12:00:00 GMT"
        assert diagnostics["timestamp_count"] == 2
        assert diagnostics["feature_count"] == 1
        assert diagnostics["returned_parameter_names"] == [
            "radiation",
            "temperature_2m",
        ]
        assert diagnostics["weather_point_count"] == 0
        assert "requested ssrd_p50, 2t_p50" in diagnostics["error"]
        assert provider._last_error is not None

    asyncio.run(exercise())


def test_empty_pv_conversion_has_distinct_status_and_diagnostics(monkeypatch) -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        payload = {
            "timestamps": [
                now.isoformat(),
                (now + timedelta(hours=1)).isoformat(),
            ],
            "features": [
                {
                    "properties": {
                        "parameters": {
                            "ssrd_p50": {"data": [0, 400]},
                            "2t_p50": {"data": [280, 281]},
                        }
                    }
                }
            ],
        }
        session = _FakeGeoSphereSession(payload)
        monkeypatch.setattr(
            provider_module, "async_get_clientsession", lambda hass: session
        )
        monkeypatch.setattr(
            provider_module, "forecast_pv_power", lambda *args, **kwargs: []
        )
        provider = PVForecastProvider(
            SimpleNamespace(
                config=SimpleNamespace(latitude=47.69, longitude=16.07)
            )
        )
        result = await provider.async_get_forecast(
            options={
                "pv_forecast_source": "geosphere_only",
                "geosphere_model": GEOSPHERE_MODEL_ENSEMBLE_MEDIAN,
                "latitude": 47.69,
                "longitude": 16.07,
                "pv_array_1_kwp": 8.0,
                "pv_array_2_kwp": 0.0,
            },
            now=now,
            timezone_name="Europe/Vienna",
        )
        assert result["pv_forecast_status"] == "pv_conversion_empty"
        diagnostics = result["pv_forecast_weather_diagnostics"]
        assert diagnostics["weather_point_count"] == 1
        assert diagnostics["pv_conversion_points"] == 0
        assert diagnostics["configured_array_capacities_kw"] == [8.0, 0.0]
        assert diagnostics["http_status"] == 200

    asyncio.run(exercise())


def test_dispatch_profile_reanchors_cached_pv_to_current_quarter_hour() -> None:
    provider = PVForecastProvider(SimpleNamespace())
    original_start = datetime(2026, 12, 23, 8, 0, tzinfo=UTC)
    provider._last_pv_points = [
        {
            "datetime": (original_start + timedelta(minutes=15 * index)).isoformat(),
            "watts": 1200,
        }
        for index in range(160)
    ]

    current_time = original_start + timedelta(minutes=5)
    profile = provider.dispatch_profile(now=current_time, slots=120)

    assert len(profile) == 120
    assert profile[0]["datetime"] == datetime(
        2026, 12, 23, 8, 15, tzinfo=UTC
    ).isoformat()
    assert profile[0]["watts"] == 1200
