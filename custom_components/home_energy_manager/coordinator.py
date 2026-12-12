"""Home Assistant state collector and coordinator."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .hem_core.energy import (
    import_power_w,
    monthly_peak_kw,
    shadow_peak_recommendation,
    to_percent,
    to_watts,
)
from .hem_core.learning import predict_hourly_load

from .const import (
    CONF_GRID_LIMIT_KW,
    CONF_GRID_POWER_SIGN,
    CONF_MODE,
    CONF_SAFETY_MARGIN_PCT,
    DEFAULTS,
    DOMAIN,
    ENTITY_ROLES,
    GRID_SIGN_NEGATIVE_IMPORT,
    LEARNING_SAMPLE_SECONDS,
    MODE_SHADOW,
    ROLE_BATTERY_POWER,
    ROLE_BATTERY_SOC,
    ROLE_EV_CHARGING_POWER,
    ROLE_EV_SOC,
    ROLE_GRID_POWER,
    ROLE_HOUSE_LOAD_POWER,
    ROLE_PV_FORECAST_TODAY,
    ROLE_PV_FORECAST_TOMORROW,
    ROLE_PV_POWER,
    UPDATE_INTERVAL_SECONDS,
)
from .discovery import discover_entities
from .history import EnergyHistory

_LOGGER = logging.getLogger(__name__)


def _numeric_state(hass: HomeAssistant, entity_id: str | None) -> tuple[float | None, str | None]:
    """Read a numeric HA state without treating unavailable values as zero."""
    if not entity_id:
        return None, None
    state = hass.states.get(entity_id)
    if state is None or state.state in {"unknown", "unavailable", "none", ""}:
        return None, None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None, None
    return value, state.attributes.get("unit_of_measurement")


class HEMSCoordinator(DataUpdateCoordinator[dict]):
    """Collect all mapped HEMS inputs in one coordinated update."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        self.entry = entry
        self.options = dict(entry.options)
        self.history = EnergyHistory(hass, entry.entry_id)
        self.discovered: dict[str, str] = {}
        self.entity_map: dict[str, str | None] = {}
        self._last_learning_sample = 0.0

    async def async_initialize(self) -> None:
        """Load history and resolve entities before the first coordinator update."""
        await self.history.async_load()
        self.refresh_entity_map()

    def refresh_entity_map(self) -> None:
        """Re-run discovery while preserving explicit user-selected entities."""
        self.discovered = discover_entities(self.hass)
        self.entity_map = {
            role: self.options.get(f"{role}_entity") or self.discovered.get(role)
            for role in ENTITY_ROLES
        }

    def update_options(self, options: dict) -> None:
        """Apply changed options without restarting the integration."""
        self.options = dict(options)
        self.refresh_entity_map()

    async def _async_update_data(self) -> dict:
        now = datetime.now(UTC)
        raw: dict[str, float | None] = {}
        units: dict[str, str | None] = {}
        for role, entity_id in self.entity_map.items():
            value, unit = _numeric_state(self.hass, entity_id)
            raw[role] = value
            units[role] = unit

        normalized: dict[str, float | None] = {}
        for role in (
            ROLE_GRID_POWER,
            ROLE_PV_POWER,
            ROLE_HOUSE_LOAD_POWER,
            ROLE_BATTERY_POWER,
            ROLE_EV_CHARGING_POWER,
        ):
            normalized[role] = to_watts(raw[role], units[role])

        sign = (
            -1
            if self.options.get(CONF_GRID_POWER_SIGN) == GRID_SIGN_NEGATIVE_IMPORT
            else 1
        )
        grid_import_w = import_power_w(normalized[ROLE_GRID_POWER], sign)
        battery_soc = to_percent(raw[ROLE_BATTERY_SOC], units[ROLE_BATTERY_SOC])
        ev_soc = to_percent(raw[ROLE_EV_SOC], units[ROLE_EV_SOC])

        if grid_import_w is not None:
            self.history.record_grid_sample(now, grid_import_w)

        if now.timestamp() - self._last_learning_sample >= LEARNING_SAMPLE_SECONDS:
            self.history.add_learning_sample(
                {
                    "timestamp": now.isoformat(),
                    "house_load_w": normalized[ROLE_HOUSE_LOAD_POWER],
                    "pv_power_w": normalized[ROLE_PV_POWER],
                    "ev_charging_power_w": normalized[ROLE_EV_CHARGING_POWER],
                    "battery_soc_pct": battery_soc,
                }
            )
            self._last_learning_sample = now.timestamp()

        await self.history.async_save()

        timezone_name = self.hass.config.time_zone or "UTC"
        try:
            zone = ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, TypeError):
            zone = ZoneInfo("UTC")
        month_key = now.astimezone(zone).strftime("%Y-%m")
        intervals_for_month = []
        for interval in self.history.intervals:
            try:
                local_month = datetime.fromisoformat(interval["timestamp"]).astimezone(zone)
            except (KeyError, TypeError, ValueError):
                continue
            if local_month.strftime("%Y-%m") == month_key:
                intervals_for_month.append({**interval, "month_key": month_key})
        peak = monthly_peak_kw(intervals_for_month, month_key)

        forecasts = predict_hourly_load(
            self.history.samples,
            now,
            hours=24,
            timezone_name=timezone_name,
        )
        next_hour = forecasts[0]["power_w"] if forecasts else None

        grid_limit = float(
            self.options.get(CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW])
        )
        margin = float(
            self.options.get(CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT])
        )
        mode = self.options.get(CONF_MODE, DEFAULTS[CONF_MODE])
        recommendation = (
            shadow_peak_recommendation(
                grid_import_power_w=grid_import_w,
                ev_charging_power_w=normalized[ROLE_EV_CHARGING_POWER],
                grid_limit_kw=grid_limit,
                safety_margin_pct=margin,
                battery_soc_pct=battery_soc,
            )
            if mode == MODE_SHADOW
            else {
                "action": "monitor_only",
                "reason": "Switch to Shadow mode to calculate non-binding recommendations.",
                "headroom_kw": None,
            }
        )

        available = {}
        for role, entity_id in self.entity_map.items():
            state = self.hass.states.get(entity_id) if entity_id else None
            available[role] = bool(
                state and state.state not in {"unknown", "unavailable", "none"}
            )

        return {
            "updated_at": now.isoformat(),
            "entity_map": dict(self.entity_map),
            "discovered": dict(self.discovered),
            "available": available,
            "raw": raw,
            "units": units,
            "grid_power_w": normalized[ROLE_GRID_POWER],
            "grid_import_power_w": grid_import_w,
            "pv_power_w": normalized[ROLE_PV_POWER],
            "house_load_power_w": normalized[ROLE_HOUSE_LOAD_POWER],
            "battery_soc_pct": battery_soc,
            "battery_power_w": normalized[ROLE_BATTERY_POWER],
            "ev_soc_pct": ev_soc,
            "ev_charging_power_w": normalized[ROLE_EV_CHARGING_POWER],
            "pv_forecast_today_kwh": raw[ROLE_PV_FORECAST_TODAY],
            "pv_forecast_tomorrow_kwh": raw[ROLE_PV_FORECAST_TOMORROW],
            "current_quarter_import_kw": self.history.current_average_kw(),
            "monthly_peak_import_kw": peak,
            "learned_house_load_next_hour_w": next_hour,
            "learned_samples": len(self.history.samples),
            "completed_quarter_hours": len(self.history.intervals),
            "grid_limit_kw": grid_limit,
            "safety_margin_pct": margin,
            "mode": mode,
            "shadow_recommendation": recommendation,
            "setup_status": (
                "ready_for_monitoring"
                if grid_import_w is not None
                else "grid_power_sensor_missing"
            ),
        }
