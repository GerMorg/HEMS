"""PV forecast source adapters for Helios Forecast and GeoSphere Austria."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from math import ceil, isfinite
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    GEOSPHERE_MODEL_DETERMINISTIC,
    GEOSPHERE_MODEL_ENSEMBLE_MEDIAN,
)
from .hem_core.forecast_metrics import build_pv_verification_snapshots
from .hem_core.solar import forecast_pv_power

_LOGGER = logging.getLogger(__name__)

GEOSPHERE_TIMESERIES_BASE_URL = (
    "https://dataset.api.hub.geosphere.at/v1/timeseries/forecast"
)
GEOSPHERE_REFRESH_SECONDS = 150 * 60
GEOSPHERE_MAX_STALE_SECONDS = 9 * 60 * 60
GEOSPHERE_COVERAGE = {"latitude": (43.0, 51.5), "longitude": (5.03, 22.57)}
HELIOS_REFRESH_SECONDS = 15 * 60
REQUEST_TIMEOUT_SECONDS = 25


def _as_datetime(value: Any) -> datetime | None:
    """Parse an API timestamp while requiring a timezone-aware result."""
    if isinstance(value, datetime):
        return value if value.tzinfo else None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), UTC)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _parameter_values(parameters: dict[str, Any], name: str) -> list[Any]:
    """Support the GeoSphere time-series response's parameter data wrappers."""
    raw = parameters.get(name)
    if isinstance(raw, dict):
        raw = raw.get("data", raw.get("values", raw.get("value")))
    if isinstance(raw, list) and len(raw) == 1 and isinstance(raw[0], list):
        raw = raw[0]
    return raw if isinstance(raw, list) else []


def parse_geosphere_timeseries(
    payload: dict[str, Any],
    *,
    ghi_parameter: str = "ssrd",
    temperature_parameter: str = "2t",
) -> list[dict[str, Any]]:
    """Extract interval-mean radiation and instantaneous air temperature for a GeoSphere model."""
    timestamps = payload.get("timestamps")
    features = payload.get("features")
    if not isinstance(timestamps, list) or not isinstance(features, list) or not features:
        raise ValueError("GeoSphere response is missing timestamps or time-series features")

    feature = features[0]
    properties = feature.get("properties", {}) if isinstance(feature, dict) else {}
    parameters = properties.get("parameters", {}) if isinstance(properties, dict) else {}
    if not isinstance(parameters, dict):
        raise ValueError("GeoSphere response does not contain a parameters object")

    ghi_values = _parameter_values(parameters, ghi_parameter)
    temperature_values = _parameter_values(parameters, temperature_parameter)
    if len(ghi_values) < 2 or not temperature_values:
        available = ", ".join(sorted(parameters)) or "none"
        raise ValueError(
            "GeoSphere response is missing usable solar-radiation/temperature arrays "
            f"(requested {ghi_parameter}, {temperature_parameter}; "
            f"available: {available}; timestamps={len(timestamps)}, "
            f"radiation={len(ghi_values)}, temperature={len(temperature_values)}). "
            "Check the selected C-LAEF v2 dataset and its parameter metadata."
        )

    result: list[dict[str, Any]] = []
    # GeoSphere v2 ssrd is the mean over the interval ENDING at its timestamp.
    # Shift that interval value one step forward so it belongs to the hour
    # beginning at timestamps[index], as required by the PV energy integrator.
    # 2t is an instantaneous value and remains at its own timestamp.
    for index, timestamp_raw in enumerate(timestamps[:-1]):
        if index + 1 >= len(ghi_values) or index >= len(temperature_values):
            break
        timestamp = _as_datetime(timestamp_raw)
        if timestamp is None:
            continue
        try:
            ghi = float(ghi_values[index + 1])
            temperature = float(temperature_values[index])
        except (TypeError, ValueError):
            continue
        if not (0 <= ghi <= 1500 and -100 <= temperature <= 350):
            continue
        if temperature > 100:
            temperature -= 273.15
        result.append(
            {
                "timestamp": timestamp,
                "ghi_w_m2": ghi,
                "temperature_c": temperature,
            }
        )
    if not result:
        raise ValueError(
            "GeoSphere returned no valid radiation/temperature samples after unit and "
            f"range checks (timestamps={len(timestamps)}, radiation={len(ghi_values)}, "
            f"temperature={len(temperature_values)})."
        )
    return result


