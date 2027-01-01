"""Home Assistant state collector, energy-flow balancer and quality coordinator."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from functools import partial
from math import isfinite
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .actuator import HEMSControlAdapter
from .const import (
    BATTERY_SIGN_NEGATIVE_CHARGING,
    BATTERY_STANDBY_MAX_AGE_SECONDS,
    CONF_AUSTRIAN_STATE,
    CONF_AUTO_DISCOVERY,
    CONF_BATTERY_CAPACITY,
    CONF_BATTERY_MAX_CHARGE,
    CONF_BATTERY_MAX_DISCHARGE,
    CONF_BATTERY_POWER_MAX_AGE_SECONDS,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_RESERVE_SOC,
    CONF_BATTERY_ROUND_TRIP_EFFICIENCY,
    CONF_BATTERY_STANDBY_ENTITY,
    CONF_BATTERY_WEAR_COST,
    CONF_EV_CHARGING_POWER_SIGN,
    CONF_EV_ODOMETER_ENTITY,
    CONF_EV_PLANNING_SOC_ENTITY,
    CONF_EXPORT_COMPENSATION,
    CONF_FORECAST_SENSOR_MAX_AGE_SECONDS,
    CONF_GLOBAL_OPTIMIZER_ENABLED,
    CONF_GRID_EXPORT_POWER_SIGN,
    CONF_GRID_IMPORT_POWER_SIGN,
    CONF_GRID_LIMIT_KW,
    CONF_GRID_POWER_SIGN,
    CONF_HOUSE_LOAD_INCLUDES_EV,
    CONF_IMPORT_ENERGY_PRICE,
    CONF_MAX_POWER_SANITY_KW,
    CONF_MODE,
    CONF_POWER_SENSOR_MAX_AGE_SECONDS,
    CONF_SAFETY_MARGIN_PCT,
    CONF_SHADOW_ECONOMICS_ENABLED,
    CONF_SOC_SENSOR_MAX_AGE_SECONDS,
    CONF_SPECIAL_DAY_CALENDAR,
    CONF_VARIABLE_GRID_FEE,
    DEFAULTS,
    DOMAIN,
    ENTITY_ROLES,
    EV_SOC_PLANNING_MAX_AGE_SECONDS,
    GRID_SIGN_NEGATIVE_FLOW,
    GRID_SIGN_NEGATIVE_IMPORT,
    HOUSE_LOAD_SIGN_NEGATIVE,
    LEARNING_SAMPLE_SECONDS,
    MAX_STALE_ENERGY_SECONDS,
    MODE_ACTIVE,
    MODE_SHADOW,
    ROLE_BATTERY_POWER,
    ROLE_BATTERY_SOC,
    ROLE_EV_CHARGING_POWER,
    ROLE_GRID_EXPORT_POWER,
    ROLE_GRID_IMPORT_POWER,
    ROLE_GRID_POWER,
    ROLE_HOUSE_LOAD_POWER,
    ROLE_PV_ENERGY_TOTAL,
    ROLE_PV_FORECAST_TODAY,
    ROLE_PV_FORECAST_TOMORROW,
    ROLE_PV_POWER,
    UPDATE_INTERVAL_SECONDS,
    migrate_operating_mode_options,
)
from .discovery import discover_entities, pv_power_source_issue, resolve_entity_map
from .forecast_provider import PVForecastProvider
from .hem_core.calendar_features import calendar_event_day_map
from .hem_core.dispatch import (
    MAX_DISPATCH_LOAD_SAMPLE_AGE_SECONDS,
    MAX_DISPATCH_PV_FORECAST_AGE_SECONDS,
    MAX_DISPATCH_SOC_AGE_SECONDS,
    optimize_battery_dispatch,
    reanchor_load_dispatch_profile,
)
from .hem_core.energy import (
    derive_house_load_power_w,
    monthly_peak_kw,
    positive_power_w,
    shadow_peak_recommendation,
    to_kwh,
    to_percent,
    to_watts,
)
from .hem_core.learning import aggregate_load_forecast, predict_quarter_hour_load
from .hem_core.mobility import infer_next_trip_plan
from .history import EnergyHistory

_LOGGER = logging.getLogger(__name__)
SPECIAL_DAY_CALENDAR_REFRESH_SECONDS = 6 * 60 * 60
SPECIAL_DAY_CALENDAR_RETRY_SECONDS = 10 * 60

_POWER_ROLES = {
    ROLE_GRID_POWER,
    ROLE_GRID_IMPORT_POWER,
    ROLE_GRID_EXPORT_POWER,
    ROLE_PV_POWER,
    ROLE_BATTERY_POWER,
    ROLE_EV_CHARGING_POWER,
}
_SOC_ROLES = {ROLE_BATTERY_SOC}
_FORECAST_ROLES = {ROLE_PV_FORECAST_TODAY, ROLE_PV_FORECAST_TOMORROW}


def _read_binary_state(
    hass: HomeAssistant,
    entity_id: str | None,
    now: datetime,
    max_age_seconds: int | None = 120,
) -> tuple[bool | None, float | None]:
    """Read a fresh on/off state without interpreting unknown as off."""
    if not entity_id:
        return None, None
    state = hass.states.get(entity_id)
    if state is None or state.state not in {"on", "off"}:
        return None, None
    stamp = getattr(state, "last_reported", None) or state.last_updated or state.last_changed
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    age = (now - stamp).total_seconds()
    # Do not let a sensor clock in the future masquerade as fresh telemetry.
    # HA timestamps may differ by a few seconds; tolerate at most 60 seconds
    # and report that small skew as age zero.
    if age < -60:
        return None, age
    age = max(0.0, age)
    if max_age_seconds is not None and age > max_age_seconds:
        return None, age
    return state.state == "on", age


def _read_odometer(
    hass: HomeAssistant,
    entity_id: str | None,
    now: datetime,
) -> tuple[float | None, str | None, float | None, str]:
    """Read an odometer in kilometres and preserve its last actual value-change time."""
    if not entity_id:
        return None, None, None, "unmapped"
    state = hass.states.get(entity_id)
    if state is None or state.state.lower() in {"unknown", "unavailable", "none", ""}:
        return None, None, None, "unavailable"
    try:
        value = float(state.state)
    except (TypeError, ValueError, OverflowError):
        return None, None, None, "invalid_number"
    if not isfinite(value) or value < 0:
        return None, None, None, "invalid_number"

    unit = str(state.attributes.get("unit_of_measurement") or "").strip().lower()
    if unit in {"km", "kilometer", "kilometers", "kilometre", "kilometres"}:
        value_km = value
    elif unit in {"mi", "mile", "miles"}:
        value_km = value * 1.609344
    else:
        return None, None, None, "unsupported_unit"

    # last_changed is intentional: last_reported/last_updated may advance on
    # every cloud poll without a new mileage measurement. Duplicate reports of
    # an unchanged odometer must never be treated as a completed drive.
    stamp = state.last_changed or state.last_updated or getattr(state, "last_reported", None)
    if stamp is None:
        return None, None, None, "timestamp_unavailable"
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    age_seconds = (now - stamp).total_seconds()
    if age_seconds < -60:
        return None, stamp.isoformat(), age_seconds, "future_timestamp"
    return round(value_km, 3), stamp.isoformat(), max(0.0, age_seconds), "ok"


def _read_planning_soc(
    hass: HomeAssistant,
    entity_id: str | None,
    now: datetime,
) -> tuple[float | None, str | None, float | None, str]:
    """Read an ID.4 SoC snapshot for trip planning only, with a 24-hour age bound."""
    if not entity_id:
        return None, None, None, "unmapped"
    state = hass.states.get(entity_id)
    if state is None or state.state.lower() in {"unknown", "unavailable", "none", ""}:
        return None, None, None, "unavailable"
    try:
        raw = float(state.state)
        soc = to_percent(raw, state.attributes.get("unit_of_measurement"))
    except (TypeError, ValueError, OverflowError):
        return None, None, None, "invalid_soc"
    if soc is None:
        return None, None, None, "invalid_soc"
    stamp = (
        getattr(state, "last_reported", None)
        or state.last_updated
        or state.last_changed
    )
    if stamp is None:
        return None, None, None, "timestamp_unavailable"
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    age_seconds = (now - stamp).total_seconds()
    if age_seconds < -60:
        return None, stamp.isoformat(), age_seconds, "future_timestamp"
    if age_seconds > EV_SOC_PLANNING_MAX_AGE_SECONDS:
        return None, stamp.isoformat(), age_seconds, "stale"
    return round(soc, 1), stamp.isoformat(), max(0.0, age_seconds), "ok"


def _max_age_for_role(role: str, options: dict) -> int:
    """Return the configured freshness limit for a sensor class."""
    if role == ROLE_BATTERY_POWER:
        return int(
            options.get(
                CONF_BATTERY_POWER_MAX_AGE_SECONDS,
                DEFAULTS[CONF_BATTERY_POWER_MAX_AGE_SECONDS],
            )
        )
    if role in _POWER_ROLES:
        return int(
            options.get(
                CONF_POWER_SENSOR_MAX_AGE_SECONDS,
                DEFAULTS[CONF_POWER_SENSOR_MAX_AGE_SECONDS],
            )
        )
    if role in _SOC_ROLES:
        return int(
            options.get(
                CONF_SOC_SENSOR_MAX_AGE_SECONDS,
                DEFAULTS[CONF_SOC_SENSOR_MAX_AGE_SECONDS],
            )
        )
    if role in _FORECAST_ROLES:
        return int(
            options.get(
                CONF_FORECAST_SENSOR_MAX_AGE_SECONDS,
                DEFAULTS[CONF_FORECAST_SENSOR_MAX_AGE_SECONDS],
            )
        )
    if role == ROLE_PV_ENERGY_TOTAL:
        return MAX_STALE_ENERGY_SECONDS
    return UPDATE_INTERVAL_SECONDS * 4


def _read_numeric_state(
    hass: HomeAssistant,
    entity_id: str | None,
    now: datetime,
    max_age_seconds: int,
) -> tuple[float | None, str | None, float | None, str, dict]:
    """Read a numeric state and describe availability/freshness without zero filling."""
    if not entity_id:
        return None, None, None, "unmapped", {}

    state = hass.states.get(entity_id)
    if state is None:
        return None, None, None, "missing_entity", {}

    raw_state = str(state.state)
    if raw_state.lower() in {"unknown", "unavailable", "none", ""}:
        return None, state.attributes.get("unit_of_measurement"), None, "unavailable", {
            "raw_state": raw_state,
            "friendly_name": state.attributes.get("friendly_name"),
        }

    try:
        value = float(raw_state)
    except (TypeError, ValueError):
        return None, state.attributes.get("unit_of_measurement"), None, "invalid_number", {
            "raw_state": raw_state,
            "friendly_name": state.attributes.get("friendly_name"),
        }
    if not isfinite(value):
        return None, state.attributes.get("unit_of_measurement"), None, "invalid_number", {
            "raw_state": raw_state,
            "friendly_name": state.attributes.get("friendly_name"),
        }

    stamp = getattr(state, "last_reported", None) or state.last_updated or state.last_changed
    age_seconds = None
    if stamp is not None:
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        age_seconds = (now - stamp).total_seconds()
        reported_at = stamp.isoformat()
        if age_seconds < -60:
            return (
                value,
                state.attributes.get("unit_of_measurement"),
                age_seconds,
                "future_timestamp",
                {
                    "raw_state": raw_state,
                    "friendly_name": state.attributes.get("friendly_name"),
                    "reported_at": reported_at,
                },
            )
        age_seconds = max(0.0, age_seconds)
        if age_seconds > max_age_seconds:
            return (
                value,
                state.attributes.get("unit_of_measurement"),
                age_seconds,
                "stale",
                {
                    "raw_state": raw_state,
                    "friendly_name": state.attributes.get("friendly_name"),
                    "reported_at": reported_at,
                },
            )
    else:
        reported_at = None

    return value, state.attributes.get("unit_of_measurement"), age_seconds, "ok", {
        "raw_state": raw_state,
        "friendly_name": state.attributes.get("friendly_name"),
        "reported_at": reported_at,
    }


def _normalise_value(
    role: str,
    value: float | None,
    unit: str | None,
    *,
    max_power_w: float,
) -> tuple[float | None, str]:
    """Convert one fresh raw sensor value and reject impossible/untyped data."""
    if value is None:
        return None, "unavailable"

    if role in _POWER_ROLES:
        converted = to_watts(value, unit)
        if converted is None:
            return None, "unsupported_unit"
        if abs(converted) > max_power_w:
            return None, "out_of_range"
        if role == ROLE_PV_POWER and converted < 0:
            return None, "out_of_range"
        return converted, "ok"

    if role in _SOC_ROLES:
        converted = to_percent(value, unit)
        if converted is not None:
            return converted, "ok"
        normalized_unit = (unit or "").strip().lower()
        if normalized_unit not in {"", "%", "percent", "percentage", "1", "ratio", "fraction"}:
            return None, "unsupported_unit"
        return None, "out_of_range"

    if role == ROLE_PV_ENERGY_TOTAL or role in _FORECAST_ROLES:
        converted = to_kwh(value, unit)
        if converted is None:
            return None, "unsupported_unit"
        if converted < 0 or (role in _FORECAST_ROLES and converted > 1000):
            return None, "out_of_range"
        return converted, "ok"

    return None, "unsupported_role"


def _battery_flow_required(
    entity_map: dict[str, str | None],
    battery_standby_entity: str | None = None,
) -> bool:
    """Require battery flow when a battery or its standby state is configured."""
    return bool(
        entity_map.get(ROLE_BATTERY_SOC)
        or entity_map.get(ROLE_BATTERY_POWER)
        or battery_standby_entity
    )


BATTERY_POWER_LIVE_MAX_AGE_SECONDS = 60.0
BATTERY_STANDBY_POWER_TOLERANCE_W = 100.0


def _battery_standby_power_mismatch_w(
    measured_power_w: float | None,
    *,
    measured_age_seconds: float | None,
    battery_standby: bool | None,
    battery_standby_status: str,
) -> float | None:
    """Return a significant live power magnitude that conflicts with confirmed standby."""
    if (
        battery_standby is not True
        or battery_standby_status != "ok"
        or measured_power_w is None
        or measured_age_seconds is None
    ):
        return None
    try:
        measured = float(measured_power_w)
        age = float(measured_age_seconds)
    except (TypeError, ValueError, OverflowError):
        return None
    if (
        not isfinite(measured)
        or not isfinite(age)
        or not 0 <= age <= BATTERY_POWER_LIVE_MAX_AGE_SECONDS
        or abs(measured) <= BATTERY_STANDBY_POWER_TOLERANCE_W
    ):
        return None
    return round(abs(measured), 1)


def _resolve_battery_power(
    measured_power_w: float | None,
    *,
    measured_age_seconds: float | None,
    battery_standby: bool | None,
    battery_standby_status: str,
) -> tuple[float | None, str]:
    """Resolve battery power; Fronius standby is diagnostic-only, never zero proof."""
    if measured_power_w is not None and (
        measured_age_seconds is not None
        and measured_age_seconds <= BATTERY_POWER_LIVE_MAX_AGE_SECONDS
    ):
        return measured_power_w, "measured"
    if measured_power_w is not None:
        # Keep the configured long freshness window for household accounting,
        # but let the actuator reject this value for the tighter live PV feed.
        return measured_power_w, "measured_stale"
    return None, "unavailable"


def _latest_total_load_sample_age_seconds(
    samples: list[dict],
    *,
    now: datetime,
    house_load_includes_ev: bool,
) -> float | None:
    """Return the age of the latest valid total-household-load training sample."""
    for sample in reversed(samples):
        value = sample.get("total_house_load_w")
        if value is None and not house_load_includes_ev:
            value = sample.get("house_load_w")
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            continue
        if value is None or not isfinite(numeric_value) or not 0 <= numeric_value <= 100_000:
            continue
        raw_timestamp = sample.get("timestamp")
        try:
            timestamp = datetime.fromisoformat(
                str(raw_timestamp).replace("Z", "+00:00")
            )
        except (TypeError, ValueError):
            continue
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        age_seconds = (now - timestamp.astimezone(UTC)).total_seconds()
        if age_seconds < -300:
            return None
        return max(0.0, age_seconds)
    return None


class HEMSCoordinator(DataUpdateCoordinator[dict]):
    """Collect configured inputs, derive household load and expose diagnostics."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        self.entry = entry
        migrated_options = migrate_operating_mode_options(dict(entry.options))
        self.options = {**DEFAULTS, **migrated_options}
        if self.options.get(CONF_AUSTRIAN_STATE) == "unknown":
            self.options[CONF_AUSTRIAN_STATE] = DEFAULTS[CONF_AUSTRIAN_STATE]
        self.history = EnergyHistory(hass, entry.entry_id)
        self.control_adapter = HEMSControlAdapter(hass, self)
        self.forecast_provider = PVForecastProvider(hass)
        self._pv_forecast_result = self.forecast_provider._empty_result()
        self._pv_forecast_task: asyncio.Task | None = None
        self._pv_forecast_generation = 0
        self._last_pv_forecast_poll = 0.0
        self.discovered: dict[str, str] = {}
        self.entity_map: dict[str, str | None] = {}
        self._last_learning_sample = 0.0
        self._last_mobility_signature: (
            tuple[bool, str | None, float | None, str | None] | None
        ) = None
        self._mobility_learning_cache: dict | None = None
        self._last_mobility_learning_calculation = 0.0
        self._load_forecast_cache: list[dict] | None = None
        self._total_load_forecast_cache: list[dict] | None = None
        self._last_load_forecast_calculation = 0.0
        self._holiday_calendar_task: asyncio.Task | None = None
        self._holiday_calendar_generation = 0
        self._last_holiday_calendar_poll = 0.0
        self._holiday_calendar_days_off: dict = {}
        self._holiday_calendar_status = "not_configured"
        self._holiday_calendar_error: str | None = None
        self._last_shadow_dispatch_calculation = 0.0
        self._shadow_dispatch_generation = 0
        self._shadow_dispatch_plan: dict = {
            "status": "disabled",
            "reason": "Enable 24-hour Shadow economics in the HEMS options.",
        }
        self._update_count = 0

    async def async_initialize(self) -> None:
        """Load history and resolve entities before the first coordinator update."""
        await self.history.async_load()
        # If Home Assistant restarted while controlling a device, restore the
        # captured baseline before the first active control cycle takes ownership.
        restore = await self.control_adapter.async_restore_originals()
        if restore["failures"]:
            _LOGGER.error(
                "HEMS device control remains blocked until previous baselines are "
                "restored: %s",
                restore["failures"],
            )
        self.refresh_entity_map()
        if not self.control_adapter.baseline_recovery_blocked:
            await self.control_adapter.async_start()

    def refresh_entity_map(self) -> None:
        """Refresh suggestions and map only explicit or opt-in discovered entities."""
        self.discovered = discover_entities(self.hass)
        configured = {
            role: self.options.get(f"{role}_entity") for role in ENTITY_ROLES
        }
        self.entity_map = resolve_entity_map(
            configured,
            self.discovered,
            auto_discovery=bool(self.options.get(CONF_AUTO_DISCOVERY, False)),
        )

    def update_options(self, options: dict) -> None:
        """Apply changed options without restarting the integration."""
        updated_options = dict(options)
        if updated_options != self.options:
            self._shadow_dispatch_generation += 1
            self._pv_forecast_generation += 1
            if self._pv_forecast_task is not None and not self._pv_forecast_task.done():
                self._pv_forecast_task.cancel()
            self._pv_forecast_task = None
            self._last_pv_forecast_poll = 0.0
            self._pv_forecast_result = self.forecast_provider._empty_result()
            self._load_forecast_cache = None
            self._total_load_forecast_cache = None
            self._last_load_forecast_calculation = 0.0
            self._mobility_learning_cache = None
            self._last_mobility_learning_calculation = 0.0
            self._holiday_calendar_generation += 1
            if self._holiday_calendar_task is not None and not self._holiday_calendar_task.done():
                self._holiday_calendar_task.cancel()
            self._holiday_calendar_task = None
            self._holiday_calendar_days_off = {}
            self._holiday_calendar_status = "not_configured"
            self._holiday_calendar_error = None
            self._last_holiday_calendar_poll = 0.0
            self._shadow_dispatch_plan = {
                "status": "recalibrating",
                "reason": "Settings changed; the Shadow plan is being recalculated.",
            }
            self._last_shadow_dispatch_calculation = 0.0
            self.forecast_provider.reset_cache()
        self.options = updated_options
        self.refresh_entity_map()

    def _schedule_pv_forecast_refresh(
        self, now: datetime, timezone_name: str
    ) -> None:
        """Schedule a cache-aware forecast poll without delaying live telemetry."""
        if self._pv_forecast_task is not None and not self._pv_forecast_task.done():
            return
        if now.timestamp() - self._last_pv_forecast_poll < 60:
            return
        self._last_pv_forecast_poll = now.timestamp()
        generation = self._pv_forecast_generation
        self._pv_forecast_task = self.hass.async_create_task(
            self._async_refresh_pv_forecast(now, timezone_name, generation)
        )

    async def _async_refresh_pv_forecast(
        self,
        now: datetime,
        timezone_name: str,
        generation: int,
    ) -> None:
        """Refresh PV forecast asynchronously and atomically publish a complete result."""
        try:
            result = await self.forecast_provider.async_get_forecast(
                options=self.options,
                now=now,
                timezone_name=timezone_name,
            )
        except Exception as err:  # noqa: BLE001 - provider errors must not affect metering
            _LOGGER.exception("PV forecast update failed; retaining live metering")
            result = self.forecast_provider.unavailable_result(err)

        if generation != self._pv_forecast_generation:
            return
        self._pv_forecast_result = result
        self._last_shadow_dispatch_calculation = 0.0
        snapshots = result.get("pv_forecast_verification_points", [])
        if isinstance(snapshots, list) and snapshots:
            self.history.record_pv_forecast_snapshots(snapshots)

    def _schedule_special_day_calendar_refresh(
        self, now: datetime, timezone_name: str
    ) -> None:
        """Schedule optional special-day calendar refresh away from the metering path."""
        entity_id = self.options.get(CONF_SPECIAL_DAY_CALENDAR)
        if not entity_id:
            self._holiday_calendar_days_off = {}
            self._holiday_calendar_status = "not_configured"
            self._holiday_calendar_error = None
            return
        if self._holiday_calendar_task is not None and not self._holiday_calendar_task.done():
            return
        retry = (
            SPECIAL_DAY_CALENDAR_REFRESH_SECONDS
            if self._holiday_calendar_status == "ready"
            else SPECIAL_DAY_CALENDAR_RETRY_SECONDS
        )
        if now.timestamp() - self._last_holiday_calendar_poll < retry:
            return
        self._last_holiday_calendar_poll = now.timestamp()
        generation = self._holiday_calendar_generation
        self._holiday_calendar_task = self.hass.async_create_task(
            self._async_refresh_special_day_calendar(
                entity_id, now, timezone_name, generation
            )
        )

    async def _async_refresh_special_day_calendar(
        self,
        entity_id: str,
        now: datetime,
        timezone_name: str,
        generation: int,
    ) -> None:
        """Read full-day calendar events; failures do not affect metering."""
        try:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

            try:
                zone = ZoneInfo(timezone_name)
            except (ZoneInfoNotFoundError, TypeError):
                zone = ZoneInfo("UTC")
            local_start = datetime.combine(
                now.astimezone(zone).date(), datetime.min.time(), tzinfo=zone
            )
            local_end = local_start + timedelta(days=9)
            response = await self.hass.services.async_call(
                "calendar",
                "get_events",
                {
                    "entity_id": entity_id,
                    "start_date_time": local_start.isoformat(),
                    "end_date_time": local_end.isoformat(),
                },
                blocking=True,
                return_response=True,
            )
            if generation != self._holiday_calendar_generation:
                return
            result = response.get(entity_id, {}) if isinstance(response, dict) else {}
            events = result.get("events", []) if isinstance(result, dict) else []
            if not isinstance(events, list):
                raise ValueError("Calendar response did not contain an events list.")
            self._holiday_calendar_days_off = calendar_event_day_map(
                events, timezone_name=timezone_name
            )
            self._holiday_calendar_status = "ready"
            self._holiday_calendar_error = None
            self._load_forecast_cache = None
            self._total_load_forecast_cache = None
            self._last_load_forecast_calculation = 0.0
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - optional calendar must not affect metering
            if generation == self._holiday_calendar_generation:
                self._holiday_calendar_status = "error"
                self._holiday_calendar_error = str(err)[:300]
                _LOGGER.warning("HEMS special-day calendar refresh failed: %s", err)

    async def async_shutdown(self) -> dict:
        """Stop background work, restore actuators and persist state before unload."""
        self._pv_forecast_generation += 1
        self._holiday_calendar_generation += 1
        tasks = [self._pv_forecast_task, self._holiday_calendar_task]
        self._pv_forecast_task = None
        self._holiday_calendar_task = None
        for task in tasks:
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        try:
            restore = await self.control_adapter.async_shutdown()
        except Exception as err:  # noqa: BLE001 - an unload must not hide a failed rollback
            _LOGGER.exception("HEMS actuator shutdown failed")
            restore = {
                "restored": [],
                "failures": [{"reason": str(err)[:250]}],
            }

        try:
            await self.history.async_save(force=True)
            await self.history.async_save_mobility()
        except Exception as err:  # noqa: BLE001 - preserve actuator result if history I/O fails
            _LOGGER.error("Unable to persist final HEMS history snapshot: %s", err)

        return {"restore": restore}

    async def _async_update_data(self) -> dict:
        now = datetime.now(UTC)
        self._update_count += 1
        raw: dict[str, float | None] = {}
        units: dict[str, str | None] = {}
        normalized: dict[str, float | None] = {}
        diagnostics: dict[str, dict] = {}

        max_power_w = float(
            self.options.get(
                CONF_MAX_POWER_SANITY_KW,
                DEFAULTS[CONF_MAX_POWER_SANITY_KW],
            )
        ) * 1000

        for role, entity_id in self.entity_map.items():
            max_age = _max_age_for_role(role, self.options)
            value, unit, age, status, state_details = _read_numeric_state(
                self.hass, entity_id, now, max_age
            )
            raw[role] = value
            units[role] = unit

            converted: float | None = None
            if status == "ok":
                converted, status = _normalise_value(
                    role, value, unit, max_power_w=max_power_w
                )
            normalized[role] = converted
            diagnostics[role] = {
                "entity_id": entity_id,
                "status": status,
                "raw_value": value,
                "unit": unit,
                "age_seconds": round(age, 1) if age is not None else None,
                "max_age_seconds": max_age,
                **state_details,
            }

        battery_standby_entity = self.options.get(CONF_BATTERY_STANDBY_ENTITY)
        battery_standby_state, battery_standby_age_seconds = _read_binary_state(
            self.hass,
            battery_standby_entity,
            now,
            max_age_seconds=BATTERY_STANDBY_MAX_AGE_SECONDS,
        )
        standby_state = (
            self.hass.states.get(battery_standby_entity)
            if battery_standby_entity
            else None
        )
        if not battery_standby_entity:
            battery_standby_status = "not_configured"
        elif standby_state is None:
            battery_standby_status = "missing_entity"
        elif standby_state.state not in {"on", "off"}:
            battery_standby_status = "unavailable"
        elif battery_standby_state is None:
            battery_standby_status = "stale"
        else:
            battery_standby_status = "ok"

        if battery_standby_entity:
            diagnostics["battery_standby"] = {
                "entity_id": battery_standby_entity,
                "status": battery_standby_status,
                "state": (
                    "standby"
                    if battery_standby_state is True
                    else "active"
                    if battery_standby_state is False
                    else None
                ),
                "age_seconds": (
                    round(battery_standby_age_seconds, 1)
                    if battery_standby_age_seconds is not None
                    else None
                ),
                "max_age_seconds": BATTERY_STANDBY_MAX_AGE_SECONDS,
                "reason": (
                    "Fronius confirms battery standby."
                    if battery_standby_state is True
                    else "Fronius confirms the battery is not in standby."
                    if battery_standby_state is False
                    else "Battery standby is not currently confirmed."
                ),
            }

        pv_entity_id = self.entity_map.get(ROLE_PV_POWER)
        pv_semantics_issue = pv_power_source_issue(self.hass, pv_entity_id)
        if pv_semantics_issue:
            normalized[ROLE_PV_POWER] = None
            diagnostics[ROLE_PV_POWER]["status"] = pv_semantics_issue
            diagnostics[ROLE_PV_POWER]["reason"] = (
                "The mapped Fronius/inverter AC output can include battery discharge. "
                "Map SolarNet Power photovoltaics instead."
            )

        # Separate import/export channels are preferred. A single legacy signed
        # grid meter remains supported for users upgrading from v0.3.x.
        has_separate_grid_mapping = bool(
            self.entity_map.get(ROLE_GRID_IMPORT_POWER)
            or self.entity_map.get(ROLE_GRID_EXPORT_POWER)
        )
        if has_separate_grid_mapping:
            import_sign = (
                -1
                if self.options.get(CONF_GRID_IMPORT_POWER_SIGN) == GRID_SIGN_NEGATIVE_IMPORT
                else 1
            )
            export_sign = (
                -1
                if self.options.get(CONF_GRID_EXPORT_POWER_SIGN) == GRID_SIGN_NEGATIVE_FLOW
                else 1
            )
            grid_import_w = positive_power_w(
                normalized.get(ROLE_GRID_IMPORT_POWER), import_sign
            )
            grid_export_w = positive_power_w(
                normalized.get(ROLE_GRID_EXPORT_POWER), export_sign
            )
            grid_source = "separate_import_export_sensors"
            if not self.entity_map.get(ROLE_GRID_IMPORT_POWER) or not self.entity_map.get(
                ROLE_GRID_EXPORT_POWER
            ):
                grid_status = "incomplete_mapping"
            elif grid_import_w is None or grid_export_w is None:
                grid_status = "invalid_or_stale_separate_grid_sensor"
            else:
                grid_status = "ok"
            grid_power_signed_w = (
                grid_import_w - grid_export_w
                if grid_import_w is not None and grid_export_w is not None
                else None
            )
        else:
            legacy_sign = (
                -1
                if self.options.get(CONF_GRID_POWER_SIGN) == GRID_SIGN_NEGATIVE_IMPORT
                else 1
            )
            legacy_raw_w = normalized.get(ROLE_GRID_POWER)
            legacy_signed_w = (
                legacy_raw_w * legacy_sign if legacy_raw_w is not None else None
            )
            grid_import_w = (
                max(0.0, legacy_signed_w) if legacy_signed_w is not None else None
            )
            grid_export_w = (
                max(0.0, -legacy_signed_w) if legacy_signed_w is not None else None
            )
            grid_power_signed_w = legacy_signed_w
            grid_source = "legacy_signed_grid_sensor"
            grid_status = diagnostics.get(ROLE_GRID_POWER, {}).get("status", "unmapped")

        battery_sign = (
            -1
            if self.options.get(CONF_BATTERY_POWER_SIGN) == BATTERY_SIGN_NEGATIVE_CHARGING
            else 1
        )
        ev_sign = (
            -1
            if self.options.get(CONF_EV_CHARGING_POWER_SIGN) == HOUSE_LOAD_SIGN_NEGATIVE
            else 1
        )

        measured_battery_power_w = (
            normalized.get(ROLE_BATTERY_POWER) * battery_sign
            if normalized.get(ROLE_BATTERY_POWER) is not None
            else None
        )
        include_battery_flow = _battery_flow_required(
            self.entity_map, battery_standby_entity
        )
        battery_measurement_age_seconds = diagnostics.get(
            ROLE_BATTERY_POWER, {}
        ).get("age_seconds")
        battery_power_w, battery_power_mode = _resolve_battery_power(
            measured_battery_power_w,
            measured_age_seconds=battery_measurement_age_seconds,
            battery_standby=battery_standby_state,
            battery_standby_status=battery_standby_status,
        )
        standby_power_mismatch_w = _battery_standby_power_mismatch_w(
            measured_battery_power_w,
            measured_age_seconds=battery_measurement_age_seconds,
            battery_standby=battery_standby_state,
            battery_standby_status=battery_standby_status,
        )
        if standby_power_mismatch_w is not None:
            battery_diagnostic = diagnostics.get(ROLE_BATTERY_POWER)
            if battery_diagnostic is not None:
                battery_diagnostic.update(
                    {
                        "measurement_status": battery_diagnostic.get("status"),
                        "status": battery_diagnostic.get("measurement_status", "ok"),
                        "standby_signal_status": "conflict",
                        "effective_source": "measured",
                        "effective_value_w": battery_power_w,
                        "standby_state": "standby",
                        "standby_power_mismatch_w": standby_power_mismatch_w,
                        "standby_power_tolerance_w": (
                            BATTERY_STANDBY_POWER_TOLERANCE_W
                        ),
                        "reason": (
                            The Fronius BatteryStandby flag is ON while the fresh battery "
                            f"power sensor reports {measured_battery_power_w:.1f} W "
                            f"(absolute flow {standby_power_mismatch_w:.1f} W). "
                            The standby flag is diagnostic-only; the measured value remains authoritative. "
                            "control calculations; verify the mapped sensor and "
                            "its sign convention."
                        ),
                    }
                )
        if battery_power_mode == "verified_standby_zero":
            battery_diagnostic = diagnostics.get(ROLE_BATTERY_POWER)
            if battery_diagnostic is not None:
                battery_diagnostic["measurement_status"] = battery_diagnostic.get(
                    "status"
                )
                battery_diagnostic["status"] = "standby_zero"
                battery_diagnostic["effective_source"] = "battery_standby"
                battery_diagnostic["effective_value_w"] = 0.0
                battery_diagnostic["reason"] = (
                    "The battery power measurement is stale or unavailable, but "
                    "the fresh Fronius battery-standby signal confirms no battery "
                    "power flow. HEMS safely substitutes 0 W."
                )
        battery_soc = normalized.get(ROLE_BATTERY_SOC)
        ev_charging_w = positive_power_w(normalized.get(ROLE_EV_CHARGING_POWER), ev_sign)
        # Historical learning retains the last on/off value; live control uses
        # actuator._boolean_state with its separate strict 120-second limit.
        ev_connected_entity_id = self.options.get("ev_connected_entity")
        ev_connected_state = (
            self.hass.states.get(ev_connected_entity_id)
            if ev_connected_entity_id
            else None
        )
        ev_connected, ev_connected_age_seconds = _read_binary_state(
            self.hass,
            ev_connected_entity_id,
            now,
            max_age_seconds=None,
        )
        ev_connected_updated_at = (
            ev_connected_state.last_changed.isoformat()
            if ev_connected_state is not None
            and ev_connected_state.last_changed is not None
            else None
        )
        (
            ev_odometer_km,
            ev_odometer_updated_at,
            ev_odometer_age_seconds,
            ev_odometer_status,
        ) = _read_odometer(
            self.hass,
            self.options.get(CONF_EV_ODOMETER_ENTITY),
            now,
        )
        (
            ev_planning_soc_pct,
            ev_planning_soc_updated_at,
            ev_planning_soc_age_seconds,
            ev_planning_soc_status,
        ) = _read_planning_soc(
            self.hass,
            self.options.get(CONF_EV_PLANNING_SOC_ENTITY)
            or self.options.get("ev_soc_entity"),
            now,
        )
        # Capture GO-E connection and odometer changes on every 15-second
        # coordinator cycle, independently of five-minute energy learning.
        # This stream never feeds live EV control.
        mobility_sample_added = False
        if ev_connected is not None:
            mobility_signature = (
                ev_connected,
                ev_connected_updated_at,
                ev_odometer_km,
                ev_odometer_updated_at,
            )
            if mobility_signature != self._last_mobility_signature:
                mobility_sample_added = self.history.add_mobility_sample(
                    now,
                    ev_connected=ev_connected,
                    ev_connected_updated_at=ev_connected_updated_at,
                    ev_odometer_km=ev_odometer_km,
                    ev_odometer_updated_at=ev_odometer_updated_at,
                )
                self._last_mobility_signature = mobility_signature
        # A failed optional history write must never interrupt the energy
        # coordinator or its safety/control cycle. Keep the dirty flag and retry
        # on the next update.
        try:
            await self.history.async_save_mobility()
        except Exception as err:  # noqa: BLE001 - persistence is not control authority
            _LOGGER.warning("Unable to persist HEMS mobility evidence: %s", err)
        pv_power_w = normalized.get(ROLE_PV_POWER)

        # A Fronius hybrid-system PV channel is generator production, not
        # total inverter AC output. When a battery is configured, its signed
        # power must always be included in the balance; the only zero fallback
        # is a fresh, explicit battery-standby signal.
        house_load_w = derive_house_load_power_w(
            inverter_power_w=pv_power_w,
            grid_import_power_w=grid_import_w,
            grid_export_power_w=grid_export_w,
            battery_power_w=battery_power_w,
            include_battery_flow=include_battery_flow,
        )
        if house_load_w is not None:
            house_load_status = "derived"
        elif diagnostics.get(ROLE_PV_POWER, {}).get("status") == "wrong_measurement_semantics":
            house_load_status = "invalid_pv_source"
        elif include_battery_flow and battery_power_w is None:
            house_load_status = "waiting_for_battery_power"
        elif pv_power_w is None or grid_import_w is None or grid_export_w is None:
            house_load_status = "waiting_for_pv_or_grid_flow"
        else:
            house_load_status = "invalid_energy_balance"
        diagnostics[ROLE_HOUSE_LOAD_POWER] = {
            "entity_id": None,
            "status": house_load_status,
            "calculation": (
                "pv_generation + grid_import - grid_export - signed_battery_power"
                if include_battery_flow
                else "pv_generation + grid_import - grid_export"
            ),
            "inputs": {
                "pv_generation_entity": self.entity_map.get(ROLE_PV_POWER),
                "battery_power_mode": battery_power_mode,
                "battery_standby_entity": battery_standby_entity,
                "battery_standby_state": (
                    "standby"
                    if battery_standby_state is True
                    else "active"
                    if battery_standby_state is False
                    else None
                ),
                "grid_import_entity": (
                    self.entity_map.get(ROLE_GRID_IMPORT_POWER)
                    or self.entity_map.get(ROLE_GRID_POWER)
                ),
                "grid_export_entity": (
                    self.entity_map.get(ROLE_GRID_EXPORT_POWER)
                    or self.entity_map.get(ROLE_GRID_POWER)
                ),
                "battery_power_entity": self.entity_map.get(ROLE_BATTERY_POWER)
                if include_battery_flow
                else None,
            },
        }

        house_base_load_w = house_load_w
        if self.options.get(
            CONF_HOUSE_LOAD_INCLUDES_EV,
            DEFAULTS[CONF_HOUSE_LOAD_INCLUDES_EV],
        ) and self.entity_map.get(ROLE_EV_CHARGING_POWER):
            if house_load_w is None or ev_charging_w is None:
                house_base_load_w = None
            else:
                house_base_load_w = max(0.0, house_load_w - ev_charging_w)

        if grid_power_signed_w is not None and grid_status == "ok":
            self.history.record_grid_sample(now, grid_power_signed_w)

        learning_sample_added = False
        if now.timestamp() - self._last_learning_sample >= LEARNING_SAMPLE_SECONDS:
            self.history.add_learning_sample(
                {
                    "timestamp": now.isoformat(),
                    "house_load_w": house_base_load_w,
                    "total_house_load_w": house_load_w,
                    "pv_power_w": pv_power_w,
                    "ev_charging_power_w": ev_charging_w,
                    # ID.4 SoC is excluded; odometer is used only for mobility learning.
                    # Mobility labels use GO-E plug events plus odometer deltas.
                    "ev_odometer_km": ev_odometer_km,
                    "ev_odometer_updated_at": ev_odometer_updated_at,
                    "ev_odometer_age_seconds": ev_odometer_age_seconds,
                    "ev_connected": ev_connected,
                    "ev_connected_age_seconds": ev_connected_age_seconds,
                    "battery_soc_pct": battery_soc,
                    "normalization_version": 4,
                }
            )
            self._last_learning_sample = now.timestamp()
            learning_sample_added = True

        # Calculate mobility evidence independently of Monitor/Shadow/Active.
        if (
            self._mobility_learning_cache is None
            or learning_sample_added
            or mobility_sample_added
            or now.timestamp() - self._last_mobility_learning_calculation
            >= LEARNING_SAMPLE_SECONDS
        ):
            self._mobility_learning_cache = infer_next_trip_plan(
                self.history.mobility_samples,
                now=now,
                timezone_name=self.hass.config.time_zone or "UTC",
                buffer_pct=float(self.options.get("ev_target_soc_buffer_pct", 5.0)),
            )
            self._last_mobility_learning_calculation = now.timestamp()

        timezone_name = self.hass.config.time_zone or "UTC"
        try:
            zone = ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, TypeError):
            zone = ZoneInfo("UTC")
        self._schedule_special_day_calendar_refresh(now, timezone_name)

        # The metering coordinator never waits for a network forecast request.
        # It publishes the last complete forecast and schedules refreshes separately.
        pv_forecast = self._pv_forecast_result
        battery_soc_age_seconds = diagnostics.get(ROLE_BATTERY_SOC, {}).get(
            "age_seconds"
        )
        retrieved_at = pv_forecast.get("pv_forecast_retrieved_at")
        try:
            if isinstance(retrieved_at, datetime):
                retrieved_stamp = retrieved_at
            elif isinstance(retrieved_at, str):
                retrieved_stamp = datetime.fromisoformat(
                    retrieved_at.replace("Z", "+00:00")
                )
            else:
                retrieved_stamp = None
            if retrieved_stamp is not None:
                if retrieved_stamp.tzinfo is None:
                    retrieved_stamp = retrieved_stamp.replace(tzinfo=UTC)
                pv_forecast_age_seconds = (
                    now - retrieved_stamp.astimezone(UTC)
                ).total_seconds()
                if pv_forecast_age_seconds < -60:
                    pv_forecast_age_seconds = None
                else:
                    pv_forecast_age_seconds = max(0.0, pv_forecast_age_seconds)
            else:
                pv_forecast_age_seconds = None
        except (TypeError, ValueError, OverflowError):
            pv_forecast_age_seconds = None

        newly_verified_forecasts = self.history.verify_pv_forecasts(now)
        pv_forecast_metrics = self.history.pv_forecast_metrics()
        verified_forecast_count = sum(
            item.get("actual_w") is not None for item in self.history.pv_forecasts
        )
        await self.history.async_save()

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

        # Earlier releases allowed total inverter AC output and an optional
        # battery-flow correction. Do not mix those samples with the PV-generator
        # balance used from normalization version 4 onward.
        clean_samples = [
            sample
            for sample in self.history.samples
            if sample.get("normalization_version") == 4
        ]
        latest_total_load_age_seconds = _latest_total_load_sample_age_seconds(
            clean_samples,
            now=now,
            house_load_includes_ev=bool(
                self.options.get(
                    CONF_HOUSE_LOAD_INCLUDES_EV,
                    DEFAULTS[CONF_HOUSE_LOAD_INCLUDES_EV],
                )
            ),
        )
        # A stored sample can be useful for PV verification even when the
        # household-load balance was unavailable. Count/train only valid loads.
        valid_learning_samples = []
        for sample in clean_samples:
            value = sample.get("house_load_w")
            try:
                numeric_value = float(value)
            except (TypeError, ValueError):
                continue
            if value is not None and isfinite(numeric_value) and 0 <= numeric_value <= 100_000:
                valid_learning_samples.append(sample)

        learning_profiles = [
            profile
            for profile in self.history.load_profiles
            if profile.get("normalization_version") == 4
        ]
        if not learning_profiles:
            # Upgrade fallback: use retained raw observations until compact
            # quarter-hour profiles have been accumulated after installation.
            learning_profiles = valid_learning_samples

        house_load_includes_ev = bool(
            self.options.get(
                CONF_HOUSE_LOAD_INCLUDES_EV,
                DEFAULTS[CONF_HOUSE_LOAD_INCLUDES_EV],
            )
        )
        total_load_samples = []
        for sample in learning_profiles:
            total_value = sample.get("total_house_load_w")
            if total_value is None and not house_load_includes_ev:
                total_value = sample.get("house_load_w")
            try:
                numeric_total = float(total_value)
            except (TypeError, ValueError, OverflowError):
                continue
            if (
                total_value is not None
                and isfinite(numeric_total)
                and 0 <= numeric_total <= 100_000
            ):
                total_load_samples.append({**sample, "house_load_w": numeric_total})

        if (
            self._load_forecast_cache is None
            or self._total_load_forecast_cache is None
            or now.timestamp() - self._last_load_forecast_calculation
            >= LEARNING_SAMPLE_SECONDS
        ):
            state = self.options.get(
                CONF_AUSTRIAN_STATE, DEFAULTS[CONF_AUSTRIAN_STATE]
            )
            base_job = partial(
                predict_quarter_hour_load,
                learning_profiles,
                now,
                slots=672,
                timezone_name=timezone_name,
                retention_days=730,
                state=state,
                calendar_days_off=self._holiday_calendar_days_off,
            )
            total_job = partial(
                predict_quarter_hour_load,
                total_load_samples,
                now,
                slots=672,
                timezone_name=timezone_name,
                retention_days=730,
                state=state,
                calendar_days_off=self._holiday_calendar_days_off,
            )
            self._load_forecast_cache, self._total_load_forecast_cache = await asyncio.gather(
                self.hass.async_add_executor_job(base_job),
                self.hass.async_add_executor_job(total_job),
            )
            self._last_load_forecast_calculation = now.timestamp()

        load_forecast = self._load_forecast_cache or []
        total_load_forecast = self._total_load_forecast_cache or []
        first_hour_forecasts = load_forecast[:4]
        if len(first_hour_forecasts) == 4:
            next_hour = round(
                sum(float(item["power_w"]) for item in first_hour_forecasts) / 4,
                1,
            )
            next_hour_p10 = round(
                sum(float(item["p10_w"]) for item in first_hour_forecasts) / 4,
                1,
            )
            next_hour_p90 = round(
                sum(float(item["p90_w"]) for item in first_hour_forecasts) / 4,
                1,
            )
            learning_confidence = round(
                min(float(item["confidence_pct"]) for item in first_hour_forecasts),
                1,
            )
            learning_support_days = min(
                int(item["support_days"]) for item in first_hour_forecasts
            )
            statuses = {str(item["status"]) for item in first_hour_forecasts}
            if statuses == {"established"}:
                learning_status = "established"
            elif "warming_up" in statuses:
                learning_status = "warming_up"
            else:
                learning_status = "learning"
            sources = {str(item["source"]) for item in first_hour_forecasts}
            learning_source = next(iter(sources)) if len(sources) == 1 else "mixed_sources"
        else:
            next_hour = None
            next_hour_p10 = None
            next_hour_p90 = None
            learning_confidence = None
            learning_support_days = 0
            learning_status = "warming_up"
            learning_source = None

        profile_24h = load_forecast[:96]
        profile_72h = aggregate_load_forecast(
            load_forecast[:288], timezone_name=timezone_name, bucket="hour"
        )
        profile_7d = aggregate_load_forecast(
            load_forecast[:672], timezone_name=timezone_name, bucket="day"
        )
        total_profile_24h = total_load_forecast[:96]
        total_profile_72h = aggregate_load_forecast(
            total_load_forecast[:288], timezone_name=timezone_name, bucket="hour"
        )
        total_profile_7d = aggregate_load_forecast(
            total_load_forecast[:672], timezone_name=timezone_name, bucket="day"
        )
        learning_history_days = 0
        profile_dates = []
        for profile in learning_profiles:
            try:
                profile_dates.append(
                    datetime.fromisoformat(
                        str(profile["timestamp"]).replace("Z", "+00:00")
                    ).astimezone(zone).date()
                )
            except (KeyError, TypeError, ValueError):
                continue
        if profile_dates:
            learning_history_days = (max(profile_dates) - min(profile_dates)).days + 1

        # Re-anchor cached PV points to this cycle's quarter-hour boundary so
        # PV and learned load profiles share the same rolling dispatch horizon.
        dispatch_load_forecasts = reanchor_load_dispatch_profile(
            total_load_forecast,
            now=now,
            slots=288,
        )
        # The economic optimiser still acts on the next 24 hours, while the
        # reserve allocator uses the same aligned sources out to three days.
        # House-only load is intentional: future EV demand is handled by the
        # mobility planner and must not inflate the home's storage requirement.
        storage_house_load_forecasts = reanchor_load_dispatch_profile(
            load_forecast,
            now=now,
            slots=288,
        )
        dispatch_pv_profile = self.forecast_provider.dispatch_profile(
            now=now, slots=288
        )

        grid_limit = float(
            self.options.get(CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW])
        )
        margin = float(
            self.options.get(CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT])
        )
        quarter_import_metrics = self.history.current_quarter_metrics(now)
        projected_quarter_import_kw = quarter_import_metrics.get("projected_import_kw")
        projected_quarter_net_import_kw = quarter_import_metrics.get(
            "projected_net_import_kw"
        )
        quarter_import_headroom_kw = (
            round(grid_limit - float(projected_quarter_import_kw), 3)
            if projected_quarter_import_kw is not None
            else None
        )
        mode = self.options.get(CONF_MODE, DEFAULTS[CONF_MODE])
        planning_enabled = self.options.get(
            CONF_SHADOW_ECONOMICS_ENABLED,
            DEFAULTS[CONF_SHADOW_ECONOMICS_ENABLED],
        ) or (
            mode == MODE_ACTIVE
            and self.options.get(
                CONF_GLOBAL_OPTIMIZER_ENABLED,
                DEFAULTS[CONF_GLOBAL_OPTIMIZER_ENABLED],
            )
        )
        if not planning_enabled:
            self._shadow_dispatch_plan = {
                "status": "disabled",
                "reason": (
                    "Enable the Shadow economic schedule or the Active global optimizer "
                    "in the HEMS options."
                ),
            }
        elif mode not in {MODE_SHADOW, MODE_ACTIVE}:
            self._shadow_dispatch_plan = {
                "status": "monitor_only",
                "reason": (
                    "Switch to Shadow mode to calculate a non-binding "
                    "economic schedule."
                ),
            }
        elif battery_soc is None:
            self._shadow_dispatch_plan = {
                "status": "battery_soc_unavailable",
                "reason": "A valid battery state-of-charge sensor is required.",
            }
            self._last_shadow_dispatch_calculation = 0.0
        elif (
            battery_soc_age_seconds is None
            or battery_soc_age_seconds > MAX_DISPATCH_SOC_AGE_SECONDS
        ):
            self._shadow_dispatch_plan = {
                "status": "battery_soc_stale",
                "reason": "Battery SoC must be updated within the previous 15 minutes.",
                "battery_soc_age_seconds": battery_soc_age_seconds,
            }
            self._last_shadow_dispatch_calculation = 0.0
        elif latest_total_load_age_seconds is None:
            self._shadow_dispatch_plan = {
                "status": "load_data_age_unavailable",
                "reason": "A timestamped, valid total-household-load sample is required.",
            }
            self._last_shadow_dispatch_calculation = 0.0
        elif latest_total_load_age_seconds > MAX_DISPATCH_LOAD_SAMPLE_AGE_SECONDS:
            self._shadow_dispatch_plan = {
                "status": "load_data_stale",
                "reason": "The latest valid household-load sample is older than one hour.",
                "load_data_age_seconds": round(latest_total_load_age_seconds),
            }
            self._last_shadow_dispatch_calculation = 0.0
        elif pv_forecast_age_seconds is None:
            self._shadow_dispatch_plan = {
                "status": "pv_forecast_age_unavailable",
                "reason": "The PV forecast retrieval time is unavailable.",
            }
            self._last_shadow_dispatch_calculation = 0.0
        elif pv_forecast_age_seconds > MAX_DISPATCH_PV_FORECAST_AGE_SECONDS:
            self._shadow_dispatch_plan = {
                "status": "pv_forecast_stale",
                "reason": "The PV forecast is older than six hours.",
                "pv_forecast_age_seconds": round(pv_forecast_age_seconds),
            }
            self._last_shadow_dispatch_calculation = 0.0
        elif now.timestamp() - self._last_shadow_dispatch_calculation >= 60:
            # Reuse the separately learned total-load profile, including EV demand.
            load_profile = [
                {
                    "datetime": item.get("datetime"),
                    "watts": item.get("power_w"),
                    "p10_w": item.get("p10_w"),
                    "p90_w": item.get("p90_w"),
                    "confidence_pct": item.get("confidence_pct"),
                }
                for item in dispatch_load_forecasts
            ]
            dispatch_generation = self._shadow_dispatch_generation
            dispatch_job = partial(
                optimize_battery_dispatch,
                load_profile,
                dispatch_pv_profile,
                battery_soc_pct=battery_soc,
                battery_soc_age_seconds=battery_soc_age_seconds,
                load_data_age_seconds=latest_total_load_age_seconds,
                pv_forecast_age_seconds=pv_forecast_age_seconds,
                battery_capacity_kwh=self.options.get(CONF_BATTERY_CAPACITY, 0.0),
                max_charge_kw=self.options.get(CONF_BATTERY_MAX_CHARGE, 0.0),
                max_discharge_kw=self.options.get(CONF_BATTERY_MAX_DISCHARGE, 0.0),
                reserve_soc_pct=self.options.get(
                    CONF_BATTERY_RESERVE_SOC, DEFAULTS[CONF_BATTERY_RESERVE_SOC]
                ),
                round_trip_efficiency_pct=self.options.get(
                    CONF_BATTERY_ROUND_TRIP_EFFICIENCY,
                    DEFAULTS[CONF_BATTERY_ROUND_TRIP_EFFICIENCY],
                ),
                import_price_eur_kwh=self.options.get(CONF_IMPORT_ENERGY_PRICE, 0.0),
                export_price_eur_kwh=self.options.get(CONF_EXPORT_COMPENSATION, 0.0),
                variable_grid_fee_eur_kwh=self.options.get(CONF_VARIABLE_GRID_FEE, 0.0),
                battery_wear_cost_eur_kwh=self.options.get(
                    CONF_BATTERY_WEAR_COST, DEFAULTS[CONF_BATTERY_WEAR_COST]
                ),
                grid_import_target_kw=grid_limit * (1.0 - margin / 100.0),
            )
            try:
                dispatch_result = await self.hass.async_add_executor_job(dispatch_job)
                if dispatch_generation == self._shadow_dispatch_generation:
                    self._shadow_dispatch_plan = dispatch_result
                else:
                    self._shadow_dispatch_plan = {
                        "status": "settings_changed",
                        "reason": (
                            "The settings changed during calculation; "
                            "the old result was discarded."
                        ),
                    }
            except Exception:  # noqa: BLE001 - keep planner failure away from telemetry
                _LOGGER.exception("HEMS Shadow economic planning failed")
                if dispatch_generation == self._shadow_dispatch_generation:
                    self._shadow_dispatch_plan = {
                        "status": "optimizer_error",
                        "reason": "The economic planner failed; no plan was published.",
                    }
            self._last_shadow_dispatch_calculation = now.timestamp()
        recommendation = (
            shadow_peak_recommendation(
                ev_charging_power_w=ev_charging_w,
                grid_limit_kw=grid_limit,
                safety_margin_pct=margin,
                battery_soc_pct=battery_soc,
                projected_quarter_import_kw=projected_quarter_import_kw,
            )
            if mode in {MODE_SHADOW, MODE_ACTIVE}
            else {
                "action": "monitor_only",
                "reason": "Monitor mode collects data without calculating recommendations.",
                "headroom_kw": None,
            }
        )

        mapped_count = sum(bool(entity_id) for entity_id in self.entity_map.values()) + int(
            bool(battery_standby_entity)
        )
        mapped_diagnostics = [
            item for item in diagnostics.values() if item.get("entity_id")
        ]
        healthy_count = sum(
            item.get("status") in {"ok", "standby_zero"} for item in mapped_diagnostics
        )
        issue_count = sum(
            item.get("status") not in {"ok", "standby_zero"}
            for item in mapped_diagnostics
        )

        if grid_status == "ok":
            if house_load_status == "derived":
                setup_status = "ready_for_monitoring"
            elif house_load_status == "waiting_for_battery_power":
                setup_status = "grid_ready_waiting_for_battery_power"
            elif house_load_status == "invalid_energy_balance":
                setup_status = "house_load_balance_invalid"
            else:
                setup_status = "grid_ready_waiting_for_inverter"
            data_quality_status = (
                "warning" if issue_count or house_load_status != "derived" else "good"
            )
        else:
            setup_status = (
                "grid_sensor_not_mapped"
                if grid_status == "unmapped"
                else f"grid_sensor_{grid_status}"
            )
            data_quality_status = "critical"

        optimizer_status = (
            "monitor_only"
            if mode not in {MODE_SHADOW, MODE_ACTIVE}
            else (
                "waiting_for_valid_grid_sensor"
                if grid_import_w is None
                else "shadow_recommendation_calculated"
            )
        )
        available = {
            role: diagnostics.get(role, {}).get("status") in {"ok", "standby_zero"}
            for role in ENTITY_ROLES
        }
        if battery_standby_entity:
            available["battery_standby"] = battery_standby_status == "ok"
        available[ROLE_BATTERY_POWER] = battery_power_mode != "unavailable"
        available[ROLE_HOUSE_LOAD_POWER] = house_load_w is not None

        self._schedule_pv_forecast_refresh(now, timezone_name)

        result = {
            "updated_at": now.isoformat(),
            "update_count": self._update_count,
            "entity_map": dict(self.entity_map),
            "discovered": dict(self.discovered),
            "available": available,
            "role_diagnostics": diagnostics,
            "sensor_age_seconds": {
                role: item.get("age_seconds") for role, item in diagnostics.items()
            },
            "mapped_sensor_count": mapped_count,
            "healthy_sensor_count": healthy_count,
            "sensor_issue_count": issue_count,
            "data_quality_status": data_quality_status,
            "optimizer_status": optimizer_status,
            "raw": raw,
            "units": units,
            "grid_power_w": grid_power_signed_w,
            "grid_import_power_w": grid_import_w,
            "grid_export_power_w": grid_export_w,
            "grid_power_source": grid_source,
            "pv_power_w": pv_power_w,
            "pv_energy_total_kwh": normalized.get(ROLE_PV_ENERGY_TOTAL),
            "house_load_power_w": house_load_w,
            "house_base_load_power_w": house_base_load_w,
            "battery_soc_pct": battery_soc,
            "battery_power_w": battery_power_w,
            "battery_power_mode": battery_power_mode,
            "battery_standby": battery_standby_state,
            "battery_standby_age_seconds": (
                round(battery_standby_age_seconds, 1)
                if battery_standby_age_seconds is not None
                else None
            ),
            "battery_charge_power_w": (
                max(0.0, battery_power_w) if battery_power_w is not None else None
            ),
            "battery_discharge_power_w": (
                max(0.0, -battery_power_w) if battery_power_w is not None else None
            ),
            "ev_connected_state_age_seconds": ev_connected_age_seconds,
            "ev_connected_updated_at": ev_connected_updated_at,
            "ev_odometer_km": ev_odometer_km,
            "ev_odometer_updated_at": ev_odometer_updated_at,
            "ev_odometer_age_seconds": ev_odometer_age_seconds,
            "ev_odometer_status": ev_odometer_status,
            "ev_planning_soc_pct": ev_planning_soc_pct,
            "ev_planning_soc_updated_at": ev_planning_soc_updated_at,
            "ev_planning_soc_age_seconds": ev_planning_soc_age_seconds,
            "ev_planning_soc_status": ev_planning_soc_status,
            "mobility_learning": dict(self._mobility_learning_cache or {}),
            "ev_charging_power_w": ev_charging_w,
            # Keep mapped external forecasts separate from the HEMS PV model.
            "pv_forecast_today_kwh": normalized.get(ROLE_PV_FORECAST_TODAY),
            "pv_forecast_tomorrow_kwh": normalized.get(ROLE_PV_FORECAST_TOMORROW),
            "pv_model_forecast_today_kwh": pv_forecast.get("pv_forecast_today_kwh"),
            "pv_model_forecast_tomorrow_kwh": pv_forecast.get("pv_forecast_tomorrow_kwh"),
            "pv_model_forecast_today_p10_kwh": pv_forecast.get("pv_forecast_today_p10_kwh"),
            "pv_model_forecast_today_p90_kwh": pv_forecast.get("pv_forecast_today_p90_kwh"),
            "pv_model_forecast_tomorrow_p10_kwh": pv_forecast.get("pv_forecast_tomorrow_p10_kwh"),
            "pv_model_forecast_tomorrow_p90_kwh": pv_forecast.get("pv_forecast_tomorrow_p90_kwh"),
            "pv_forecast_today_coverage_pct": pv_forecast.get("pv_forecast_today_coverage_pct"),
            "pv_forecast_tomorrow_coverage_pct": pv_forecast.get(
                "pv_forecast_tomorrow_coverage_pct"
            ),
            "pv_forecast_next_hour_w": pv_forecast.get("pv_forecast_next_hour_w"),
            "pv_forecast_next_hour_coverage_pct": pv_forecast.get(
                "pv_forecast_next_hour_coverage_pct"
            ),
            "pv_forecast_source": pv_forecast.get("pv_forecast_source", "unavailable"),
            "pv_forecast_status": pv_forecast.get("pv_forecast_status", "unavailable"),
            "pv_forecast_attribution": pv_forecast.get("pv_forecast_attribution"),
            "pv_forecast_error": pv_forecast.get("pv_forecast_error"),
            "pv_forecast_weather_diagnostics": pv_forecast.get(
                "pv_forecast_weather_diagnostics", {}
            ),
            "pv_forecast_points": pv_forecast.get("pv_forecast_points", 0),
            "pv_forecast_has_confidence_band": pv_forecast.get(
                "pv_forecast_has_confidence_band", False
            ),
            "pv_forecast_retrieved_at": pv_forecast.get("pv_forecast_retrieved_at"),
            "pv_forecast_age_seconds": pv_forecast_age_seconds,
            "load_forecast_sample_age_seconds": latest_total_load_age_seconds,
            "pv_forecast_profile_24h": pv_forecast.get("pv_forecast_profile_24h", []),
            "pv_forecast_storage_profile_72h": dispatch_pv_profile,
            "learning_house_load_storage_profile_72h": storage_house_load_forecasts,
            "pv_forecast_evaluated_at": now.isoformat(),
            "pv_forecast_verified_count": verified_forecast_count,
            "pv_forecast_newly_verified_count": newly_verified_forecasts,
            "pv_forecast_verification_metrics": pv_forecast_metrics,
            "current_quarter_import_kw": quarter_import_metrics.get("average_import_kw"),
            "projected_quarter_import_kw": projected_quarter_import_kw,
            "projected_quarter_net_import_kw": projected_quarter_net_import_kw,
            "quarter_import_status": quarter_import_metrics.get("status"),
            "quarter_import_elapsed_pct": quarter_import_metrics.get("interval_elapsed_pct"),
            "quarter_import_elapsed_seconds": quarter_import_metrics.get("elapsed_seconds"),
            "quarter_import_headroom_kw": quarter_import_headroom_kw,
            "quarter_import_sample_count": quarter_import_metrics.get("sample_count"),
            "quarter_import_last_sample_age_seconds": quarter_import_metrics.get(
                "last_sample_age_seconds"
            ),
            "quarter_import_max_sample_gap_seconds": quarter_import_metrics.get(
                "max_sample_gap_seconds"
            ),
            "monthly_peak_import_kw": peak,
            "learned_house_load_next_hour_w": next_hour,
            "learned_house_load_next_hour_p10_w": next_hour_p10,
            "learned_house_load_next_hour_p90_w": next_hour_p90,
            "learning_confidence_pct": learning_confidence,
            "learning_status": learning_status,
            "learning_source": learning_source,
            "learning_support_days": learning_support_days,
            "learning_load_profile_24h": [
                {
                    "datetime": item.get("datetime"),
                    "watts": item.get("power_w"),
                    "p10_w": item.get("p10_w"),
                    "p90_w": item.get("p90_w"),
                    "confidence_pct": item.get("confidence_pct"),
                    "support_days": item.get("support_days"),
                    "source": item.get("source"),
                    "day_class": item.get("day_class"),
                    "season": item.get("season"),
                    "holiday_name": item.get("holiday_name"),
                }
                for item in profile_24h
            ],
            "learning_load_profile_72h": profile_72h,
            "learning_load_profile_7d": profile_7d,
            "learning_total_load_profile_24h": [
                {
                    "datetime": item.get("datetime"),
                    "watts": item.get("power_w"),
                    "p10_w": item.get("p10_w"),
                    "p90_w": item.get("p90_w"),
                    "confidence_pct": item.get("confidence_pct"),
                    "support_days": item.get("support_days"),
                    "source": item.get("source"),
                }
                for item in total_profile_24h
            ],
            "learning_total_load_profile_72h": total_profile_72h,
            "learning_total_load_profile_7d": total_profile_7d,
            "learning_forecast_72h_kwh": (
                round(sum(float(item["energy_kwh"]) for item in profile_72h), 3)
                if len(profile_72h) >= 70
                else None
            ),
            "learning_forecast_7d_kwh": (
                round(sum(float(item["energy_kwh"]) for item in profile_7d), 3)
                if len(profile_7d) >= 6
                else None
            ),
            "learned_house_load_next_72h_kwh": (
                round(sum(float(item["energy_kwh"]) for item in profile_72h), 3)
                if len(profile_72h) >= 70
                else None
            ),
            "learned_house_load_next_7d_kwh": (
                round(sum(float(item["energy_kwh"]) for item in profile_7d), 3)
                if len(profile_7d) >= 6
                else None
            ),
            "learned_total_house_load_next_72h_kwh": (
                round(
                    sum(float(item["energy_kwh"]) for item in total_profile_72h), 3
                )
                if len(total_profile_72h) >= 70
                else None
            ),
            "learned_total_house_load_next_7d_kwh": (
                round(
                    sum(float(item["energy_kwh"]) for item in total_profile_7d), 3
                )
                if len(total_profile_7d) >= 6
                else None
            ),
            "learning_history_days": learning_history_days,
            "learning_history_intervals": len(learning_profiles),
            "learning_calendar_state": self.options.get(
                CONF_AUSTRIAN_STATE, DEFAULTS[CONF_AUSTRIAN_STATE]
            ),
            "learning_calendar_status": self._holiday_calendar_status,
            "learning_calendar_error": self._holiday_calendar_error,
            "learned_samples": len(valid_learning_samples),
            "shadow_energy_plan_status": self._shadow_dispatch_plan.get("status"),
            "shadow_energy_plan_reason": self._shadow_dispatch_plan.get("reason"),
            "shadow_energy_plan": self._shadow_dispatch_plan,
            "shadow_energy_cost_baseline_eur": self._shadow_dispatch_plan.get(
                "baseline_energy_cost_eur"
            ),
            "shadow_energy_cost_optimized_eur": self._shadow_dispatch_plan.get(
                "optimized_total_cost_eur"
            ),
            "shadow_energy_cost_savings_eur": self._shadow_dispatch_plan.get(
                "estimated_savings_eur"
            ),
            "shadow_battery_charge_energy_kwh": self._shadow_dispatch_plan.get(
                "battery_charge_energy_kwh"
            ),
            "shadow_battery_discharge_energy_kwh": self._shadow_dispatch_plan.get(
                "battery_discharge_energy_kwh"
            ),
            "shadow_energy_peak_grid_import_kw": self._shadow_dispatch_plan.get(
                "peak_grid_import_kw"
            ),
            "shadow_battery_terminal_soc_pct": self._shadow_dispatch_plan.get(
                "battery_soc_end_pct"
            ),
            "completed_quarter_hours": len(self.history.intervals),
            "grid_limit_kw": grid_limit,
            "safety_margin_pct": margin,
            "global_optimizer_enabled": bool(
                self.options.get(CONF_GLOBAL_OPTIMIZER_ENABLED, False)
            ),
            "mode": mode,
            "shadow_recommendation": recommendation,
            "last_action": recommendation.get("action"),
            "last_action_reason": recommendation.get("reason"),
            "setup_status": setup_status,
            "grid_status": grid_status,
        }
        result["control_status"] = await self.control_adapter.async_apply(result, now)
        return result