def _normalize_helios_forecast(response: Any) -> list[dict[str, Any]]:
    """Normalize Helios service response buckets without inventing missing bands."""
    if not isinstance(response, dict):
        return []
    raw = response.get("forecast")
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        timestamp = _as_datetime(row.get("datetime"))
        try:
            watts = float(row.get("watts"))
        except (TypeError, ValueError):
            continue
        if timestamp is None or not 0 <= watts <= 100_000:
            continue
        point: dict[str, Any] = {
            "datetime": timestamp.isoformat(),
            "watts": watts,
            "model": "Helios Forecast",
        }
        try:
            p10 = float(row["p10"]) if row.get("p10") is not None else None
            p90 = float(row["p90"]) if row.get("p90") is not None else None
        except (TypeError, ValueError):
            p10 = p90 = None
        if (
            p10 is not None
            and p90 is not None
            and 0 <= p10 <= watts <= p90 <= 100_000
        ):
            point["p10"] = p10
            point["p90"] = p90
        result.append(point)
    return sorted(result, key=lambda item: item["datetime"])


def _build_quarter_hour_profile(
    points: list[dict[str, Any]],
    *,
    now: datetime,
    slots: int = 96,
) -> list[dict[str, Any]]:
    """Expand native forecast intervals into an aligned quarter-hour PV profile."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    start_epoch = int(now.timestamp() // 900) * 900 + 900
    parsed: list[
        tuple[datetime, datetime, float, float | None, float | None]
    ] = []
    for point in points:
        timestamp = _as_datetime(point.get("datetime"))
        try:
            power = float(point.get("watts"))
            p10 = float(point["p10"]) if point.get("p10") is not None else None
            p90 = float(point["p90"]) if point.get("p90") is not None else None
        except (TypeError, ValueError, OverflowError):
            continue
        if timestamp is None or not isfinite(power) or not 0 <= power <= 100_000:
            continue
        if p10 is not None and not 0 <= p10 <= power:
            p10 = None
        if p90 is not None and not power <= p90 <= 100_000:
            p90 = None
        interval_hours = 0.25 if point.get("model") == "Helios Forecast" else 1.0
        parsed.append(
            (timestamp, timestamp + timedelta(hours=interval_hours), power, p10, p90)
        )

    profile: list[dict[str, Any]] = []
    for index in range(slots):
        timestamp = datetime.fromtimestamp(start_epoch + index * 900, UTC)
        point = next(
            (
                (watts, p10, p90)
                for start, end, watts, p10, p90 in parsed
                if start <= timestamp < end
            ),
            None,
        )
        power, p10, p90 = point if point is not None else (None, None, None)
        profile_point: dict[str, Any] = {
            "datetime": timestamp.isoformat(),
            "watts": round(power, 1) if power is not None else None,
        }
        if p10 is not None:
            profile_point["p10"] = round(p10, 1)
        if p90 is not None:
            profile_point["p90"] = round(p90, 1)
        profile.append(profile_point)
    return profile


def _integrate_forecast(
    points: list[dict[str, Any]],
    *,
    now: datetime,
    timezone_name: str,
) -> dict[str, Any]:
    """Integrate remaining-day energy and publish totals only with adequate coverage."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        zone = ZoneInfo("UTC")

    local_now = now.astimezone(zone)
    today = local_now.date()
    tomorrow = today + timedelta(days=1)
    daily_energy = {today: 0.0, tomorrow: 0.0}
    daily_p10 = {today: 0.0, tomorrow: 0.0}
    daily_p90 = {today: 0.0, tomorrow: 0.0}
    daily_band_complete = {today: True, tomorrow: True}
    daily_timestamps: dict[Any, set[datetime]] = {today: set(), tomorrow: set()}
    daily_interval_hours: dict[Any, float | None] = {today: None, tomorrow: None}
    next_hour_energy_wh = 0.0
    next_hour_coverage_hours = 0.0

    for point in points:
        timestamp = _as_datetime(point.get("datetime"))
        if timestamp is None:
            continue
        date_key = timestamp.astimezone(zone).date()
        if date_key not in daily_energy:
            continue
        interval_hours = 0.25 if point.get("model") == "Helios Forecast" else 1.0
        interval_end = timestamp + timedelta(hours=interval_hours)
        effective_start = max(timestamp, now) if date_key == today else timestamp
        effective_hours = max(
            0.0, (interval_end - effective_start).total_seconds() / 3600
        )
        if effective_hours <= 0:
            continue

        power = float(point["watts"])
        daily_energy[date_key] += power * effective_hours / 1000
        daily_timestamps[date_key].add(timestamp)
        daily_interval_hours[date_key] = interval_hours

        p10 = point.get("p10")
        p90 = point.get("p90")
        if p10 is None or p90 is None:
            daily_band_complete[date_key] = False
        else:
            daily_p10[date_key] += float(p10) * effective_hours / 1000
            daily_p90[date_key] += float(p90) * effective_hours / 1000

        overlap_start = max(timestamp, now)
        overlap_end = min(interval_end, now + timedelta(hours=1))
        overlap_hours = max(
            0.0, (overlap_end - overlap_start).total_seconds() / 3600
        )
        if overlap_hours:
            next_hour_energy_wh += power * overlap_hours
            next_hour_coverage_hours += overlap_hours

    def coverage_pct(day, day_date) -> float:
        interval_hours = daily_interval_hours[day]
        count = len(daily_timestamps[day])
        if interval_hours is None or count == 0:
            return 0.0
        day_start = datetime.combine(day_date, time.min, tzinfo=zone)
        day_end = datetime.combine(day_date + timedelta(days=1), time.min, tzinfo=zone)
        forecast_start = max(day_start, local_now) if day == today else day_start
        remaining_hours = max(
            0.0,
            (
                day_end.astimezone(UTC) - forecast_start.astimezone(UTC)
            ).total_seconds() / 3600,
        )
        expected = max(1, ceil(remaining_hours / interval_hours))
        return min(100.0, 100.0 * count / expected)

    today_coverage = coverage_pct(today, today)
    tomorrow_coverage = coverage_pct(tomorrow, tomorrow)
    today_complete = today_coverage >= 90.0
    tomorrow_complete = tomorrow_coverage >= 90.0
    today_has_band = daily_band_complete[today] and today_complete
    tomorrow_has_band = daily_band_complete[tomorrow] and tomorrow_complete
    return {
        "pv_forecast_today_kwh": round(daily_energy[today], 3) if today_complete else None,
        "pv_forecast_tomorrow_kwh": (
            round(daily_energy[tomorrow], 3) if tomorrow_complete else None
        ),
        "pv_forecast_today_coverage_pct": round(today_coverage, 1),
        "pv_forecast_tomorrow_coverage_pct": round(tomorrow_coverage, 1),
        "pv_forecast_today_p10_kwh": (
            round(daily_p10[today], 3) if today_has_band else None
        ),
        "pv_forecast_today_p90_kwh": (
            round(daily_p90[today], 3) if today_has_band else None
        ),
        "pv_forecast_tomorrow_p10_kwh": (
            round(daily_p10[tomorrow], 3) if tomorrow_has_band else None
        ),
        "pv_forecast_tomorrow_p90_kwh": (
            round(daily_p90[tomorrow], 3) if tomorrow_has_band else None
        ),
        "pv_forecast_next_hour_w": (
            round(next_hour_energy_wh / next_hour_coverage_hours, 1)
            if next_hour_coverage_hours >= 0.75
            else None
        ),
        "pv_forecast_next_hour_coverage_pct": round(
            min(100.0, next_hour_coverage_hours * 100), 1
        ),
        "pv_forecast_points": len(points),
        "pv_forecast_has_confidence_band": today_has_band or tomorrow_has_band,
    }


class PVForecastProvider:
    """Use Helios when available, otherwise calculate PV output from GeoSphere."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._helios_points: list[dict[str, Any]] = []
        self._helios_attempt = 0.0
        self._helios_updated_at: str | None = None
        self._geosphere_points: dict[str, list[dict[str, Any]]] = {}
        self._geosphere_attempt: dict[str, float] = {}
        self._geosphere_updated_at: dict[str, str] = {}
        self._geosphere_errors: dict[str, str] = {}
        self._last_status = "not_requested"
        self._last_error: str | None = None
        self._weather_diagnostics: dict[str, Any] = {}
        self._last_pv_points: list[dict[str, Any]] = []

    def reset_cache(self) -> None:
        """Invalidate source caches after options change, including location changes."""
        self._helios_points = []
        self._helios_attempt = 0.0
        self._helios_updated_at = None
        self._geosphere_points.clear()
        self._geosphere_attempt.clear()
        self._geosphere_updated_at.clear()
        self._geosphere_errors.clear()
        self._last_status = "not_requested"
        self._last_error = None
        self._weather_diagnostics = {}
        self._last_pv_points = []

    def dispatch_profile(
        self, *, now: datetime, slots: int = 120
    ) -> list[dict[str, Any]]:
        """Re-anchor cached PV points to the same rolling horizon as load forecasts."""
        return _build_quarter_hour_profile(
            self._last_pv_points, now=now, slots=slots
        )

    async def _async_helios(self, now_ts: float) -> list[dict[str, Any]]:
        if now_ts - self._helios_attempt < HELIOS_REFRESH_SECONDS:
            return self._helios_points
        self._helios_attempt = now_ts
        if not self.hass.services.has_service("helios_forecast", "get_forecast"):
            self._last_error = "Helios Forecast service is not loaded."
            self._helios_points = []
            self._helios_updated_at = None
            return []

        entries = self.hass.config_entries.async_entries("helios_forecast")
        if len(entries) > 1:
            self._last_error = (
                "Multiple Helios Forecast entries are configured; select one installation "
                "before HEMS can request a unique forecast."
            )
            self._helios_points = []
            self._helios_updated_at = None
            return []
        service_data: dict[str, Any] = {}
        if len(entries) == 1:
            service_data["config_entry_id"] = entries[0].entry_id
        try:
            response = await self.hass.services.async_call(
                "helios_forecast",
                "get_forecast",
                service_data,
                blocking=True,
                return_response=True,
            )
            self._helios_points = _normalize_helios_forecast(response)
            self._last_error = (
                None if self._helios_points else "Helios returned no forecast points."
            )
            self._helios_updated_at = (
                datetime.fromtimestamp(now_ts, UTC).isoformat()
                if self._helios_points
                else None
            )
        except (TimeoutError, ValueError, RuntimeError) as err:
            _LOGGER.warning("Unable to read Helios Forecast: %s", err)
            self._last_error = f"Helios service failed: {err}"
            self._helios_points = []
            self._helios_updated_at = None
        except Exception as err:  # noqa: BLE001 - custom integrations may return varied errors
            _LOGGER.warning("Helios Forecast request failed: %s", err)
            self._last_error = f"Helios service failed: {err}"
            self._helios_points = []
            self._helios_updated_at = None
        return self._helios_points

    async def _async_geosphere_weather(
        self,
        latitude: float,
        longitude: float,
        now_ts: float,
        model: str,
    ) -> list[dict[str, Any]]:
        """Request one GeoSphere model and keep an independent cache per model."""
        if model == GEOSPHERE_MODEL_ENSEMBLE_MEDIAN:
            ghi_parameter = "ssrd_p50"
            temperature_parameter = "2t_p50"
        elif model == GEOSPHERE_MODEL_DETERMINISTIC:
            ghi_parameter = "ssrd"
            temperature_parameter = "2t"
        else:
            raise ValueError(f"Unsupported GeoSphere model: {model}")

        cached_points = self._geosphere_points.get(model, [])
        last_attempt = self._geosphere_attempt.get(model, 0.0)
        retry_after = (
            10 * 60
            if not cached_points or model in self._geosphere_errors
            else GEOSPHERE_REFRESH_SECONDS
        )
        if now_ts - last_attempt < retry_after:
            if self._weather_diagnostics.get("model") == model:
                self._weather_diagnostics["request_skipped_by_refresh_interval"] = True
                self._weather_diagnostics["cached_point_count"] = len(cached_points)
            return cached_points
        self._geosphere_attempt[model] = now_ts

        session = async_get_clientsession(self.hass)
        params = {
            "parameters": f"{ghi_parameter},{temperature_parameter}",
            "lat_lon": f"{latitude:.5f},{longitude:.5f}",
            "forecast_offset": "0",
            "output_format": "geojson",
        }
        url = f"{GEOSPHERE_TIMESERIES_BASE_URL}/{model}"
        diagnostics: dict[str, Any] = {
            "provider": "GeoSphere Austria",
            "model": model,
            "endpoint": url,
            "latitude": round(latitude, 5),
            "longitude": round(longitude, 5),
            "requested_parameters": [ghi_parameter, temperature_parameter],
            "requested_at": datetime.fromtimestamp(now_ts, UTC).isoformat(),
            "http_status": None,
            "response_date": None,
            "timestamp_count": 0,
            "feature_count": 0,
            "returned_parameter_names": [],
            "weather_point_count": 0,
            "first_weather_timestamp": None,
            "last_weather_timestamp": None,
            "cached_point_count": len(cached_points),
            "last_successful_retrieved_at": self._geosphere_updated_at.get(model),
            "error": None,
        }
        self._weather_diagnostics = diagnostics
        try:
            async with session.get(
                url,
                params=params,
                timeout=REQUEST_TIMEOUT_SECONDS,
            ) as response:
                diagnostics["http_status"] = getattr(response, "status", None)
                headers = getattr(response, "headers", {})
                try:
                    diagnostics["response_date"] = headers.get("Date")
                except AttributeError:
                    diagnostics["response_date"] = None
                response.raise_for_status()
                payload = await response.json(content_type=None)

            timestamps = payload.get("timestamps") if isinstance(payload, dict) else None
            features = payload.get("features") if isinstance(payload, dict) else None
            diagnostics["timestamp_count"] = (
                len(timestamps) if isinstance(timestamps, list) else 0
            )
            diagnostics["feature_count"] = (
                len(features) if isinstance(features, list) else 0
            )
            parameters: dict[str, Any] = {}
            if isinstance(features, list) and features:
                feature = features[0]
                properties = (
                    feature.get("properties", {}) if isinstance(feature, dict) else {}
                )
                raw_parameters = (
                    properties.get("parameters", {})
                    if isinstance(properties, dict)
                    else {}
                )
                if isinstance(raw_parameters, dict):
                    parameters = raw_parameters
            diagnostics["returned_parameter_names"] = sorted(parameters)
            points = parse_geosphere_timeseries(
                payload,
                ghi_parameter=ghi_parameter,
                temperature_parameter=temperature_parameter,
            )
            for point in points:
                point["weather_model"] = model
            diagnostics["weather_point_count"] = len(points)
            diagnostics["cached_point_count"] = len(points)
            if points:
                diagnostics["first_weather_timestamp"] = points[0]["timestamp"].isoformat()
                diagnostics["last_weather_timestamp"] = points[-1]["timestamp"].isoformat()
            self._geosphere_points[model] = points
            self._geosphere_updated_at[model] = datetime.now(UTC).isoformat()
            diagnostics["last_successful_retrieved_at"] = self._geosphere_updated_at[model]
            self._geosphere_errors.pop(model, None)
            self._last_error = None
        except (TimeoutError, ValueError, OSError) as err:
            _LOGGER.warning("GeoSphere forecast %s unavailable: %s", model, err)
            self._last_error = f"GeoSphere request failed ({model}): {err}"
            diagnostics["error"] = str(err)[:500]
            self._geosphere_errors[model] = self._last_error
            # Keep the last good data for bounded stale-cache fallback. A failed
            # refresh must not erase a usable forecast from the previous model run.
        except Exception as err:  # noqa: BLE001 - aiohttp and provider errors vary
            _LOGGER.warning("GeoSphere forecast %s request failed: %s", model, err)
            self._last_error = f"GeoSphere request failed ({model}): {err}"
            diagnostics["error"] = str(err)[:500]
            self._geosphere_errors[model] = self._last_error
            # Preserve the last successful response; the caller checks its age.
        return self._geosphere_points.get(model, [])

    async def async_get_forecast(
        self,
        *,
        options: dict[str, Any],
        now: datetime,
        timezone_name: str,
    ) -> dict[str, Any]:
        """Get cached or refreshed PV forecast with clear source provenance."""
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        now_ts = now.timestamp()
        source_choice = options.get("pv_forecast_source", "auto")

        helios_error: str | None = None
        if source_choice != "geosphere_only":
            points = await self._async_helios(now_ts)
            if points:
                self._last_pv_points = points
                details = _integrate_forecast(
                    points, now=now, timezone_name=timezone_name
                )
                self._last_status = "helios_ready"
                self._weather_diagnostics = {
                    "provider": "Helios Forecast",
                    "model": "local Home Assistant service",
                    "weather_point_count": len(points),
                    "error": None,
                }
                issued_at = _as_datetime(self._helios_updated_at) or now
                return {
                    **details,
                    "pv_forecast_source": "helios_forecast",
                    "pv_forecast_status": self._last_status,
                    "pv_forecast_attribution": "Helios Forecast (local integration)",
                    "pv_forecast_error": None,
                    "pv_forecast_retrieved_at": self._helios_updated_at,
                    "pv_forecast_profile_24h": _build_quarter_hour_profile(
                        points, now=now
                    ),
                    "pv_forecast_dispatch_profile": _build_quarter_hour_profile(
                        points, now=now, slots=120
                    ),
                    "pv_forecast_verification_points": build_pv_verification_snapshots(
                        points,
                        issued_at=issued_at,
                        source="helios_forecast",
                    ),
                }
            helios_error = self._last_error or "Helios Forecast returned no usable points."
            if source_choice == "helios_only":
                self._last_status = "helios_unavailable"
                return self._empty_result()
            # Do not let an optional Helios failure masquerade as a GeoSphere error.
            self._last_error = None

        arrays = [
            {
                "capacity_kw": float(options.get("pv_array_1_kwp", 0.0) or 0.0),
                "tilt_deg": float(options.get("pv_array_1_tilt_deg", 30.0) or 30.0),
                "azimuth_deg": float(options.get("pv_array_1_azimuth_deg", 180.0) or 180.0),
            },
            {
                "capacity_kw": float(options.get("pv_array_2_kwp", 0.0) or 0.0),
                "tilt_deg": float(options.get("pv_array_2_tilt_deg", 30.0) or 30.0),
                "azimuth_deg": float(options.get("pv_array_2_azimuth_deg", 180.0) or 180.0),
            },
        ]
        if not any(item["capacity_kw"] > 0 for item in arrays):
            self._last_status = "pv_geometry_missing"
            return self._empty_result()

        try:
            latitude = float(options.get("latitude", self.hass.config.latitude))
            longitude = float(options.get("longitude", self.hass.config.longitude))
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError("Latitude/longitude outside valid WGS84 bounds.")
        except (TypeError, ValueError) as err:
            self._last_status = "location_not_configured"
            self._last_error = str(err)
            return self._empty_result()

        coverage_lat = GEOSPHERE_COVERAGE["latitude"]
        coverage_lon = GEOSPHERE_COVERAGE["longitude"]
        if not (coverage_lat[0] <= latitude <= coverage_lat[1]) or not (
            coverage_lon[0] <= longitude <= coverage_lon[1]
        ):
            self._last_status = "location_outside_geosphere_coverage"
            self._last_error = (
                "The configured PV location is outside the published C-LAEF AlpeAdria "
                f"coverage (latitude {coverage_lat[0]}..{coverage_lat[1]}, "
                f"longitude {coverage_lon[0]}..{coverage_lon[1]})."
            )
            return self._empty_result()

        geosphere_model = options.get(
            "geosphere_model", GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
        )
        if geosphere_model not in {
            GEOSPHERE_MODEL_ENSEMBLE_MEDIAN,
            GEOSPHERE_MODEL_DETERMINISTIC,
        }:
            geosphere_model = GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
            self._last_error = "Unknown GeoSphere model option; using ensemble median."

        ensemble_error: str | None = None
        requested_model = geosphere_model
        weather = await self._async_geosphere_weather(
            latitude, longitude, now_ts, geosphere_model
        )
        first_model_diagnostics = dict(self._weather_diagnostics)
        retrieved_at = _as_datetime(self._geosphere_updated_at.get(geosphere_model))
        weather_age_seconds = (
            max(0.0, now_ts - retrieved_at.timestamp())
            if retrieved_at is not None
            else None
        )
        ensemble_unusable = (
            not weather
            or weather_age_seconds is None
            or weather_age_seconds > GEOSPHERE_MAX_STALE_SECONDS
        )
        if (
            ensemble_unusable
            and geosphere_model == GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
        ):
            ensemble_error = self._last_error or (
                "GeoSphere ensemble median was empty, untimestamped or older than "
                f"{GEOSPHERE_MAX_STALE_SECONDS / 3600:.0f} hours."
            )
            geosphere_model = GEOSPHERE_MODEL_DETERMINISTIC
            weather = await self._async_geosphere_weather(
                latitude, longitude, now_ts, geosphere_model
            )
            fallback_diagnostics = dict(self._weather_diagnostics)
            self._weather_diagnostics = {
                **fallback_diagnostics,
                "requested_model": requested_model,
                "fallback_from_model": requested_model,
                "fallback_reason": ensemble_error,
                "model_attempts": [first_model_diagnostics, fallback_diagnostics],
            }
            retrieved_at = _as_datetime(self._geosphere_updated_at.get(geosphere_model))
            weather_age_seconds = (
                max(0.0, now_ts - retrieved_at.timestamp())
                if retrieved_at is not None
                else None
            )
            if weather:
                self._last_error = (
                    "Ensemble median unavailable; deterministic C-LAEF was used. "
                    f"Original ensemble issue: {ensemble_error}"
                )

        if "model_attempts" not in self._weather_diagnostics:
            self._weather_diagnostics["model_attempts"] = [
                dict(self._weather_diagnostics)
            ]

        if not weather:
            self._weather_diagnostics["cache_age_seconds"] = weather_age_seconds
            self._weather_diagnostics["used_stale_cache"] = False
            self._last_status = "weather_data_unavailable"
            deterministic_error = self._last_error or (
                f"GeoSphere returned no weather records for model {geosphere_model}."
            )
            self._last_error = (
                f"{deterministic_error} "
                f"Ensemble issue: {ensemble_error}"
                if ensemble_error
                else deterministic_error
            )
            return self._empty_result()
        if weather_age_seconds is None:
            self._weather_diagnostics["cache_age_seconds"] = None
            self._weather_diagnostics["used_stale_cache"] = False
            self._last_status = "weather_data_unavailable"
            self._last_error = (
                "GeoSphere weather records have no successful retrieval timestamp."
            )
            return self._empty_result()
        if weather_age_seconds > GEOSPHERE_MAX_STALE_SECONDS:
            self._weather_diagnostics["cache_age_seconds"] = weather_age_seconds
            self._weather_diagnostics["used_stale_cache"] = True
            self._weather_diagnostics["maximum_cache_age_seconds"] = (
                GEOSPHERE_MAX_STALE_SECONDS
            )
            self._last_status = "weather_data_unavailable"
            self._last_error = (
                f"GeoSphere weather cache is too old ({weather_age_seconds / 3600:.1f} h); "
                f"maximum permitted age is {GEOSPHERE_MAX_STALE_SECONDS / 3600:.0f} h."
            )
            return self._empty_result()

        used_stale_cache = weather_age_seconds > GEOSPHERE_REFRESH_SECONDS
        self._weather_diagnostics["cache_age_seconds"] = round(weather_age_seconds)
        self._weather_diagnostics["used_stale_cache"] = used_stale_cache
        self._weather_diagnostics["maximum_cache_age_seconds"] = (
            GEOSPHERE_MAX_STALE_SECONDS
        )
        self._weather_diagnostics["configured_array_capacities_kw"] = [
            item["capacity_kw"] for item in arrays
        ]
        if helios_error and self._last_error is None:
            self._last_error = (
                "Helios Forecast was unavailable; GeoSphere fallback is active. "
                f"Helios detail: {helios_error}"
            )
        pv_points = forecast_pv_power(
            weather,
            latitude=latitude,
            longitude=longitude,
            arrays=arrays,
            system_losses_pct=float(options.get("pv_system_losses_pct", 14.0)),
            temperature_coefficient_pct_per_c=float(
                options.get("pv_temperature_coefficient_pct_per_c", -0.35)
            ),
            inverter_max_ac_kw=float(options.get("pv_inverter_max_ac_kw", 0.0) or 0.0),
            noct_c=float(options.get("pv_noct_c", 45.0)),
            albedo=float(options.get("pv_ground_albedo", 0.20)),
        )
        if not pv_points:
            self._last_status = "pv_conversion_empty"
            self._weather_diagnostics["pv_conversion_points"] = 0
            self._last_error = (
                f"GeoSphere returned {len(weather)} usable weather rows, but the PV "
                "physics model produced no output. Check radiation/temperature values, "
                "timestamps, solar position and configured PV array geometry."
            )
            return self._empty_result()
        self._weather_diagnostics["pv_conversion_points"] = len(pv_points)

        source_suffix = (
            "ensemble_p50"
            if geosphere_model == GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
            else "deterministic"
        )
        source_name = f"geosphere_claef_{source_suffix}_physics"
        self._last_pv_points = pv_points
        for point in pv_points:
            point["model"] = source_name
        details = _integrate_forecast(pv_points, now=now, timezone_name=timezone_name)
        self._last_status = (
            f"geosphere_{source_suffix}_stale_cache"
            if used_stale_cache
            else f"geosphere_{source_suffix}_fallback"
        )
        if used_stale_cache and self._last_error is None:
            self._last_error = (
                f"Using cached GeoSphere data ({weather_age_seconds / 60:.0f} minutes old)."
            )
        issued_at = retrieved_at or now
        return {
            **details,
            "pv_forecast_source": source_name,
            "pv_forecast_status": self._last_status,
            "pv_forecast_attribution": (
                "Weather data: GeoSphere Austria, C-LAEF AlpeAdria, CC BY 4.0"
            ),
            "pv_forecast_error": self._last_error,
            "pv_forecast_weather_diagnostics": dict(self._weather_diagnostics),
            "pv_forecast_retrieved_at": self._geosphere_updated_at.get(geosphere_model),
            "pv_forecast_profile_24h": _build_quarter_hour_profile(
                pv_points, now=now
            ),
            "pv_forecast_dispatch_profile": _build_quarter_hour_profile(
                pv_points, now=now, slots=120
            ),
            "pv_forecast_verification_points": build_pv_verification_snapshots(
                pv_points,
                issued_at=issued_at,
                source=source_name,
            ),
        }

    def unavailable_result(self, error: Exception | str) -> dict[str, Any]:
        """Build a safe unavailable result after an unexpected provider error."""
        self._last_status = "provider_error"
        self._last_error = str(error)[:500]
        self._weather_diagnostics = {
            "provider": "GeoSphere / Helios",
            "error": self._last_error,
        }
        return self._empty_result()

    def _empty_result(self) -> dict[str, Any]:
        """Return a visibly unavailable result rather than synthetic forecast values."""
        return {
            "pv_forecast_today_kwh": None,
            "pv_forecast_tomorrow_kwh": None,
            "pv_forecast_today_coverage_pct": 0.0,
            "pv_forecast_tomorrow_coverage_pct": 0.0,
            "pv_forecast_today_p10_kwh": None,
            "pv_forecast_today_p90_kwh": None,
            "pv_forecast_tomorrow_p10_kwh": None,
            "pv_forecast_tomorrow_p90_kwh": None,
            "pv_forecast_next_hour_w": None,
            "pv_forecast_next_hour_coverage_pct": 0.0,
            "pv_forecast_points": 0,
            "pv_forecast_has_confidence_band": False,
            "pv_forecast_source": "unavailable",
            "pv_forecast_status": self._last_status,
            "pv_forecast_attribution": None,
            "pv_forecast_error": self._last_error,
            "pv_forecast_weather_diagnostics": dict(self._weather_diagnostics),
            "pv_forecast_retrieved_at": None,
            "pv_forecast_profile_24h": [],
            "pv_forecast_dispatch_profile": [],
            "pv_forecast_verification_points": [],
        }
