"""Guarded Home Assistant adapters for native go-e and Fronius controls."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from math import ceil, floor, isfinite
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)

from .const import (
    BATTERY_STANDBY_MAX_AGE_SECONDS,
    CONF_BATTERY_CAPACITY,
    CONF_BATTERY_MAX_CHARGE,
    CONF_BATTERY_MAX_DISCHARGE,
    CONF_BATTERY_PROTECT_SOC_PCT,
    CONF_BATTERY_RESERVE_SOC,
    CONF_BATTERY_ROUND_TRIP_EFFICIENCY,
    CONF_BATTERY_SAVER_DISCHARGE_PCT,
    CONF_BATTERY_STANDBY_ENTITY,
    CONF_EV_BASELINE_SOC_PCT,
    CONF_EV_BATTERY_CAPACITY_KWH,
    CONF_EV_CHARGING_EFFICIENCY_PCT,
    CONF_EV_CHARGING_PHASES,
    CONF_EV_CONNECTED_ENTITY,
    CONF_EV_CONSUMPTION_KWH_PER_100KM,
    CONF_EV_MAX_CHARGING_CURRENT_A,
    CONF_EV_SCHEDULE_LEAD_HOURS,
    CONF_EV_TARGET_SOC_BUFFER_PCT,
    CONF_FRONIUS_CHARGE_LIMIT_ENTITY,
    CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY,
    CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY,
    CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY,
    CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY,
    CONF_GLOBAL_OPTIMIZER_ENABLED,
    CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY,
    CONF_GOE_CURRENT_LIMIT_ENTITY,
    CONF_GOE_ENERGY_TARGET_ENTITY,
    CONF_GOE_LOGIC_MODE_ENTITY,
    CONF_GOE_PHASE_MODE_ENTITY,
    CONF_GOE_PV_SURPLUS_SWITCH_ENTITY,
    CONF_GOE_STOP_TIME_ENTITY,
    CONF_GRID_LIMIT_KW,
    CONF_MODE,
    CONF_SAFETY_MARGIN_PCT,
    DEFAULTS,
    EV_SOC_PLANNING_MAX_AGE_SECONDS,
    MODE_ACTIVE,
)
from .hem_core.control import (
    normalize_number_setpoint,
    plan_ev_baseline_recovery,
    plan_ev_charge_with_phase_control,
    recommend_battery_discharge_limit,
)
from .hem_core.global_optimizer import (
    fronius_limit_percentage,
    house_load_discharge_cap_kw,
    recommend_global_dispatch,
)
from .hem_core.mobility import (
    infer_next_trip_plan,
    required_ev_charge_shortfall_ac_wh,
    required_trip_charge_energy_wh,
    stop_time_seconds,
)

_LOGGER = logging.getLogger(__name__)
GOE_DOMAIN = "goecharger_api2"
GOE_PV_DATA_SERVICE = "set_pv_data"
GOE_PV_DATA_INTERVAL_SECONDS = 4.0
EV_CONNECTION_MAX_AGE_SECONDS = 120
GOE_GRID_SAMPLE_MAX_AGE_SECONDS = 30
GOE_WRITE_VERIFY_TIMEOUT_SECONDS = 3.0
GOE_SESSION_ENERGY_MAX_AGE_SECONDS = 120
EV_CHARGING_POWER_MAX_AGE_SECONDS = 60
GOE_CHARGE_ENERGY_LIMIT_ROLE = "goe_charge_energy_limit"
GOE_EV_PV_FORCE_STATE_ROLE = "goe_ev_pv_force_state"
GOE_LMO_DEFAULT = "3"
GOE_LMO_ECO = "4"
GOE_LMO_NEXT_TRIP = "5"
BASELINE_RESTORE_PRIORITY = {
    "goe_energy_target": 10,
    GOE_CHARGE_ENERGY_LIMIT_ROLE: 15,
    "goe_stop_time": 20,
    "goe_current_limit": 30,
    "goe_phase_mode": 40,
    "goe_pv_surplus": 50,
    "goe_allow_pause": 60,
    "goe_logic_mode": 70,
    GOE_EV_PV_FORCE_STATE_ROLE: 72,
    "fronius_charge_limit": 75,
    "fronius_charge_limit_switch": 76,
    "fronius_discharge_limit": 80,
    "fronius_discharge_limit_switch": 81,
}


def _goe_reserve_first_confirmed(
    requested: bool, allocation: dict[str, Any] | None
) -> bool:
    """Require a confirmed native GO-E Force State hold for reserve-first."""
    return bool(
        requested
        and isinstance(allocation, dict)
        and allocation.get("status") == "held"
    )


def _goe_control_result_is_confirmed(result: dict[str, Any]) -> bool:
    """Accept only a complete GO-E control result with no unmet priority request."""
    confirmed_statuses = {
        "eco",
        "automatic_stop",
        "default_charge",
        "default_charge_target_reached",
        "default_charge_waiting_for_energy",
    }
    if result.get("status") not in confirmed_statuses:
        return False
    if result.get("ev_pv_reserve_first_requested") and not result.get(
        "ev_pv_reserve_first"
    ):
        return False
    return True


def _goe_force_state_failure_requires_abort(
    allocation: dict[str, Any] | None,
) -> bool:
    """Abort when Force State restoration is pending or ownership is uncertain."""
    if not isinstance(allocation, dict):
        return True
    status = allocation.get("status")
    return status in {
        "restore_failed",
        "release_waiting_for_entity",
        "baseline_recovery_blocked",
    } or (status == "write_failed" and bool(allocation.get("managed")))


def _state_age_seconds(stamp: datetime | None, now: datetime) -> float | None:
    """Return a safe age; reject timestamps more than one minute in the future."""
    if stamp is None:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=now.tzinfo or UTC)
    age = (now - stamp).total_seconds()
    if age < -60:
        return None
    return max(0.0, age)


def _native_state_is_fresh(state, *, maximum_age_seconds: int = 300) -> bool:
    """Require a timestamped native state before treating it as a live capability or readback."""
    if state is None:
        return False
    stamp = (
        getattr(state, "last_reported", None)
        or getattr(state, "last_updated", None)
        or getattr(state, "last_changed", None)
    )
    age = _state_age_seconds(stamp, datetime.now(UTC))
    return age is not None and age <= maximum_age_seconds


def _boolean_state(
    hass: HomeAssistant, entity_id: str | None, now: datetime
) -> tuple[bool | None, float | None]:
    """Read a fresh binary sensor state and its age."""
    if not entity_id:
        return None, None
    state = hass.states.get(entity_id)
    if state is None or state.state not in {"on", "off"}:
        return None, None
    stamp = getattr(state, "last_reported", None) or state.last_updated or state.last_changed
    age = _state_age_seconds(stamp, now)
    if age is None:
        return None, None
    if age > EV_CONNECTION_MAX_AGE_SECONDS:
        return None, age
    return state.state == "on", age


class HEMSControlAdapter:
    """Own only the mapped go-e/Fronius setpoints while active control is enabled."""

    def __init__(self, hass: HomeAssistant, coordinator) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.history = coordinator.history
        self.options = coordinator.options
        self._baseline_lock = asyncio.Lock()
        self._apply_lock = asyncio.Lock()
        self._shutdown_requested = False
        self._pv_task: asyncio.Task | None = None
        self._pv_unsub = None
        self._pv_last_sent = 0.0
        self._pv_last_error: str | None = None
        self._goe_config_entry_id: str | None = None
        self._goe_energy_limit_entity_id: str | None = None
        self._pv_data_diagnostics: dict[str, Any] = {
            "status": "not_started",
            "reason": "No go-e PV telemetry has been sent yet.",
            "service": f"{GOE_DOMAIN}.{GOE_PV_DATA_SERVICE}",
            "config_entry_id": None,
            "last_attempt_at": None,
            "last_acknowledged_at": None,
            "last_error": None,
            "last_payload": None,
        }
        self._last_fronius_action: dict = {}
        self._last_ev_action: dict = {}
        # Keep the last confirmed mode separate from transient error results.
        self._goe_applied_mode: str | None = None
        self._goe_baseline_restore_pending = False
        self._baseline_recovery_blocked = False
        self._global_dispatch_action: str | None = None
        self._global_dispatch_requested_power_kw: float | None = None
        self._legacy_discharge_status: str | None = None
        self._legacy_discharge_limit_pct: float | None = None
        self._fronius_reference_diagnostics: dict[str, Any] = {
            "status": "not_checked",
            "entity_id": None,
            "reference_power_w": None,
            "age_seconds": None,
            "reason": "Global battery dispatch has not checked the native WChaMax sensor yet.",
        }

    @property
    def baseline_recovery_blocked(self) -> bool:
        """Whether unresolved persisted baselines prevent new device ownership."""
        return self._baseline_recovery_blocked

    def _option(self, key: str, default=None):
        return self.coordinator.options.get(key, default)

    def _control_active(self) -> bool:
        """Return whether the unified operating mode permits device writes."""
        return self._option(CONF_MODE, DEFAULTS[CONF_MODE]) == MODE_ACTIVE

    def _set_pv_data_status(
        self,
        status: str,
        reason: str,
        *,
        now: datetime | None = None,
    ) -> None:
        """Update the operator-facing PV-feed state without losing its last ACK."""
        self._pv_data_diagnostics["status"] = status
        self._pv_data_diagnostics["reason"] = reason
        if now is not None:
            self._pv_data_diagnostics["updated_at"] = now.isoformat()

    def _goe_service_config_id(self) -> tuple[str | None, str | None]:
        """Resolve and validate one physical go-e charger and its config entry."""
        connected_entity = self._option("ev_connected_entity")
        if not connected_entity:
            return None, "Map the go-e vehicle-connected binary sensor before enabling EV control."
        mapped_options = (
            "ev_connected_entity",
            "ev_charging_power_entity",
            CONF_GOE_LOGIC_MODE_ENTITY,
            CONF_GOE_PV_SURPLUS_SWITCH_ENTITY,
            CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY,
            CONF_GOE_PHASE_MODE_ENTITY,
            CONF_GOE_ENERGY_TARGET_ENTITY,
            CONF_GOE_STOP_TIME_ENTITY,
            CONF_GOE_CURRENT_LIMIT_ENTITY,
        )
        mapped_entities = [
            (key, self._option(key))
            for key in mapped_options
            if self._option(key)
        ]
        if not mapped_entities:
            return None, "No go-e control entity is mapped."

        registry = er.async_get(self.hass)
        reference_entry = None
        for _key, entity_id in mapped_entities:
            entity_entry = registry.async_get(entity_id)
            if (
                entity_entry is None
                or entity_entry.platform != GOE_DOMAIN
                or not entity_entry.device_id
                or not entity_entry.config_entry_id
            ):
                return None, (
                    f"{entity_id} is not a registered go-e APIv2 entity with a "
                    "device and config entry."
                )
            if reference_entry is None:
                reference_entry = entity_entry
                continue
            if (
                entity_entry.device_id != reference_entry.device_id
                or entity_entry.config_entry_id != reference_entry.config_entry_id
            ):
                return None, (
                    "Mapped go-e controls do not all belong to the same physical "
                    "charger and APIv2 config entry."
                )
        return reference_entry.config_entry_id, None

    def _pv_telemetry_issue(self, data: dict) -> str | None:
        """Require complete, fresh PV/battery inputs before feeding the EVSE."""
        if not self._option("pv_power_entity"):
            return "Map the PV-generator production sensor before enabling go-e PV control."
        ages = data.get("sensor_age_seconds", {})
        pv_age = ages.get("pv_power")
        if (
            data.get("pv_power_w") is None
            or pv_age is None
            or pv_age > 30
        ):
            return "PV generation is missing, invalid or older than 30 seconds."
        battery_configured = bool(
            self._option("battery_soc_entity")
            or self._option("battery_power_entity")
            or self._option(CONF_BATTERY_STANDBY_ENTITY)
        )
        if battery_configured:
            battery_age = ages.get("battery_power")
            battery_mode = data.get("battery_power_mode", "measured")
            if battery_mode == "verified_standby_zero":
                standby_age = data.get("battery_standby_age_seconds")
                if (
                    not self._option(CONF_BATTERY_STANDBY_ENTITY)
                    or data.get("battery_standby") is not True
                    or standby_age is None
                    or standby_age > BATTERY_STANDBY_MAX_AGE_SECONDS
                    or data.get("battery_power_w") != 0
                ):
                    return (
                        "The 0 W battery fallback is not backed by a fresh "
                        "Fronius battery-standby signal."
                    )
            elif (
                not self._option("battery_power_entity")
                or data.get("battery_power_w") is None
                or battery_age is None
                or battery_age > 60
            ):
                return (
                    "A battery is configured but its live power measurement is missing "
                    "or older than 60 seconds, and standby is not freshly confirmed."
                )
        return None

    def _goe_sibling_entity(self, domain: str, suffix: str) -> str | None:
        """Resolve a sibling APIv2 entity on the exact charger that owns LMO."""
        lmo_id = self._option(CONF_GOE_LOGIC_MODE_ENTITY)
        registry = er.async_get(self.hass)
        lmo_entry = registry.async_get(lmo_id) if lmo_id else None
        if (
            lmo_entry is None
            or lmo_entry.platform != GOE_DOMAIN
            or not lmo_entry.device_id
            or not lmo_entry.config_entry_id
        ):
            return None
        candidates = [
            entry
            for entry in er.async_entries_for_config_entry(
                registry, lmo_entry.config_entry_id
            )
            if entry.platform == GOE_DOMAIN
            and entry.device_id == lmo_entry.device_id
            and entry.domain == domain
            and entry.unique_id.endswith(f"_{suffix}")
        ]
        return candidates[0].entity_id if len(candidates) == 1 else None


    def _recommend_global_dispatch(
        self,
        data: dict,
        now: datetime,
        *,
        ev_control: dict | None,
    ) -> dict | None:
        """Calculate the shared battery/EV allocation without performing writes."""
        if not self._option(
            CONF_GLOBAL_OPTIMIZER_ENABLED,
            DEFAULTS[CONF_GLOBAL_OPTIMIZER_ENABLED],
        ):
            return None

        ages = data.get("sensor_age_seconds", {})
        connected, _connection_age = _boolean_state(
            self.hass, self._option(CONF_EV_CONNECTED_ENTITY), now
        )
        target_soc = float(
            self._option(
                CONF_BATTERY_PROTECT_SOC_PCT,
                DEFAULTS[CONF_BATTERY_PROTECT_SOC_PCT],
            )
        )
        ev_shortfall = None
        if isinstance(ev_control, dict):
            try:
                ev_shortfall = float(
                    ev_control.get(
                        "optimizer_ev_charge_shortfall_wh",
                        ev_control.get("charge_energy_shortfall_wh"),
                    )
                )
            except (TypeError, ValueError, OverflowError):
                ev_shortfall = None
        ev_control_confirmed = not (
            isinstance(ev_control, dict)
            and ev_control.get("ev_control_confirmed") is False
        )
        ev_priority = bool(
            ev_control_confirmed
            and ev_control
            and ev_control.get("source") == "manual_trip"
            and ev_control.get("priority_override")
            and ev_shortfall is not None
            and isfinite(ev_shortfall)
            and ev_shortfall > 100.0
        )
        optimizer_plan = data.get("shadow_energy_plan")
        optimizer_plan_ready = (
            isinstance(optimizer_plan, dict)
            and optimizer_plan.get("status") == "ready"
        )
        previous_ev_reserve_first = (
            bool(ev_control.get("ev_pv_reserve_first"))
            if isinstance(ev_control, dict)
            else bool(self._last_ev_action.get("ev_pv_reserve_first"))
        )
        return recommend_global_dispatch(
            battery_soc_pct=data.get("battery_soc_pct"),
            battery_soc_age_seconds=ages.get("battery_soc"),
            battery_power_w=data.get("battery_power_w"),
            battery_power_age_seconds=ages.get("battery_power"),
            house_base_load_power_w=self._fresh_house_base_load_power_w(
                data, ev_connected=connected
            ),
            load_data_age_seconds=data.get("load_forecast_sample_age_seconds"),
            pv_forecast_age_seconds=data.get("pv_forecast_age_seconds"),
            pv_profile=data.get("pv_forecast_profile_24h", []),
            load_profile=data.get("learning_total_load_profile_24h", []),
            reserve_pv_profile=data.get("pv_forecast_storage_profile_72h", []),
            reserve_house_load_profile=data.get(
                "learning_house_load_storage_profile_72h", []
            ),
            dispatch_plan=optimizer_plan if optimizer_plan_ready else None,
            projected_quarter_import_kw=data.get("projected_quarter_import_kw"),
            quarter_import_status=data.get("quarter_import_status"),
            grid_limit_kw=float(
                self._option(CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW])
            ),
            safety_margin_pct=float(
                self._option(CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT])
            ),
            battery_capacity_kwh=float(
                self._option(CONF_BATTERY_CAPACITY, DEFAULTS[CONF_BATTERY_CAPACITY])
            ),
            max_charge_kw=float(
                self._option(CONF_BATTERY_MAX_CHARGE, DEFAULTS[CONF_BATTERY_MAX_CHARGE])
            ),
            max_discharge_kw=float(
                self._option(
                    CONF_BATTERY_MAX_DISCHARGE,
                    DEFAULTS[CONF_BATTERY_MAX_DISCHARGE],
                )
            ),
            reserve_soc_pct=float(
                self._option(
                    CONF_BATTERY_RESERVE_SOC,
                    DEFAULTS[CONF_BATTERY_RESERVE_SOC],
                )
            ),
            target_soc_pct=target_soc,
            ev_connected=connected,
            ev_charge_shortfall_wh=ev_shortfall,
            ev_priority=ev_priority,
            previous_action=self._global_dispatch_action,
            previous_requested_power_kw=getattr(
                self, "_global_dispatch_requested_power_kw", None
            ),
            battery_round_trip_efficiency_pct=float(
                self._option(
                    CONF_BATTERY_ROUND_TRIP_EFFICIENCY,
                    DEFAULTS[CONF_BATTERY_ROUND_TRIP_EFFICIENCY],
                )
            ),
            previous_ev_pv_reserve_first=previous_ev_reserve_first,
            ev_control_confirmed=(
                bool(ev_control.get("ev_control_confirmed", True))
                if isinstance(ev_control, dict)
                else True
            ),
        )

    async def _apply_goe_ev_pv_priority(
        self,
        *,
        reserve_first: bool,
        schedule_mode: str,
    ) -> dict:
        """Pause the GO-E natively while the Reserva has forecast-driven priority.

        The persistent force-state select is only owned when the same physical
        GO-E charger reports Neutral (0). Existing user Force Off/On states are
        respected. The original state is persisted and restored on release.
        """
        role = GOE_EV_PV_FORCE_STATE_ROLE
        baseline = self.history.control_baselines.get(role)
        enabled = reserve_first and schedule_mode == "eco"
        if not enabled:
            if not isinstance(baseline, dict):
                return {"status": "not_required", "managed": False}
            entity_id = baseline.get("entity_id")
            state = self.hass.states.get(entity_id) if entity_id else None
            if (
                state is None
                or state.state in {"unknown", "unavailable", "none", ""}
                or not _native_state_is_fresh(state)
            ):
                return {
                    "status": "release_waiting_for_entity",
                    "managed": True,
                    "entity_id": entity_id,
                    "reason": (
                        "The GO-E Force State is unavailable or stale; "
                        "its saved native baseline is retained until a fresh "
                        "readback is available."
                    ),
                }
            if str(state.state) != "1":
                self.history.remove_control_baselines({role})
                await self.history.async_save(force=True)
                return {
                    "status": "manual_override",
                    "managed": False,
                    "entity_id": entity_id,
                    "current_force_state": str(state.state),
                    "reason": (
                        "GO-E Force State changed outside HEMS; "
                        "the current value is respected."
                    ),
                }
            restore = await self.async_restore_originals(roles={role})
            if restore.get("failures"):
                return {
                    "status": "restore_failed",
                    "managed": True,
                    "entity_id": entity_id,
                    "restore": restore,
                }
            return {
                "status": "released",
                "managed": False,
                "entity_id": entity_id,
                "restored": restore.get("restored", []),
            }

        entity_id = self._goe_sibling_entity("select", "frc")
        registry = er.async_get(self.hass)
        entry = registry.async_get(entity_id) if entity_id else None
        if (
            entity_id is None
            or entry is None
            or entry.platform != GOE_DOMAIN
            or not entry.device_id
            or not entry.config_entry_id
            or entry.disabled_by is not None
        ):
            return {
                "status": "unavailable",
                "managed": False,
                "reason": (
                    "A unique, enabled native GO-E Force State select is required "
                    "for reserve-first control."
                ),
            }
        state = self.hass.states.get(entity_id)
        options = state.attributes.get("options") if state is not None else None
        if (
            state is None
            or state.state in {"unknown", "unavailable", "none", ""}
            or not isinstance(options, (list, tuple))
            or not {"0", "1", "2"}.issubset({str(option) for option in options})
            or not _native_state_is_fresh(state)
        ):
            saved_hold = isinstance(baseline, dict)
            return {
                "status": (
                    "baseline_recovery_blocked" if saved_hold else "unavailable"
                ),
                "managed": saved_hold,
                "entity_id": entity_id,
                "reason": (
                    "A saved GO-E Force State baseline exists, but its live state "
                    "or options are unavailable or stale. HEMS will not continue "
                    "the EV schedule until the native state can be verified."
                    if saved_hold
                    else (
                        "GO-E Force State does not expose a fresh, valid live "
                        "Neutral/Off/On select."
                    )
                ),
            }

        new_baseline = not isinstance(baseline, dict)
        if new_baseline:
            if str(state.state) != "0":
                return {
                    "status": "manual_override",
                    "managed": False,
                    "entity_id": entity_id,
                    "current_force_state": str(state.state),
                    "reason": (
                        "GO-E Force State is not Neutral; "
                        "HEMS will not override a manual setting."
                    ),
                }
            if not await self._capture_baseline(role, entity_id):
                return {
                    "status": "baseline_unavailable",
                    "managed": False,
                    "entity_id": entity_id,
                    "reason": "The original neutral GO-E Force State could not be persisted.",
                }
            baseline = self.history.control_baselines.get(role)
            if (
                not isinstance(baseline, dict)
                or baseline.get("entity_id") != entity_id
                or baseline.get("domain") != "select"
                or str(baseline.get("value")) != "0"
            ):
                return {
                    "status": "baseline_unavailable",
                    "managed": False,
                    "entity_id": entity_id,
                    "reason": (
                        "The saved GO-E Force State baseline is not "
                        "the expected Neutral value."
                    ),
                }
        else:
            if baseline.get("entity_id") != entity_id:
                return {
                    "status": "baseline_recovery_blocked",
                    "managed": True,
                    "entity_id": entity_id,
                    "reason": (
                        "A saved Force State baseline belongs to a different GO-E "
                        "entity; automatic control is blocked."
                    ),
                }
            if baseline.get("domain") != "select" or str(baseline.get("value")) != "0":
                return {
                    "status": "baseline_recovery_blocked",
                    "managed": True,
                    "entity_id": entity_id,
                    "reason": (
                        "The saved GO-E Force State baseline is invalid; "
                        "automatic control is blocked."
                    ),
                }
            if str(state.state) == "1":
                return {
                    "status": "held",
                    "managed": True,
                    "entity_id": entity_id,
                    "force_state": "1",
                }
            self.history.remove_control_baselines({role})
            await self.history.async_save(force=True)
            return {
                "status": "manual_override",
                "managed": False,
                "entity_id": entity_id,
                "current_force_state": str(state.state),
                "reason": (
                        "GO-E Force State changed outside HEMS; "
                        "the current value is respected."
                    ),
            }

        state = self.hass.states.get(entity_id)
        if state is None or str(state.state) != "0":
            self.history.remove_control_baselines({role})
            await self.history.async_save(force=True)
            return {
                "status": "manual_override",
                "managed": False,
                "entity_id": entity_id,
                "reason": "GO-E Force State changed while HEMS captured its baseline.",
            }
        if not await self._write_entity(entity_id, "1"):
            restore = await self.async_restore_originals(roles={role})
            return {
                "status": "write_failed",
                "managed": bool(restore.get("failures")),
                "entity_id": entity_id,
                "restore": restore,
            }
        return {
            "status": "held",
            "managed": True,
            "entity_id": entity_id,
            "force_state": "1",
        }

    def _is_goe_energy_limit_entity(self, entity_id: str | None) -> bool:
        """Compare against the cached charger-specific DWO entity, resolving lazily."""
        if not entity_id:
            return False
        if self._goe_energy_limit_entity_id is not None:
            return entity_id == self._goe_energy_limit_entity_id
        if not entity_id.endswith("_dwo"):
            return False
        dwo_id, _ = self._goe_energy_limit_entities()
        return entity_id == dwo_id

    def _goe_energy_limit_entities(self) -> tuple[str | None, str | None]:
        """Resolve the charger-side energy cap and its plug-in session counter."""
        dwo_id = self._goe_sibling_entity("number", "dwo")
        self._goe_energy_limit_entity_id = dwo_id
        return dwo_id, self._goe_sibling_entity("sensor", "wh")

    def _goe_session_energy_wh(
        self, entity_id: str | None, now: datetime
    ) -> tuple[float | None, float | None, str | None]:
        """Read fresh go-e energy since plug-in, always normalised to Wh."""
        if not entity_id:
            return None, None, "The go-e session energy counter (wh) is not mapped."
        state = self.hass.states.get(entity_id)
        if state is None or state.state in {"unknown", "unavailable", "none", ""}:
            return None, None, "The go-e session energy counter is unavailable."
        stamp = (
            getattr(state, "last_reported", None)
            or state.last_updated
            or state.last_changed
        )
        age = _state_age_seconds(stamp, now)
        if age is None:
            return (
                None,
                None,
                "The go-e session energy counter has a missing or future timestamp; "
                "the session ledger cannot be used for charging authorization.",
            )
        if age > GOE_SESSION_ENERGY_MAX_AGE_SECONDS:
            return (
                None,
                age,
                "The go-e session energy counter is stale "
                f"({age:.0f} seconds; maximum {GOE_SESSION_ENERGY_MAX_AGE_SECONDS}).",
            )
        try:
            value = float(state.state)
        except (TypeError, ValueError, OverflowError):
            return None, age, "The go-e session energy counter is not numeric."
        unit = state.attributes.get("unit_of_measurement")
        if unit == "kWh":
            value *= 1000
        elif unit not in {"Wh", None}:
            return None, age, f"Unsupported go-e session energy unit: {unit}."
        if not isfinite(value) or value < 0 or value > 1_000_000:
            return None, age, "The go-e session energy counter is outside its valid range."
        return value, age, None

    def _goe_energy_limit_state_value(
        self, entity_id: str, target_wh: float
    ) -> float | None:
        """Convert a Wh target to the state unit exposed by the DWO number."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state == "unavailable":
            return None
        unit = state.attributes.get("unit_of_measurement") or "Wh"
        if unit == "Wh":
            return target_wh
        if unit == "kWh":
            return target_wh / 1000
        return None

    async def _ensure_goe_default_energy_limit(
        self,
        *,
        schedule: dict,
        now: datetime,
        trip_key: str,
    ) -> dict:
        """Bound Default/Basic charging using only the GO-E session energy counter."""
        dwo_id, wh_id = self._goe_energy_limit_entities()
        if not dwo_id or not wh_id:
            return {
                "ok": False,
                "reason": (
                    "GO-e Default/Basic fallback is blocked: the same charger must "
                    "expose its native DWO energy-limit number and WH session-energy sensor."
                ),
            }
        session_wh, session_age, session_error = self._goe_session_energy_wh(wh_id, now)
        role = GOE_CHARGE_ENERGY_LIMIT_ROLE
        if not await self._capture_baseline(role, dwo_id):
            return {
                "ok": False,
                "reason": "Could not capture the original GO-e DWO energy-limit setting.",
            }
        baseline = self.history.control_baseline(role, dwo_id)
        if baseline is None or baseline.get("unit", "Wh") not in {"Wh", "kWh"}:
            return {
                "ok": False,
                "reason": "The stored GO-e DWO baseline is unavailable or invalid.",
            }
        if session_error or session_wh is None:
            return {
                "ok": False,
                "reason": (
                    "GO-e Default/Basic fallback is blocked because HEMS cannot "
                    f"read a fresh WH session-energy counter: {session_error}"
                ),
                "session_energy_age_seconds": session_age,
            }
        if not trip_key:
            return {
                "ok": False,
                "reason": "A stable trip identity is required for bounded charging.",
            }

        active_target = baseline.get("session_target_wh")
        session_start = baseline.get("session_start_wh")
        active_trip_key = baseline.get("active_trip_key")
        new_session = (
            isinstance(session_start, (int, float))
            and session_wh < float(session_start) - 25.0
        )
        same_trip = active_trip_key == trip_key and active_target is not None and not new_session
        if same_trip:
            try:
                active_target_wh = float(active_target)
            except (TypeError, ValueError, OverflowError):
                return {"ok": False, "reason": "The stored GO-e DWO session target is invalid."}
            if session_wh >= active_target_wh - 25.0:
                return {
                    "ok": True,
                    "waiting": True,
                    "status": "default_charge_target_reached",
                    "reason": (
                        "The GO-e session-energy counter reached this trip's stored "
                        "energy target. The DWO ceiling remains in place and no "
                        "additional energy is authorised for this trip."
                    ),
                    "session_energy_wh": session_wh,
                    "energy_limit_wh": active_target_wh,
                    "session_energy_age_seconds": session_age,
                    "energy_target_reached": True,
                }
            return {
                "ok": True,
                "waiting": False,
                "status": "default_charge",
                "reason": (
                    "The stored GO-e DWO target remains active for this trip; "
                    "vehicle cloud telemetry is not used to extend it."
                ),
                "session_energy_wh": session_wh,
                "energy_limit_wh": active_target_wh,
                "session_energy_age_seconds": session_age,
                "energy_target_reached": False,
            }

        try:
            requested_energy_wh = float(schedule.get("energy_wh") or 0)
            original_limit = float(baseline.get("value", 0) or 0)
            if baseline.get("unit", "Wh") == "kWh":
                original_limit *= 1000
        except (TypeError, ValueError, OverflowError):
            return {
                "ok": False,
                "reason": "The GO-e energy target or original user DWO limit is invalid.",
            }
        if not isfinite(requested_energy_wh) or not 100 <= requested_energy_wh <= 200_000:
            return {
                "ok": False,
                "reason": "The requested GO-e session-energy target is outside safe bounds.",
            }

        active_target_wh = session_wh + requested_energy_wh
        user_limit_restricts_target = original_limit > 0 and original_limit < active_target_wh
        if original_limit > 0:
            if original_limit <= session_wh + 10:
                return {
                    "ok": False,
                    "reason": (
                        "The original user DWO limit has already been reached "
                        "or is too close."
                    ),
                }
            active_target_wh = min(active_target_wh, original_limit)
        if active_target_wh <= session_wh + 10:
            return {
                "ok": False,
                "reason": "The remaining energy is too small for a safe DWO tranche.",
            }

        dwo_state_value = self._goe_energy_limit_state_value(dwo_id, active_target_wh)
        if dwo_state_value is None:
            return {
                "ok": False,
                "reason": "The GO-E DWO number unit is not supported or available.",
            }
        self._goe_baseline_restore_pending = True
        if not await self._write_entity(dwo_id, dwo_state_value):
            rollback = await self.async_restore_originals(roles={GOE_CHARGE_ENERGY_LIMIT_ROLE})
            self._goe_baseline_restore_pending = bool(rollback["failures"])
            return {
                "ok": False,
                "reason": "The GO-e native DWO energy ceiling could not be confirmed.",
                "restore": rollback,
            }

        baseline["session_target_wh"] = round(active_target_wh, 1)
        baseline["session_start_wh"] = round(
            session_wh if new_session or session_start is None else float(session_start), 1
        )
        baseline["active_trip_key"] = trip_key
        await self.history.async_save(force=True)
        return {
            "ok": True,
            "waiting": False,
            "status": "default_charge",
            "reason": (
                "GO-e Default/Basic is supervised only by the fresh GO-e WH "
                "session counter and native DWO energy ceiling."
                if not user_limit_restricts_target
                else (
                    "The user's existing GO-e energy limit is more restrictive "
                    "than the calculated trip target."
                )
            ),
            "session_energy_wh": session_wh,
            "energy_limit_wh": round(active_target_wh, 1),
            "session_energy_age_seconds": session_age,
            "user_limit_restricts_target": user_limit_restricts_target,
            "energy_target_reached": False,
        }

    def _number_limits(self, entity_id: str | None) -> tuple[float, float, float] | None:
        """Read a number entity's current native min/max/step from HA state."""
        if not entity_id or entity_id.split(".", 1)[0] != "number":
            return None
        state = self.hass.states.get(entity_id)
        if (
            not _native_state_is_fresh(state)
            or state.state in {"unavailable", "none", ""}
        ):
            return None
        if (
            state.state == "unknown"
            and not self._is_goe_energy_limit_entity(entity_id)
        ):
            return None
        attributes = state.attributes
        try:
            minimum = float(attributes["min"])
            maximum = float(attributes["max"])
            step = float(attributes["step"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        if (
            self._is_goe_energy_limit_entity(entity_id)
            and state.attributes.get("unit_of_measurement") == "kWh"
        ):
            # GO-E DWO's native step is 10 Wh. HA's NumberEntity currently
            # exposes that native step unchanged when a custom kWh unit is used.
            step /= 1000
        if (
            not all(isfinite(value) for value in (minimum, maximum, step))
            or minimum > maximum
            or step <= 0
        ):
            return None
        return minimum, maximum, step

    def _goe_current_limits(self) -> tuple[int, int, int] | None:
        """Return the live, adapter-aware integer amp range for the go-e charger.

        The APIv2 integration adjusts amp's min/max using mca/ama. The 16 A
        adapter binary sensor is read from the same HA device so an attached
        adapter also caps a 22 kW/32 A charger even if the integration's
        separate 11 kW limit option was not selected.
        """
        entity_id = self._option(CONF_GOE_CURRENT_LIMIT_ENTITY)
        limits = self._number_limits(entity_id)
        if limits is None:
            return None
        minimum, maximum, step = limits
        values = (minimum, maximum, step)
        if any(abs(value - round(value)) > 1e-6 for value in values):
            return None
        minimum_i, maximum_i, step_i = (int(round(value)) for value in values)
        if not 1 <= minimum_i <= maximum_i <= 32 or not 1 <= step_i <= 32:
            return None

        registry = er.async_get(self.hass)
        amp_entry = registry.async_get(entity_id)
        if amp_entry is None or not amp_entry.device_id:
            return None
        adapter_entry = next(
            (
                entry
                for entry in er.async_entries_for_device(
                    registry, amp_entry.device_id
                )
                if entry.platform == GOE_DOMAIN
                and entry.domain == "binary_sensor"
                and entry.unique_id.endswith("_adi")
            ),
            None,
        )
        if adapter_entry is None:
            _LOGGER.warning(
                "HEMS cannot locate the go-e 16 A adapter sensor; "
                "scheduled charging is blocked."
            )
            return None
        adapter_state = self.hass.states.get(adapter_entry.entity_id)
        if (
            not _native_state_is_fresh(adapter_state)
            or adapter_state.state not in {"on", "off"}
        ):
            _LOGGER.warning(
                "HEMS cannot verify the go-e 16 A adapter state; "
                "scheduled charging is blocked."
            )
            return None
        if adapter_state.state == "on":
            maximum_i = min(maximum_i, 16)

        if minimum_i > maximum_i:
            return None
        return minimum_i, maximum_i, step_i

    async def _capture_baseline(self, role: str, entity_id: str | None) -> bool:
        """Save the current value once before the first HEMS write."""
        if not entity_id:
            return False
        async with self._baseline_lock:
            existing = self.history.control_baselines.get(role)
            if existing is not None:
                if not isinstance(existing, dict):
                    _LOGGER.error(
                        "HEMS refuses control of %s: its stored baseline is malformed.",
                        entity_id,
                    )
                    return False
                if existing.get("entity_id") != entity_id:
                    _LOGGER.error(
                        "HEMS refuses control of %s: an unresolved baseline belongs "
                        "to the previous entity %s.",
                        entity_id,
                        existing.get("entity_id"),
                    )
                    return False
                if self.history.control_baseline(role, entity_id) is not None:
                    return True
                _LOGGER.error(
                    "HEMS refuses control of %s: its stored baseline is incomplete.",
                    entity_id,
                )
                return False
            state = self.hass.states.get(entity_id)
            is_energy_limit = (
                role == GOE_CHARGE_ENERGY_LIMIT_ROLE
                or self._is_goe_energy_limit_entity(entity_id)
            )
            if is_energy_limit:
                self._goe_energy_limit_entity_id = entity_id
            if state is None or state.state in {"unavailable", "none", ""}:
                return False
            stamp = (
                getattr(state, "last_reported", None)
                or state.last_updated
                or state.last_changed
            )
            state_age = _state_age_seconds(stamp, datetime.now(UTC))
            if state_age is None or state_age > 300:
                _LOGGER.warning(
                    "HEMS refuses to capture %s: the current device state is missing, "
                    "future-dated or older than 5 minutes.",
                    entity_id,
                )
                return False
            domain = entity_id.split(".", 1)[0]
            if is_energy_limit and state.state == "unknown":
                # go-e represents a disabled optional DWO value as null/unknown.
                value: object = 0.0
            else:
                if state.state == "unknown":
                    return False
                value = state.state
            energy_limit_unit = None
            if domain == "number":
                if not (is_energy_limit and state.state == "unknown"):
                    try:
                        value = float(state.state)
                    except (TypeError, ValueError, OverflowError):
                        return False
                if is_energy_limit:
                    unit = state.attributes.get("unit_of_measurement") or "Wh"
                    if unit not in {"Wh", "kWh"}:
                        _LOGGER.error(
                            "HEMS refuses the go-e DWO baseline because its unit "
                            "%s is unsupported.",
                            unit,
                        )
                        return False
                    energy_limit_unit = unit
            elif domain == "switch":
                if state.state not in {"on", "off"}:
                    return False
                value = state.state == "on"
            elif domain == "select":
                value = str(state.state)
                options = state.attributes.get("options")
                if (
                    not isinstance(options, (list, tuple))
                    or value not in {str(option) for option in options}
                ):
                    _LOGGER.warning(
                        "HEMS cannot capture unsupported go-e baseline option %s for %s.",
                        value,
                        entity_id,
                    )
                    return False
            else:
                return False
            self.history.capture_control_baseline(
                role, entity_id=entity_id, domain=domain, value=value
            )
            if energy_limit_unit is not None:
                self.history.control_baselines[role]["unit"] = energy_limit_unit
            await self.history.async_save(force=True)
            return True

    def _normalized_number_for_write(
        self,
        entity_id: str,
        requested: float,
        minimum: float,
        maximum: float,
        step: float,
    ) -> float | None:
        """Normalize a number exactly as _write_entity will before comparing it."""
        is_current = entity_id == self._option(CONF_GOE_CURRENT_LIMIT_ENTITY)
        round_down = (
            is_current
            or entity_id == self._option(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY)
            or entity_id == self._option(CONF_GOE_STOP_TIME_ENTITY)
        )
        round_up = (
            entity_id == self._option(CONF_GOE_ENERGY_TARGET_ENTITY)
            or self._is_goe_energy_limit_entity(entity_id)
        )
        return normalize_number_setpoint(
            requested,
            minimum,
            maximum,
            step,
            round_down=round_down,
            round_up=round_up,
        )

    def _entity_value_matches(self, entity_id: str, value: object) -> bool:
        """Check the value after native number min/max/step normalization."""
        domain = entity_id.split(".", 1)[0]
        state = self.hass.states.get(entity_id)
        if not _native_state_is_fresh(state):
            return False
        if domain != "number":
            return self._entity_state_matches(state, domain, value, entity_id)
        if (
            self._is_goe_energy_limit_entity(entity_id)
            and state is not None
            and state.state == "unknown"
        ):
            try:
                return abs(float(value)) <= 0.01
            except (TypeError, ValueError, OverflowError):
                return False
        if state is None or state.state in {"unknown", "unavailable", "none", ""}:
            return False
        try:
            current = float(state.state)
            requested = float(value)
        except (TypeError, ValueError, OverflowError):
            return False
        limits = self._number_limits(entity_id)
        if limits is not None:
            normalized = self._normalized_number_for_write(
                entity_id, requested, *limits
            )
            if normalized is None:
                return False
        else:
            normalized = requested
        return (
            isfinite(current)
            and isfinite(normalized)
            and abs(current - normalized) <= 0.01
        )

    def _entity_state_matches(
        self,
        state,
        domain: str,
        value: object,
        entity_id: str | None = None,
    ) -> bool:
        """Compare a fresh reported HA state with a normalized actuator setpoint."""
        if not _native_state_is_fresh(state):
            return False
        if (
            self._is_goe_energy_limit_entity(entity_id)
            and domain == "number"
            and state is not None
            and state.state == "unknown"
        ):
            try:
                return abs(float(value)) <= 0.01
            except (TypeError, ValueError, OverflowError):
                return False
        if state is None or state.state in {"unknown", "unavailable", "none", ""}:
            return False
        if domain == "switch":
            return state.state == ("on" if bool(value) else "off")
        if domain == "number":
            try:
                current = float(state.state)
                expected = float(value)
            except (TypeError, ValueError, OverflowError):
                return False
            return isfinite(current) and isfinite(expected) and abs(current - expected) <= 0.01
        if domain == "select":
            return state.state == str(value)
        return False

    async def _call_entity_service(
        self,
        entity_id: str,
        domain: str,
        value: object,
        service_domain: str,
        service: str,
        service_data: dict,
    ) -> bool:
        """Call a native entity service and verify the resulting reported state.

        go-e APIv2 may acknowledge a key write before its HA entity updates, so
        it needs an event-based wait. Fronius' native Modbus write refreshes its
        coordinator before returning; its current HA state must match at that
        point. A successful service call alone is not treated as proof that the
        requested setpoint was applied.
        """
        registry_entry = er.async_get(self.hass).async_get(entity_id)
        verify_goe = bool(registry_entry and registry_entry.platform == GOE_DOMAIN)
        confirmation = None
        unsubscribe = None

        if verify_goe:
            confirmation = asyncio.get_running_loop().create_future()

            def _state_changed(event) -> None:
                new_state = event.data.get("new_state")
                if (
                    not confirmation.done()
                    and self._entity_state_matches(new_state, domain, value, entity_id)
                ):
                    confirmation.set_result(True)

            unsubscribe = async_track_state_change_event(
                self.hass, [entity_id], _state_changed
            )

        try:
            _LOGGER.debug(
                "HEMS actuator write: %s via %s.%s value=%s",
                entity_id,
                service_domain,
                service,
                value,
            )
            await self.hass.services.async_call(
                service_domain,
                service,
                service_data,
                blocking=True,
            )
            if not verify_goe:
                return self._entity_state_matches(
                    self.hass.states.get(entity_id), domain, value, entity_id
                )
            if self._entity_state_matches(
                self.hass.states.get(entity_id), domain, value, entity_id
            ):
                return True
            try:
                await asyncio.wait_for(
                    confirmation, timeout=GOE_WRITE_VERIFY_TIMEOUT_SECONDS
                )
            except TimeoutError:
                _LOGGER.warning(
                    "HEMS go-e write was not confirmed by %s within %.1f seconds (requested %s).",
                    entity_id,
                    GOE_WRITE_VERIFY_TIMEOUT_SECONDS,
                    value,
                )
                return False
            return self._entity_state_matches(
                self.hass.states.get(entity_id), domain, value, entity_id
            )
        finally:
            if unsubscribe is not None:
                unsubscribe()

    async def _write_entity(self, entity_id: str | None, value: object) -> bool:
        """Write a valid native HA setpoint and verify go-e state readback."""
        if not entity_id:
            return False
        domain = entity_id.split(".", 1)[0]
        state = self.hass.states.get(entity_id)
        is_energy_limit = (
            domain == "number" and self._is_goe_energy_limit_entity(entity_id)
        )
        if (
            not _native_state_is_fresh(state)
            or state.state in {"unavailable", "none", ""}
        ):
            return False
        if state.state == "unknown" and not is_energy_limit:
            return False

        if domain == "switch":
            desired = bool(value)
            if self._entity_state_matches(state, domain, desired):
                return True
            service = "turn_on" if desired else "turn_off"
            return await self._call_entity_service(
                entity_id, domain, desired, "switch", service, {"entity_id": entity_id}
            )

        if domain == "number":
            try:
                current = (
                    None
                    if is_energy_limit and state.state == "unknown"
                    else float(state.state)
                )
                requested = float(value)
            except (TypeError, ValueError, OverflowError):
                return False
            if is_energy_limit and current is None and abs(requested) <= 0.01:
                return True
            limits = self._number_limits(entity_id)
            if limits is None:
                # A matching reported value needs no write even while dynamic
                # capability metadata is temporarily unavailable.
                return current is not None and abs(current - requested) <= 0.01
            minimum, maximum, step = limits
            if requested < minimum - 1e-6 or requested > maximum + 1e-6:
                _LOGGER.warning(
                    "HEMS refusing out-of-range value for %s: %.3f not in [%.3f, %.3f]",
                    entity_id, requested, minimum, maximum,
                )
                return False
            normalized = self._normalized_number_for_write(
                entity_id, requested, minimum, maximum, step
            )
            if normalized is None:
                return False
            if current is not None and abs(current - normalized) <= 0.01:
                return True
            return await self._call_entity_service(
                entity_id, domain, normalized, "number", "set_value",
                {"entity_id": entity_id, "value": normalized},
            )

        if domain == "select":
            desired_option = str(value)
            if state.state == desired_option:
                return True
            options = state.attributes.get("options")
            if (
                not isinstance(options, (list, tuple))
                or desired_option not in {str(option) for option in options}
            ):
                _LOGGER.warning(
                    "HEMS refusing unsupported select option %s for %s (options=%s)",
                    desired_option, entity_id, options,
                )
                return False
            return await self._call_entity_service(
                entity_id, domain, desired_option, "select", "select_option",
                {"entity_id": entity_id, "option": desired_option},
            )
        return False

    def _fronius_watchdog_ready(self) -> bool:
        """Only control a mapped official Fronius setpoint with native auto-revert."""
        number_id = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY)
        switch_id = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY)
        if not number_id or not switch_id:
            return False
        registry = er.async_get(self.hass)
        number_entry = registry.async_get(number_id)
        switch_entry = registry.async_get(switch_id)
        if (
            number_entry is None
            or switch_entry is None
            or number_entry.config_entry_id != switch_entry.config_entry_id
        ):
            return False
        config_entry = self.hass.config_entries.async_get_entry(
            number_entry.config_entry_id
        )
        return bool(
            config_entry
            and config_entry.domain == "fronius"
            and config_entry.data.get("auto_revert_power_limit") is True
        )

    def _forecast_energy(self, points: list[dict], *, key: str) -> float | None:
        """Integrate a conservative 24-hour forecast profile into kWh."""
        if len(points) < 90:
            return None
        values = []
        for point in points[:96]:
            raw = point.get(key)
            try:
                if raw is None and key == "p10":
                    raw = float(point["watts"]) * 0.85
                elif raw is None and key == "p90_w":
                    raw = float(point["watts"]) * 1.10
                value = float(raw)
            except (TypeError, ValueError, OverflowError):
                return None
            if not 0 <= value <= 100_000:
                return None
            values.append(value)
        if len(values) < 90:
            return None
        return round(sum(values) * 0.25 / 1000, 3)

    async def _release_fronius_control(self) -> dict[str, Any]:
        """Restore Fronius baselines and retain ownership until every write is verified."""
        restore = await self.async_restore_originals(
            roles={
                "fronius_charge_limit",
                "fronius_charge_limit_switch",
                "fronius_discharge_limit",
                "fronius_discharge_limit_switch",
            }
        )
        if not restore.get("failures"):
            self._global_dispatch_action = None
            self._global_dispatch_requested_power_kw = None
        return restore

    async def _restore_fronius_or_error(self, reason: str) -> dict[str, Any] | None:
        """Return a visible failure when native Fronius baselines cannot be restored."""
        restore = await self._release_fronius_control()
        if not restore.get("failures"):
            return None
        return {
            "status": "baseline_restore_failed",
            "reason": reason,
            "restore": restore,
        }

    def _fronius_global_entities_ready(
        self, now: datetime
    ) -> tuple[bool, str | None, float | None]:
        """Validate native Fronius actuators and diagnose the WChaMax scaling source."""

        def blocked(
            status: str,
            reason: str,
            *,
            entity_id: str | None = None,
            age_seconds: float | None = None,
        ) -> tuple[bool, str, None]:
            self._fronius_reference_diagnostics = {
                "status": status,
                "entity_id": entity_id,
                "reference_power_w": None,
                "age_seconds": (
                    round(age_seconds, 1) if age_seconds is not None else None
                ),
                "reason": reason,
            }
            return False, reason, None

        entity_ids = (
            self._option(CONF_FRONIUS_CHARGE_LIMIT_ENTITY),
            self._option(CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY),
            self._option(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY),
            self._option(CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY),
            self._option(CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY),
        )
        if not all(entity_ids):
            return blocked(
                "actuator_mapping_incomplete",
                "Map native Fronius charge/discharge limits, their switches and "
                "the grid-charging status.",
            )
        registry = er.async_get(self.hass)
        entries = [registry.async_get(entity_id) for entity_id in entity_ids]
        if any(
            entry is None
            or entry.platform != "fronius"
            or not entry.device_id
            or not entry.config_entry_id
            for entry in entries
        ):
            return blocked(
                "actuator_mapping_invalid",
                "All mapped battery controls must be native Fronius entities "
                "with a device and config entry.",
            )
        reference = entries[0]
        if any(
            entry.device_id != reference.device_id
            or entry.config_entry_id != reference.config_entry_id
            for entry in entries[1:]
        ):
            return blocked(
                "actuators_not_same_inverter",
                "Mapped Fronius battery controls do not all belong to the same inverter.",
            )
        config_entry = self.hass.config_entries.async_get_entry(
            reference.config_entry_id
        )
        if not (
            config_entry
            and config_entry.domain == "fronius"
            and config_entry.data.get("auto_revert_power_limit") is True
        ):
            return blocked(
                "auto_revert_not_enabled",
                "Fronius automatic power-limit fallback must be enabled before global dispatch.",
            )

        # WChaMax is the inverter's signed power-limit reference. It is not
        # inferred from configured kW caps or from the nominal inverter size.
        reference_entity = next(
            (
                entry.entity_id
                for entry in er.async_entries_for_device(registry, reference.device_id)
                if entry.platform == "fronius"
                and entry.domain == "sensor"
                and entry.unique_id.endswith(
                    "-modbus-battery_power_limit_reference"
                )
            ),
            None,
        )
        if reference_entity is None:
            return blocked(
                "wchamax_sensor_not_found",
                "Enable the native Fronius sensor 'Battery power limit reference' "
                "(Modbus WChaMax).",
            )
        state = self.hass.states.get(reference_entity)
        if state is None or state.state in {"unknown", "unavailable", "none", ""}:
            return blocked(
                "wchamax_sensor_unavailable",
                "The native Fronius WChaMax sensor has no usable state.",
                entity_id=reference_entity,
            )
        stamp = (
            getattr(state, "last_reported", None)
            or state.last_updated
            or state.last_changed
        )
        age = _state_age_seconds(stamp, now)
        if age is None or age > 900:
            return blocked(
                "wchamax_sensor_stale",
                "Fronius WChaMax has a missing, future or stale timestamp; "
                "forced dispatch is blocked.",
                entity_id=reference_entity,
                age_seconds=age,
            )
        try:
            reference_w = float(state.state)
        except (TypeError, ValueError, OverflowError):
            return blocked(
                "wchamax_invalid_value",
                "Fronius WChaMax is not numeric.",
                entity_id=reference_entity,
                age_seconds=age,
            )
        unit = (state.attributes.get("unit_of_measurement") or "W").lower()
        if unit == "kw":
            reference_w *= 1000
        elif unit not in {"w", "watt", "watts"}:
            return blocked(
                "wchamax_unsupported_unit",
                f"Unsupported Fronius WChaMax unit: {unit}.",
                entity_id=reference_entity,
                age_seconds=age,
            )
        if not isfinite(reference_w) or not 100 <= reference_w <= 100_000:
            return blocked(
                "wchamax_out_of_range",
                "Fronius WChaMax is outside the valid 100–100000 W range.",
                entity_id=reference_entity,
                age_seconds=age,
            )
        self._fronius_reference_diagnostics = {
            "status": "ready",
            "entity_id": reference_entity,
            "reference_power_w": round(reference_w, 1),
            "age_seconds": round(age, 1),
            "unit": "W",
            "reported_value": state.state,
            "reported_unit": unit,
            "updated_at": stamp.isoformat() if stamp is not None else None,
            "reason": None,
        }
        return True, None, reference_w

    def _fresh_house_base_load_power_w(
        self,
        data: dict,
        *,
        ev_connected: bool | None,
    ) -> float | None:
        """Return live household base load, subtracting connected GO-E power.

        Unlike the long-term learning option, the global live controller always
        removes the connected EVSE's fresh power from the derived total house
        load. If EV connection or GO-E power is unknown/stale, it fails closed.
        """
        if self._pv_telemetry_issue(data) or ev_connected is None:
            return None
        ages = data.get("sensor_age_seconds", {})
        source = data.get("grid_power_source")
        grid_roles = (
            ("grid_import_power", "grid_export_power")
            if source == "separate_import_export_sensors"
            else ("grid_power",)
        )
        if any(
            ages.get(role) is None
            or ages[role] > GOE_GRID_SAMPLE_MAX_AGE_SECONDS
            for role in grid_roles
        ):
            return None
        try:
            total_load = float(data.get("house_load_power_w"))
        except (TypeError, ValueError, OverflowError):
            return None
        if not isfinite(total_load) or not 0 <= total_load <= 100_000:
            return None

        if ev_connected:
            ev_age = ages.get("ev_charging_power")
            if (
                data.get("ev_charging_power_w") is None
                or ev_age is None
                or ev_age > EV_CHARGING_POWER_MAX_AGE_SECONDS
            ):
                return None
            try:
                ev_power = float(data["ev_charging_power_w"])
            except (TypeError, ValueError, OverflowError):
                return None
            if not isfinite(ev_power) or not 0 <= ev_power <= 100_000:
                return None
            total_load = max(0.0, total_load - ev_power)
        return total_load

    async def _write_fronius_dispatch_setpoints(
        self,
        *,
        setpoints: tuple[tuple[str, object], ...],
        switches: tuple[str, str],
    ) -> bool:
        """Apply paired Fronius limits without cycling already-correct switches.

        The native limit switches are disabled only when at least one numeric
        limit really needs changing. Already-correct setpoints and enables are
        left untouched; missing enables are only turned on once.
        """
        pending = tuple(
            (entity_id, value)
            for entity_id, value in setpoints
            if not self._entity_value_matches(entity_id, value)
        )
        if pending:
            # Fronius requires the limit pair to be edited while its limit
            # functions are disabled. Disable only switches that are currently
            # on; do not generate an off/on cycle on every optimizer refresh.
            for switch_id in switches:
                state = self.hass.states.get(switch_id)
                if state is None or state.state not in {"on", "off"}:
                    return False
                if state.state == "on" and not await self._write_entity(
                    switch_id, False
                ):
                    return False
            for entity_id, value in setpoints:
                if not await self._write_entity(entity_id, value):
                    return False

        # Ensure both protections are enabled. _write_entity is idempotent, so
        # an already-enabled switch does not receive another service call.
        for switch_id in switches:
            if not await self._write_entity(switch_id, True):
                return False
        return True

    async def _apply_global_battery_dispatch(
        self,
        data: dict,
        now: datetime,
        *,
        ev_control: dict | None,
    ) -> dict | None:
        """Apply the optimizer's guarded Reserva decision; None delegates to legacy policy."""
        if not self._option(
            CONF_GLOBAL_OPTIMIZER_ENABLED,
            DEFAULTS[CONF_GLOBAL_OPTIMIZER_ENABLED],
        ):
            if self._global_dispatch_action is not None:
                restore = await self._release_fronius_control()
                if restore.get("failures"):
                    return {
                        "status": "baseline_restore_failed",
                        "reason": (
                            "The optimizer was disabled, but previous Fronius "
                            "setpoints could not be restored."
                        ),
                        "restore": restore,
                    }
            return None

        if (
            getattr(self, "_legacy_discharge_limit_pct", None) is not None
            and self._legacy_discharge_limit_pct < 100.0
        ):
            legacy_restore = await self.async_restore_originals(
                roles={
                    "fronius_discharge_limit",
                    "fronius_discharge_limit_switch",
                }
            )
            if legacy_restore.get("failures"):
                return {
                    "status": "baseline_restore_failed",
                    "optimizer_authoritative": True,
                    "reason": (
                        "The previous legacy discharge cap could not be restored "
                        "before the global optimizer took control."
                    ),
                    "restore": legacy_restore,
                }
            self._legacy_discharge_status = "normal"
            self._legacy_discharge_limit_pct = 100.0

        ages = data.get("sensor_age_seconds", {})
        connection_entity = self._option(CONF_EV_CONNECTED_ENTITY)
        connected, _connection_age = _boolean_state(
            self.hass, connection_entity, now
        )
        # A configured but stale/unknown GO-E connection signal is not proof
        # that the car is unplugged. At low Reserva SoC, treat it as possibly
        # connected; missing fresh connection/load data then yields a 0 kW
        # discharge allowance instead of silently releasing the battery.
        ev_connection_uncertain = bool(connection_entity) and connected is None
        battery_soc = data.get("battery_soc_pct")
        battery_soc_age = ages.get("battery_soc")
        target_soc = float(
            self._option(
                CONF_BATTERY_PROTECT_SOC_PCT,
                DEFAULTS[CONF_BATTERY_PROTECT_SOC_PCT],
            )
        )
        manual_trip_shortfall = None
        if isinstance(ev_control, dict):
            try:
                manual_trip_shortfall = float(
                    ev_control.get(
                        "optimizer_ev_charge_shortfall_wh",
                        ev_control.get("charge_energy_shortfall_wh"),
                    )
                )
            except (TypeError, ValueError, OverflowError):
                manual_trip_shortfall = None
        ev_priority = bool(
            ev_control
            and ev_control.get("source") == "manual_trip"
            and ev_control.get("priority_override")
            and manual_trip_shortfall is not None
            and isfinite(manual_trip_shortfall)
            and manual_trip_shortfall > 100.0
        )
        decision = self._recommend_global_dispatch(
            data, now, ev_control=ev_control
        )
        if decision is None:
            return {
                "status": "not_ready",
                "action": "none",
                "managed": False,
                "optimizer_authoritative": True,
                "reason": (
                    "The global optimizer did not return a battery decision; "
                    "legacy control is suppressed."
                ),
                "fronius_reference_diagnostics": getattr(
                    self, "_fronius_reference_diagnostics", {}
                ),
            }
        effective_target_soc = float(
            decision.get("battery_target_soc_pct", target_soc)
        )
        if (
            decision.get("action") not in {"protect_battery", "force_pv_charge", "force_discharge"}
            and decision.get("action") != "native_ev_priority"
            and (connected is True or ev_connection_uncertain)
            and battery_soc is not None
            and battery_soc_age is not None
            and battery_soc_age <= 900
            and (
                float(battery_soc) < effective_target_soc - 1.0
                or (
                    self._global_dispatch_action
                    in {"protect_battery", "force_pv_charge"}
                    and float(battery_soc) <= effective_target_soc + 1.0
                )
            )
            and not ev_priority
        ):
            # Missing/stale forecasts or an incomplete tariff model must not
            # let a connected EV drain a low Reserva through a cloud gap.
            decision = {
                **decision,
                "status": "ready",
                "action": "protect_battery",
                "protected_house_load_kw": house_load_discharge_cap_kw(
                    self._fresh_house_base_load_power_w(
                        data, ev_connected=connected
                    ),
                    float(
                        self._option(
                            CONF_BATTERY_MAX_DISCHARGE,
                            DEFAULTS[CONF_BATTERY_MAX_DISCHARGE],
                        )
                    ),
                ),
                "battery_soc_pct": round(float(battery_soc), 1),
                "target_soc_pct": round(effective_target_soc, 1),
                "reason": (
                    (
                        "The configured GO-E connection signal is stale or unavailable. "
                        "The vehicle is treated as possibly connected; battery discharge "
                        "is capped to 0 kW until connection and load telemetry are fresh."
                    )
                    if ev_connection_uncertain
                    else (
                        "The EV is connected and the Reserva is below its target. "
                        "Battery discharge is limited to measured household base load "
                        "plus a 25% margin; missing live load data fails closed to 0 kW."
                    )
                ),
            }

        action = decision.get("action")
        managed_actions = {"protect_battery", "force_pv_charge", "force_discharge"}
        global_entities_ready, readiness_reason, reference_power_w = (
            self._fronius_global_entities_ready(now)
        )
        reference_diagnostics = getattr(
            self, "_fronius_reference_diagnostics", {}
        )
        if action not in managed_actions:
            if self._global_dispatch_action is not None:
                restore = await self.async_restore_originals(
                    roles={
                        "fronius_charge_limit",
                        "fronius_charge_limit_switch",
                        "fronius_discharge_limit",
                        "fronius_discharge_limit_switch",
                    }
                )
                if restore.get("failures"):
                    return {
                        **decision,
                        "status": "baseline_restore_failed",
                        "optimizer_authoritative": True,
                        "fronius_reference_diagnostics": reference_diagnostics,
                        "reason": (
                            "The optimizer returned to native self-consumption, but one or "
                            "more previous Fronius setpoints could not be restored."
                        ),
                        "restore": restore,
                    }
                self._global_dispatch_action = None
                self._global_dispatch_requested_power_kw = None
            return {
                **decision,
                "managed": False,
                "optimizer_authoritative": True,
                "fronius_reference_diagnostics": reference_diagnostics,
            }

        # A forced charge must never become an unnoticed grid charge. The
        # inverter's separate grid-charging switch is read as a hard interlock;
        # HEMS deliberately never changes it because Fronius does not auto-revert it.
        if action == "force_pv_charge":
            grid_charging_id = self._option(CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY)
            grid_state = self.hass.states.get(grid_charging_id) if grid_charging_id else None
            grid_state_age = None
            if grid_state is not None:
                stamp = (
                    getattr(grid_state, "last_reported", None)
                    or grid_state.last_updated
                    or grid_state.last_changed
                )
                grid_state_age = _state_age_seconds(stamp, now)
            if (
                grid_state is None
                or grid_state.state != "off"
                or grid_state_age is None
                or grid_state_age > 300
            ):
                decision = {
                    **decision,
                    "status": "grid_charging_interlock",
                    "action": "protect_battery",
                    "protected_house_load_kw": house_load_discharge_cap_kw(
                        self._fresh_house_base_load_power_w(
                            data, ev_connected=connected
                        ),
                        float(
                            self._option(
                                CONF_BATTERY_MAX_DISCHARGE,
                                DEFAULTS[CONF_BATTERY_MAX_DISCHARGE],
                            )
                        ),
                    ),
                    "reason": (
                        "PV-only forced charging is blocked because Fronius grid charging "
                        "is not freshly confirmed OFF. Battery discharge is blocked instead."
                    ),
                }
                action = "protect_battery"

        if action in managed_actions and not global_entities_ready:
            if self._global_dispatch_action is not None:
                restore = await self.async_restore_originals(
                    roles={
                        "fronius_charge_limit",
                        "fronius_charge_limit_switch",
                        "fronius_discharge_limit",
                        "fronius_discharge_limit_switch",
                    }
                )
                if restore.get("failures"):
                    return {
                        **decision,
                        "status": "baseline_restore_failed",
                        "optimizer_authoritative": True,
                        "fronius_reference_diagnostics": reference_diagnostics,
                        "reason": (
                            "A previous forced Fronius action could not be restored "
                            "after native battery-reference data became unavailable."
                        ),
                        "restore": restore,
                    }
                self._global_dispatch_action = None
                self._global_dispatch_requested_power_kw = None
            return {
                **decision,
                "status": "not_ready",
                "optimizer_authoritative": True,
                "fronius_reference_diagnostics": reference_diagnostics,
                "reason": readiness_reason,
            }

        discharge_number = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY)
        discharge_switch = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY)
        charge_number = self._option(CONF_FRONIUS_CHARGE_LIMIT_ENTITY)
        charge_switch = self._option(CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY)

        reference_w = float(reference_power_w)
        maximum_charge_kw = float(
            self._option(
                CONF_BATTERY_MAX_CHARGE,
                DEFAULTS[CONF_BATTERY_MAX_CHARGE],
            )
        )
        maximum_discharge_kw = float(
            self._option(
                CONF_BATTERY_MAX_DISCHARGE,
                DEFAULTS[CONF_BATTERY_MAX_DISCHARGE],
            )
        )
        if action in {"protect_battery", "force_pv_charge"}:
            requested_kw = (
                maximum_charge_kw
                if action == "protect_battery"
                else float(decision["requested_power_kw"])
            )
            scaled_limit = fronius_limit_percentage(
                requested_kw,
                reference_w,
                maximum_charge_kw,
            )
        else:
            scaled_limit = fronius_limit_percentage(
                float(decision["requested_power_kw"]),
                reference_w,
                maximum_discharge_kw,
                round_up=True,
            )

        if scaled_limit is None:
            if self._global_dispatch_action is not None:
                restore = await self.async_restore_originals(
                    roles={
                        "fronius_charge_limit",
                        "fronius_charge_limit_switch",
                        "fronius_discharge_limit",
                        "fronius_discharge_limit_switch",
                    }
                )
                if restore.get("failures"):
                    return {
                        **decision,
                        "status": "baseline_restore_failed",
                        "reason": "A previous forced Fronius action could not be restored.",
                        "restore": restore,
                    }
                self._global_dispatch_action = None
            return {
                **decision,
                "status": "not_ready",
                "optimizer_authoritative": True,
                "fronius_reference_diagnostics": reference_diagnostics,
                "reason": (
                    "The configured battery power cap is below the smallest supported "
                    "Fronius WChaMax percentage. No forced battery action was applied."
                ),
            }

        requested_pct, max_allowed_pct = scaled_limit
        protected_discharge_pct = 0
        if action == "protect_battery":
            protected_kw = float(decision.get("protected_house_load_kw") or 0.0)
            protected_limit = (
                fronius_limit_percentage(
                    protected_kw,
                    reference_w,
                    maximum_discharge_kw,
                )
                if protected_kw > 0
                else None
            )
            if protected_limit is not None:
                protected_discharge_pct = protected_limit[0]
            decision = {
                **decision,
                "fronius_reference_power_w": round(reference_w, 1),
                "fronius_maximum_charge_pct": max_allowed_pct,
                "fronius_household_discharge_cap_pct": protected_discharge_pct,
                "protected_house_load_kw": round(protected_kw, 3),
            }
        if action in {"force_pv_charge", "force_discharge"}:
            decision = {
                **decision,
                "fronius_reference_power_w": round(reference_w, 1),
                "fronius_limit_pct": requested_pct,
                "fronius_maximum_pct": max_allowed_pct,
                "limit_pct": -requested_pct,
            }
        else:
            decision = {
                **decision,
                "fronius_reference_power_w": round(reference_w, 1),
                "fronius_maximum_charge_pct": max_allowed_pct,
            }

        roles = {
            "fronius_charge_limit",
            "fronius_charge_limit_switch",
            "fronius_discharge_limit",
            "fronius_discharge_limit_switch",
        }
        # A change between managed optimizer actions is not a release of
        # HEMS ownership. Keep the originally captured native baselines and
        # transition directly through the paired-switch helper below. Restore
        # native values only when the optimizer actually releases control.
        capture = (
            await self._capture_baseline("fronius_charge_limit", charge_number)
            and await self._capture_baseline(
                "fronius_charge_limit_switch", charge_switch
            )
            and await self._capture_baseline(
                "fronius_discharge_limit", discharge_number
            )
            and await self._capture_baseline(
                "fronius_discharge_limit_switch", discharge_switch
            )
        )
        if not capture:
            return {
                **decision,
                "status": "baseline_unavailable",
                "reason": "Could not capture every native Fronius charge/discharge baseline.",
            }

        # Keep the Fronius pair valid, but do not switch off/on controls when
        # the requested numeric limits and both enables already match.
        if action == "protect_battery":
            # Keep discharge headroom for the non-EV house load only.
            setpoints = (
                (charge_number, max_allowed_pct),
                (discharge_number, protected_discharge_pct),
            )
        elif action == "force_pv_charge":
            # Charge limit is the positive ceiling; the negative discharge
            # limit forces the conservative PV-only minimum charge.
            setpoints = (
                (charge_number, max_allowed_pct),
                (discharge_number, -requested_pct),
            )
        else:
            # Discharge limit is the positive ceiling; the negative charge
            # limit forces only the required minimum discharge.
            setpoints = (
                (discharge_number, max_allowed_pct),
                (charge_number, -requested_pct),
            )
        if not await self._write_fronius_dispatch_setpoints(
            setpoints=setpoints,
            switches=(charge_switch, discharge_switch),
        ):
            restore = await self.async_restore_originals(roles=roles)
            if not restore.get("failures"):
                self._global_dispatch_action = None
            return {
                **decision,
                "status": (
                    "baseline_restore_failed" if restore.get("failures") else "write_failed"
                ),
                "optimizer_authoritative": True,
                "fronius_reference_diagnostics": reference_diagnostics,
                "reason": (
                    "Fronius rejected or did not confirm a global battery-dispatch "
                    "setpoint."
                ),
                "restore": restore,
            }

        self._global_dispatch_action = action
        self._global_dispatch_requested_power_kw = (
            float(decision["requested_power_kw"])
            if action == "force_discharge"
            else None
        )
        return {
            **decision,
            "status": "active",
            "managed": True,
            "optimizer_authoritative": True,
            "fronius_reference_diagnostics": reference_diagnostics,
            "fronius_action": action,
            "target_soc_pct": decision.get(
                "battery_target_soc_pct",
                self._option(
                    CONF_BATTERY_PROTECT_SOC_PCT,
                    DEFAULTS[CONF_BATTERY_PROTECT_SOC_PCT],
                ),
            ),
        }

    async def _apply_fronius(
        self,
        data: dict,
        now: datetime,
        *,
        ev_control: dict | None = None,
    ) -> dict:
        """Apply battery policy, releasing the cap for a priority manual departure."""
        if not self._fronius_watchdog_ready():
            restore_error = await self._restore_fronius_or_error(
                "Fronius is not ready and its previous battery setpoints could not be restored."
            )
            if restore_error:
                return restore_error
            return {
                "status": "not_ready",
                "reason": (
                    "Fronius control requires the mapped battery discharge limit and switch, "
                    "plus the official Fronius auto-revert option."
                ),
            }

        sensor_ages = data.get("sensor_age_seconds", {})
        battery_soc_age = sensor_ages.get("battery_soc")
        if battery_soc_age is None or battery_soc_age > 900:
            restore_error = await self._restore_fronius_or_error(
                "Battery SoC is stale and previous Fronius battery setpoints could not be restored."
            )
            if restore_error:
                return restore_error
            return {
                "status": "stale_battery_soc",
                "reason": "Battery SoC must be fresh within 15 minutes.",
            }

        ev_connection, _connection_age = _boolean_state(
            self.hass, self._option(CONF_EV_CONNECTED_ENTITY), now
        )
        if (
            isinstance(ev_control, dict)
            and ev_control.get("ev_control_confirmed") is False
            and ev_connection is not False
        ):
            # A failed GO-E transition or an unconfirmed manual Force State
            # hand-off must not be followed by the legacy Fronius policy, which
            # has no trustworthy EV allocation. The global optimizer can still
            # apply its conservative household-only discharge cap.
            global_dispatch = await self._apply_global_battery_dispatch(
                data, now, ev_control=ev_control
            )
            if global_dispatch is not None and (
                global_dispatch.get("managed")
                or global_dispatch.get("optimizer_authoritative")
                or global_dispatch.get("status")
                in {"write_failed", "baseline_restore_failed"}
            ):
                return global_dispatch
            restore = await self._release_fronius_control()
            if restore.get("failures"):
                return {
                    "status": "baseline_restore_failed",
                    "reason": (
                        "GO-E control is unconfirmed and previous Fronius "
                        "setpoints could not be restored."
                    ),
                    "restore": restore,
                }
            return {
                "status": "ev_control_unconfirmed",
                "reason": (
                    "Fronius forced dispatch is suppressed because the GO-E "
                    "schedule or requested EV/Reserva allocation was not confirmed. "
                    "Native Fronius self-consumption remains in control."
                ),
                "ev_control_recovery": ev_control.get("control_recovery"),
            }

        manual_trip_priority = bool(
            ev_control
            and ev_control.get("source") == "manual_trip"
            and ev_control.get("priority_override")
            and ev_control.get("grid_limit_overridden")
            and ev_control.get("status") == "default_charge"
        )
        battery_soc = data.get("battery_soc_pct")
        if manual_trip_priority and self._global_dispatch_action is not None:
            # Remove any previous forced charge/discharge direction before
            # releasing the battery for an explicitly urgent manual trip.
            restore = await self._release_fronius_control()
            if restore.get("failures"):
                return {
                    "status": "baseline_restore_failed",
                    "reason": (
                        "The previous Global Optimizer action could not be fully "
                        "restored before granting manual trip battery priority."
                    ),
                    "restore": restore,
                }
        protect_soc = max(
            float(self._option(
                CONF_BATTERY_RESERVE_SOC,
                DEFAULTS[CONF_BATTERY_RESERVE_SOC],
            )),
            float(self._option(
                CONF_BATTERY_PROTECT_SOC_PCT,
                DEFAULTS[CONF_BATTERY_PROTECT_SOC_PCT],
            )),
        )
        if (
            manual_trip_priority
            and battery_soc is not None
            and float(battery_soc) > protect_soc
        ):
            number_id = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY)
            switch_id = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY)
            if not await self._capture_baseline("fronius_discharge_limit", number_id):
                return {
                    "status": "baseline_unavailable",
                    "reason": (
                        "Could not capture the original Fronius discharge limit "
                        "for trip priority."
                    ),
                }
            if not await self._capture_baseline("fronius_discharge_limit_switch", switch_id):
                return {
                    "status": "baseline_unavailable",
                    "reason": (
                        "Could not capture the original Fronius discharge switch "
                        "for trip priority."
                    ),
                }
            number_ok = await self._write_entity(number_id, 100)
            switch_ok = await self._write_entity(switch_id, True)
            if not number_ok or not switch_ok:
                restore_error = await self._restore_fronius_or_error(
                    "Fronius rejected the manual-trip release "
                "and its previous limits could not be restored."
                )
                if restore_error:
                    return restore_error
                return {
                    "status": "write_failed",
                    "reason": "Fronius could not release battery discharge for the priority trip.",
                }
            return {
                "status": "trip_priority_support",
                "limit_pct": 100,
                "battery_soc_pct": battery_soc,
                "protect_soc_pct": protect_soc,
                "reason": (
                    "Manual trip charging has priority. Full battery discharge "
                    "capability is released above the configured battery protection reserve."
                ),
            }

        global_dispatch = await self._apply_global_battery_dispatch(
            data, now, ev_control=ev_control
        )
        if global_dispatch is not None and (
            global_dispatch.get("managed")
            or global_dispatch.get("optimizer_authoritative")
            or global_dispatch.get("status")
            in {"write_failed", "baseline_restore_failed"}
        ):
            return global_dispatch

        if data.get("quarter_import_status") != "ready":
            restore_error = await self._restore_fronius_or_error(
                "Grid projection is unavailable and previous "
                "Fronius battery setpoints could not be restored."
            )
            if restore_error:
                return restore_error
            return {
                "status": "grid_data_unavailable",
                "reason": "A complete, fresh quarter-hour net-grid projection is required.",
            }
        if data.get("pv_forecast_age_seconds") is None or data["pv_forecast_age_seconds"] > 21_600:
            restore_error = await self._restore_fronius_or_error(
                "The PV forecast is stale and previous "
                "Fronius battery setpoints could not be restored."
            )
            if restore_error:
                return restore_error
            return {
                "status": "stale_pv_forecast",
                "reason": "The PV forecast must be no older than six hours.",
            }
        load_age = data.get("load_forecast_sample_age_seconds")
        if load_age is None or load_age > 3600:
            restore_error = await self._restore_fronius_or_error(
                "The household-load sample is stale and "
                "previous Fronius setpoints could not be restored."
            )
            if restore_error:
                return restore_error
            return {
                "status": "stale_load_forecast",
                "reason": "A valid household-load sample no older than one hour is required.",
            }

        pv_points = data.get("pv_forecast_profile_24h", [])
        load_points = data.get("learning_total_load_profile_24h", [])
        pv_energy = self._forecast_energy(pv_points, key="p10")
        load_energy = self._forecast_energy(load_points, key="p90_w")
        plan = recommend_battery_discharge_limit(
            projected_quarter_import_kw=data.get("projected_quarter_import_kw"),
            grid_limit_kw=float(
                self._option(CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW])
            ),
            safety_margin_pct=float(
                self._option(CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT])
            ),
            battery_soc_pct=data.get("battery_soc_pct"),
            pv_next_24h_kwh=pv_energy,
            load_next_24h_kwh=load_energy,
            protect_soc_pct=float(
                self._option(
                    CONF_BATTERY_PROTECT_SOC_PCT,
                    DEFAULTS[CONF_BATTERY_PROTECT_SOC_PCT],
                )
            ),
            saver_discharge_pct=float(
                self._option(
                    CONF_BATTERY_SAVER_DISCHARGE_PCT,
                    DEFAULTS[CONF_BATTERY_SAVER_DISCHARGE_PCT],
                )
            ),
            previous_status=getattr(self, "_legacy_discharge_status", None),
            previous_limit_pct=getattr(self, "_legacy_discharge_limit_pct", None),
        )
        if plan.get("limit_pct") is None:
            restore_error = await self._restore_fronius_or_error(
                "The Fronius plan is unavailable and previous battery limits could not be restored."
            )
            if restore_error:
                return {**restore_error, "decision": plan}
            self._legacy_discharge_status = "normal"
            self._legacy_discharge_limit_pct = 100.0
            return plan
        if float(plan["limit_pct"]) >= 100.0:
            # Peak support is deliberately immediate; normal reserve recovery
            # reaches this branch only after the bounded 10-point release ramp.
            restore_error = await self._restore_fronius_or_error(
                "Native Fronius control should resume, but "
                "previous battery limits could not be restored."
            )
            if restore_error:
                return {**restore_error, "decision": plan}
            self._legacy_discharge_status = plan.get("status")
            self._legacy_discharge_limit_pct = 100.0
            return {**plan, "legacy_controller": True}

        number_id = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY)
        switch_id = self._option(CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY)
        if not await self._capture_baseline("fronius_discharge_limit", number_id):
            return {
                "status": "baseline_unavailable",
                "reason": "Could not read the original Fronius discharge limit.",
            }
        if not await self._capture_baseline("fronius_discharge_limit_switch", switch_id):
            return {
                "status": "baseline_unavailable",
                "reason": "Could not read the original Fronius discharge-limit switch.",
            }

        number_ok = await self._write_entity(number_id, plan["limit_pct"])
        switch_ok = await self._write_entity(switch_id, True)
        if not number_ok or not switch_ok:
            restore = await self.async_restore_originals(
                roles={"fronius_discharge_limit", "fronius_discharge_limit_switch"}
            )
            if restore.get("failures"):
                return {
                    "status": "baseline_restore_failed",
                    "reason": (
                        "The Fronius control write failed and its original values "
                        "could not be completely restored."
                    ),
                    "restore": restore,
                }
            return {
                "status": "write_failed",
                "reason": "The Fronius control entities did not accept the requested value.",
                "restore": restore,
            }
        self._legacy_discharge_status = plan.get("status")
        self._legacy_discharge_limit_pct = float(plan["limit_pct"])
        return {**plan, "legacy_controller": True}

    async def _departure_target(
        self,
        now: datetime,
        *,
        learned_plan: dict | None = None,
    ) -> dict:
        """Prefer a one-off user trip; otherwise use the odometer-based learner."""
        manual = self.history.trip_plan
        if isinstance(manual, dict):
            try:
                departure = datetime.fromisoformat(
                    str(manual["departure_at"]).replace("Z", "+00:00")
                )
                distance_km = float(manual["distance_km"])
            except (KeyError, TypeError, ValueError, OverflowError):
                self.history.clear_trip_plan()
            else:
                if departure.tzinfo is not None and departure > now:
                    energy_wh = required_trip_charge_energy_wh(
                        distance_km=distance_km,
                        consumption_kwh_per_100km=float(self._option(
                            CONF_EV_CONSUMPTION_KWH_PER_100KM,
                            DEFAULTS[CONF_EV_CONSUMPTION_KWH_PER_100KM],
                        )),
                        charging_efficiency_pct=float(self._option(
                            CONF_EV_CHARGING_EFFICIENCY_PCT,
                            DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
                        )),
                        buffer_pct=float(self._option(
                            CONF_EV_TARGET_SOC_BUFFER_PCT,
                            DEFAULTS[CONF_EV_TARGET_SOC_BUFFER_PCT],
                        )),
                    )
                    if energy_wh is None:
                        return {
                            "status": "configuration_error",
                            "departure_at": departure,
                            "distance_km": distance_km,
                            "source": "manual_trip",
                            "reason": (
                                "Trip distance, consumption, charging efficiency or "
                                "energy buffer is outside its safe range."
                            ),
                        }
                    trip_key = f"manual_trip|{departure.isoformat()}|{distance_km:.1f}"
                    return {
                        "status": "manual",
                        "departure_at": departure,
                        "distance_km": round(distance_km, 1),
                        "target_distance_km": round(distance_km, 1),
                        "required_energy_wh": energy_wh,
                        "source": "manual_trip",
                        "trip_key": trip_key,
                    }
                if departure.tzinfo is not None and departure <= now:
                    self.history.clear_trip_plan()

        learned = (
            learned_plan if isinstance(learned_plan, dict) else infer_next_trip_plan(
                self.history.samples,
                now=now,
                timezone_name=self.hass.config.time_zone or "UTC",
                buffer_pct=float(self._option(
                    CONF_EV_TARGET_SOC_BUFFER_PCT,
                    DEFAULTS[CONF_EV_TARGET_SOC_BUFFER_PCT],
                )),
            )
        )
        if learned.get("status") != "learned":
            return learned
        try:
            departure = datetime.fromisoformat(str(learned["departure_at"]).replace("Z", "+00:00"))
            distance_km = float(
                learned.get("target_distance_km", learned.get("median_trip_distance_km"))
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            return {
                "status": "warming_up",
                "reason": "The odometer-based mobility result is incomplete.",
            }
        if departure.tzinfo is None or departure <= now:
            return {
                "status": "warming_up",
                "reason": "The learned departure time is no longer in the future.",
            }

        energy_wh = required_trip_charge_energy_wh(
            distance_km=distance_km,
            consumption_kwh_per_100km=float(self._option(
                CONF_EV_CONSUMPTION_KWH_PER_100KM,
                DEFAULTS[CONF_EV_CONSUMPTION_KWH_PER_100KM],
            )),
            charging_efficiency_pct=float(self._option(
                CONF_EV_CHARGING_EFFICIENCY_PCT,
                DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
            )),
            buffer_pct=float(self._option(
                CONF_EV_TARGET_SOC_BUFFER_PCT,
                DEFAULTS[CONF_EV_TARGET_SOC_BUFFER_PCT],
            )),
        )
        if energy_wh is None:
            return {
                **learned,
                "status": "configuration_error",
                "reason": "The learned distance or EV energy settings are outside safe bounds.",
            }
        trip_key = f"mobility_history|{departure.isoformat()}|{distance_km:.1f}"
        return {
            **learned,
            "departure_at": departure,
            "distance_km": round(distance_km, 1),
            "target_distance_km": round(distance_km, 1),
            "required_energy_wh": energy_wh,
            "source": "mobility_history",
            "trip_key": trip_key,
        }

    def _baseline_recovery_trip(self, data: dict, now: datetime) -> dict | None:
        """Build or preserve an independent ID.4 reserve target without a fake departure."""
        try:
            capacity_kwh = float(self._option(
                CONF_EV_BATTERY_CAPACITY_KWH,
                DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
            ))
            baseline_pct = float(self._option(
                CONF_EV_BASELINE_SOC_PCT,
                DEFAULTS[CONF_EV_BASELINE_SOC_PCT],
            ))
        except (TypeError, ValueError, OverflowError):
            return None
        if (
            not isfinite(capacity_kwh) or not 1 <= capacity_kwh <= 120
            or not isfinite(baseline_pct) or not 20 <= baseline_pct <= 80
        ):
            return None

        trip_key = f"battery_baseline|{baseline_pct:.1f}|{capacity_kwh:.2f}"
        existing = self.history.ev_energy_plan
        if (
            isinstance(existing, dict)
            and existing.get("source") == "battery_baseline"
            and existing.get("trip_key") == trip_key
            and existing.get("status") == "ready"
        ):
            # Once the baseline plan has frozen its VW snapshot, subsequent
            # cloud updates must not disarm it. GO-E session energy is the
            # only progress signal until the car is unplugged or the target is met.
            return {
                "status": "baseline_recovery",
                "source": "battery_baseline",
                "trip_key": trip_key,
                "departure_at": None,
                "required_energy_wh": 0.0,
                "distance_km": 0.0,
                "baseline_soc_target_pct": baseline_pct,
            }

        try:
            planning_soc = float(data.get("ev_planning_soc_pct"))
            age = float(data.get("ev_planning_soc_age_seconds"))
        except (TypeError, ValueError, OverflowError):
            return None
        if (
            data.get("ev_planning_soc_status") != "ok"
            or not isfinite(planning_soc) or not 0 <= planning_soc <= 100
            or not isfinite(age) or not 0 <= age <= EV_SOC_PLANNING_MAX_AGE_SECONDS
            or planning_soc >= baseline_pct - 1.0
        ):
            return None
        return {
            "status": "baseline_recovery",
            "source": "battery_baseline",
            "trip_key": trip_key,
            "departure_at": None,
            "required_energy_wh": 0.0,
            "distance_km": 0.0,
            "baseline_soc_target_pct": baseline_pct,
        }

    async def _get_or_create_ev_energy_plan(
        self,
        trip: dict,
        data: dict,
        now: datetime,
        journey_ac_energy_wh: float | None,
        *,
        connected: bool | None = False,
        charging_power_w: float | None = None,
    ) -> dict:
        """Freeze an ID.4 planning snapshot and add the configured SoC floor to trips."""
        trip_key = trip.get("trip_key")
        if not trip_key or journey_ac_energy_wh is None:
            return {
                "status": "unavailable",
                "reason": "No complete trip identity or energy target is available.",
            }

        existing = self.history.ev_energy_plan
        if (
            isinstance(existing, dict)
            and existing.get("trip_key") == trip_key
            and existing.get("status") == "ready"
            and existing.get("minimum_target_soc_pct") == float(self._option(
                CONF_EV_BASELINE_SOC_PCT,
                DEFAULTS[CONF_EV_BASELINE_SOC_PCT],
            ))
            and existing.get("battery_capacity_kwh") == round(float(self._option(
                CONF_EV_BATTERY_CAPACITY_KWH,
                DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
            )), 2)
            and existing.get("journey_ac_energy_wh") == round(float(journey_ac_energy_wh))
        ):
            plan = dict(existing)
            if plan.get("source") == "battery_baseline" and connected is not False:
                _, wh_entity_id = self._goe_energy_limit_entities()
                session_wh, session_age, session_error = self._goe_session_energy_wh(
                    wh_entity_id, now
                )
                if session_error or session_wh is None:
                    return {
                        "status": "waiting_for_energy_estimate",
                        "reason": (
                            "The fresh GO-E session-energy counter is unavailable. "
                            "Baseline charging is paused; the last saved deficit is "
                            "not reused as a live authorization."
                        ),
                        "session_energy_age_seconds": session_age,
                    }
                try:
                    start_wh = float(plan.get("goe_session_start_wh", 0.0))
                    initial_target = float(
                        plan.get(
                            "initial_charge_energy_shortfall_wh",
                            plan.get("charge_energy_shortfall_wh"),
                        )
                    )
                    last_session_wh = float(
                        plan.get(
                            "goe_session_last_wh",
                            plan.get("goe_session_energy_at_plan_wh", start_wh),
                        )
                    )
                    persisted_session_wh = float(
                        plan.get("goe_session_persisted_wh", start_wh)
                    )
                    current_session_wh = float(session_wh)
                except (TypeError, ValueError, OverflowError):
                    return {
                        "status": "waiting_for_energy_estimate",
                        "reason": "The stored GO-E session-energy ledger is invalid.",
                        "session_energy_age_seconds": session_age,
                    }
                if current_session_wh < last_session_wh - 25.0:
                    return {
                        "status": "waiting_for_energy_estimate",
                        "reason": (
                            "The GO-E session-energy counter decreased during the "
                            "same connected session. Baseline recovery is paused "
                            "until a new, continuous session ledger is confirmed."
                        ),
                        "session_energy_age_seconds": session_age,
                    }
                delivered_wh = max(0.0, current_session_wh - start_wh)
                remaining_wh = max(0.0, initial_target - delivered_wh)
                plan.update(
                    {
                        "session_energy_wh": round(current_session_wh),
                        "session_energy_age_seconds": round(session_age or 0),
                        "session_energy_last_wh": round(current_session_wh),
                        "goe_session_last_wh": round(current_session_wh),
                        "session_progress_ac_wh": round(delivered_wh),
                        "remaining_charge_energy_wh": round(remaining_wh),
                        "charge_energy_shortfall_wh": int(ceil(remaining_wh)),
                        "baseline_recovered": remaining_wh <= 100,
                    }
                )
                if remaining_wh <= 100:
                    plan["charge_energy_shortfall_wh"] = 0
                self.history.set_ev_energy_plan(plan)
                # Persist the monotonic session meter periodically. A restart
                # cannot re-authorize a large amount already delivered.
                if (
                    current_session_wh - persisted_session_wh >= 250.0
                    or remaining_wh <= 100
                ):
                    plan["goe_session_persisted_wh"] = round(current_session_wh)
                    self.history.set_ev_energy_plan(plan)
                    await self.history.async_save(force=True)
                else:
                    await self.history.async_save()
            return plan

        try:
            capacity_kwh = float(self._option(
                CONF_EV_BATTERY_CAPACITY_KWH,
                DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
            ))
            efficiency_pct = float(self._option(
                CONF_EV_CHARGING_EFFICIENCY_PCT,
                DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
            ))
            journey_ac_wh = float(journey_ac_energy_wh)
            baseline_pct = float(self._option(
                CONF_EV_BASELINE_SOC_PCT,
                DEFAULTS[CONF_EV_BASELINE_SOC_PCT],
            ))
        except (TypeError, ValueError, OverflowError):
            return {
                "status": "waiting_for_energy_estimate",
                "reason": "Configure usable ID.4 battery capacity and valid charging efficiency.",
            }

        if (
            not isfinite(capacity_kwh) or not 1 <= capacity_kwh <= 120
            or not isfinite(efficiency_pct) or not 80 <= efficiency_pct <= 100
            or not isfinite(journey_ac_wh) or not 0 <= journey_ac_wh <= 200_000
            or (0 < journey_ac_wh < 100)
            or not isfinite(baseline_pct) or not 20 <= baseline_pct <= 80
        ):
            return {
                "status": "waiting_for_energy_estimate",
                "reason": (
                    "Usable ID.4 capacity, baseline SoC, efficiency or journey "
                    "energy is invalid."
                ),
            }

        battery_capacity_wh = capacity_kwh * 1000.0
        minimum_battery_wh = battery_capacity_wh * baseline_pct / 100.0
        efficiency = efficiency_pct / 100.0
        planning_soc = None
        planning_soc_age = None
        planning_soc_updated_at = None
        session_wh = 0.0
        session_start_wh = 0.0
        session_age = None
        available_battery_wh = None

        # A previous frozen snapshot plus fresh GO-E session energy is a valid
        # energy ledger for a still-connected car. It avoids delayed VW telemetry
        # during charging and allows later plans to include already delivered Wh.
        if connected is not False:
            _, wh_entity_id = self._goe_energy_limit_entities()
            session_wh, session_age, session_error = self._goe_session_energy_wh(
                wh_entity_id, now
            )
            try:
                charging_is_active = (
                    charging_power_w is not None
                    and abs(float(charging_power_w)) > 150
                )
            except (TypeError, ValueError, OverflowError):
                charging_is_active = True
            anchor = (
                existing
                if isinstance(existing, dict) and existing.get("status") == "ready"
                else None
            )
            if (
                not session_error
                and session_wh is not None
                and float(session_wh) > 25.0
                and anchor is not None
            ):
                try:
                    anchor_available = float(anchor["available_battery_energy_wh"])
                    anchor_start = float(anchor.get("goe_session_start_wh", 0.0))
                    anchor_capacity = float(anchor["battery_capacity_kwh"])
                    anchor_efficiency = float(anchor["charging_efficiency_pct"]) / 100.0
                    same_session = (
                        abs(anchor_capacity - capacity_kwh) < 0.05
                        and abs(anchor_efficiency - efficiency) < 0.001
                        and float(session_wh) >= anchor_start - 25.0
                    )
                    if same_session:
                        delivered_ac_wh = max(0.0, float(session_wh) - anchor_start)
                        # The new plan's energy target is calculated from this
                        # updated available-energy estimate, so its GO-E progress
                        # ledger must start at the current session reading.
                        session_start_wh = float(session_wh)
                        available_battery_wh = min(
                            battery_capacity_wh,
                            anchor_available + delivered_ac_wh * efficiency,
                        )
                        planning_soc = float(anchor["planning_soc_pct"])
                        planning_soc_age = anchor.get("planning_soc_age_seconds")
                        planning_soc_updated_at = anchor.get("planning_soc_updated_at")
                except (KeyError, TypeError, ValueError, OverflowError):
                    available_battery_wh = None
            if available_battery_wh is None:
                if session_error or session_wh is None or session_wh > 0.0 or charging_is_active:
                    return {
                        "status": "waiting_for_energy_estimate",
                        "reason": (
                            "A fresh ID.4 planning snapshot or a previous frozen snapshot "
                            "with a continuous, fresh GO-E session-energy ledger is required. "
                            "ID.4 telemetry is never sampled during active charging."
                        ),
                        "session_energy_age_seconds": session_age,
                    }
                session_start_wh = float(session_wh)

        if available_battery_wh is None:
            try:
                planning_soc = float(data.get("ev_planning_soc_pct"))
                planning_soc_age = float(data.get("ev_planning_soc_age_seconds"))
                planning_soc_updated_at = data.get("ev_planning_soc_updated_at")
            except (TypeError, ValueError, OverflowError):
                return {
                    "status": "waiting_for_energy_estimate",
                    "reason": (
                        "Map an ID.4 planning-only SoC entity and configure usable "
                        "battery capacity."
                    ),
                }
            if (
                data.get("ev_planning_soc_status") != "ok"
                or not isfinite(planning_soc) or not 0 <= planning_soc <= 100
                or not isfinite(planning_soc_age)
                or not 0 <= planning_soc_age <= EV_SOC_PLANNING_MAX_AGE_SECONDS
            ):
                return {
                    "status": "waiting_for_energy_estimate",
                    "reason": (
                        "A valid ID.4 planning SoC snapshot no older than 24 hours "
                        "is required."
                    ),
                    "planning_soc_status": data.get("ev_planning_soc_status"),
                    "planning_soc_age_seconds": data.get("ev_planning_soc_age_seconds"),
                }
            available_battery_wh = battery_capacity_wh * planning_soc / 100.0

        shortfall_ac_wh = required_ev_charge_shortfall_ac_wh(
            journey_ac_energy_wh=journey_ac_wh,
            available_battery_energy_wh=available_battery_wh,
            charging_efficiency_pct=efficiency_pct,
            minimum_battery_energy_wh=minimum_battery_wh,
            battery_capacity_wh=battery_capacity_wh,
        )
        if shortfall_ac_wh is None:
            return {
                "status": "waiting_for_energy_estimate",
                "reason": (
                    "The calculated ID.4 trip-plus-baseline energy target is "
                    "outside safe bounds."
                ),
            }

        plan = {
            "status": "ready",
            "trip_key": str(trip_key),
            "source": trip.get("source", trip.get("status")),
            "created_at": now.isoformat(),
            "departure_at": (
                trip.get("departure_at").isoformat()
                if isinstance(trip.get("departure_at"), datetime)
                else trip.get("departure_at")
            ),
            "planning_soc_pct": round(float(planning_soc), 1),
            "planning_soc_updated_at": planning_soc_updated_at,
            "planning_soc_age_seconds": (
                round(float(planning_soc_age))
                if planning_soc_age is not None
                else None
            ),
            "battery_capacity_kwh": round(capacity_kwh, 2),
            "charging_efficiency_pct": round(efficiency_pct, 1),
            "minimum_target_soc_pct": round(baseline_pct, 1),
            "minimum_battery_energy_wh": round(minimum_battery_wh),
            "target_battery_energy_wh": round(
                min(
                    battery_capacity_wh,
                    minimum_battery_wh + journey_ac_wh * efficiency,
                )
            ),
            "effective_minimum_battery_energy_wh": round(
                max(
                    0.0,
                    min(battery_capacity_wh, minimum_battery_wh + journey_ac_wh * efficiency)
                    - journey_ac_wh * efficiency,
                )
            ),
            "effective_minimum_target_soc_pct": round(
                max(
                    0.0,
                    min(
                        battery_capacity_wh,
                        minimum_battery_wh + journey_ac_wh * efficiency,
                    )
                    - journey_ac_wh * efficiency,
                )
                / battery_capacity_wh
                * 100.0,
                1,
            ),
            "target_capacity_limited": (
                minimum_battery_wh + journey_ac_wh * efficiency
                > battery_capacity_wh + 1.0
            ),
            "trip_energy_exceeds_capacity": (
                journey_ac_wh * efficiency > battery_capacity_wh + 1.0
            ),
            "journey_distance_km": trip.get("distance_km"),
            "journey_ac_energy_wh": round(journey_ac_wh),
            "journey_battery_energy_wh": round(journey_ac_wh * efficiency),
            "available_battery_energy_wh": round(available_battery_wh),
            "charge_energy_shortfall_wh": int(shortfall_ac_wh),
            "initial_charge_energy_shortfall_wh": int(shortfall_ac_wh),
            "goe_session_start_wh": round(session_start_wh, 1),
            "goe_session_energy_at_plan_wh": round(float(session_wh or 0.0), 1),
            "goe_session_last_wh": round(float(session_wh or 0.0), 1),
            "goe_session_persisted_wh": round(float(session_wh or 0.0), 1),
        }
        self.history.set_ev_energy_plan(plan)
        await self.history.async_save(force=True)
        return plan

    @staticmethod
    def _default_charge_commands(
        *,
        current_entity: str,
        current_a: int,
        pv_surplus_entity: str,
        allow_pause_entity: str,
        phase_mode_entity: str | None,
        phase_mode: str | None,
        logic_mode_entity: str,
    ) -> tuple[tuple[str, object], ...]:
        """Build the immediate-charging setpoints without the PV-only restriction."""
        return (
            (current_entity, current_a),
            (pv_surplus_entity, False),
            (allow_pause_entity, True),
            *(
                ((phase_mode_entity, phase_mode),)
                if phase_mode_entity and phase_mode is not None
                else ()
            ),
            (logic_mode_entity, GOE_LMO_DEFAULT),
        )

    def _same_trip(
        self,
        trip: dict,
        departure: datetime | None,
        target_energy_wh: float | None,
    ) -> bool:
        """Return true only while the same learned/manual energy target is active."""
        trip_key = trip.get("trip_key")
        if not trip_key or departure is None or target_energy_wh is None:
            return False
        return self._last_ev_action.get("trip_key") == trip_key

    def _safe_active_trip_current(
        self,
        data: dict,
        *,
        current_ev_power_w: float | None,
        phases: int,
        current_limits: tuple[int, int, int] | None,
        current_cap_a: int,
        allow_existing_manual_override: bool,
    ) -> int | None:
        """Return a live, step-aligned current cap for an already armed trip."""
        if current_limits is None or phases not in {1, 3}:
            return None
        try:
            minimum, maximum, step = current_limits
            cap = min(int(current_cap_a), int(maximum))
            if allow_existing_manual_override:
                available = cap
            else:
                projected = float(data.get("projected_quarter_net_import_kw"))
                ev_power = float(current_ev_power_w)
                limit_kw = float(
                    self._option(CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW])
                )
                margin_pct = float(
                    self._option(CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT])
                )
                if not all(
                    isfinite(value)
                    for value in (projected, ev_power, limit_kw, margin_pct)
                ):
                    return None
                safe_import_w = limit_kw * 1000.0 * (
                    1.0 - max(0.0, min(50.0, margin_pct)) / 100.0
                )
                non_ev_import_w = projected * 1000.0 - max(0.0, ev_power)
                available = min(
                    cap,
                    floor(max(0.0, safe_import_w - non_ev_import_w) / (230.0 * phases)),
                )
            if available < minimum:
                return None
            normalized = normalize_number_setpoint(
                available,
                minimum,
                maximum,
                step,
                round_down=True,
            )
            if normalized is None or normalized < minimum:
                return None
            return int(round(normalized))
        except (TypeError, ValueError, OverflowError):
            return None

    def _stabilize_trip_schedule(
        self,
        schedule: dict,
        trip: dict,
        *,
        departure: datetime | None,
        target_energy_wh: float | None,
        now: datetime,
        current_limit_a: int,
        phase_control_available: bool,
        timezone_name: str,
        allow_active_plan_hold: bool = False,
        safe_current_a: int | None = None,
    ) -> dict:
        """Keep a confirmed Next Trip plan stable for the same unchanged trip."""
        previous = self._last_ev_action
        if (
            not self._same_trip(trip, departure, target_energy_wh)
            or departure is None
            or target_energy_wh is None
            or departure <= now
        ):
            return schedule

        previous_status = previous.get("status")
        if previous_status == "automatic_stop":
            # The frozen EV energy target is part of the trip identity. A changed
            # target (e.g. edited trip/configuration) must be planned afresh.
            previous_target = previous.get("goe_target_energy_wh")
            try:
                target_changed = (
                    previous_target is not None
                    and abs(float(previous_target) - float(target_energy_wh)) > 1.0
                )
            except (TypeError, ValueError, OverflowError):
                target_changed = True
            if target_changed or not allow_active_plan_hold or safe_current_a is None:
                return schedule

            try:
                previous_phases = int(
                    previous.get("charging_phases") or schedule.get("phases") or 3
                )
                previous_current = int(previous.get("scheduled_current_a"))
            except (TypeError, ValueError, OverflowError):
                return schedule
            if previous_phases not in {1, 3} or not 1 <= previous_current <= current_limit_a:
                return schedule

            # Never raise current during an already armed session. Reduce it only
            # when fresh quarter-hour/grid telemetry proves the old value is no
            # longer safe for the same phase configuration.
            retained_current = min(previous_current, int(safe_current_a))
            if retained_current < 1:
                return schedule
            held_from_mode = schedule.get("mode")
            held_reason = str(schedule.get("reason") or "")
            return {
                **schedule,
                "mode": "automatic_stop",
                "reason": (
                    "The previously confirmed GO-E Next Trip plan is retained for "
                    "the same trip. A transient ECO/Default recalculation does not "
                    "disarm it; the current limit is only reduced when fresh grid "
                    "telemetry requires it. "
                    f"Latest calculation: {held_from_mode} — {held_reason}"
                ),
                "energy_wh": target_energy_wh,
                "target_energy_wh": target_energy_wh,
                "current_a": retained_current,
                "recommended_current_a": retained_current,
                "stop_time_seconds": stop_time_seconds(departure, timezone_name),
                "phases": previous_phases,
                "phase_mode": (
                    ("1" if previous_phases == 1 else "2")
                    if phase_control_available
                    else None
                ),
                "deadline_at_risk": schedule.get("deadline_feasible") is False,
                "active_plan_held": True,
                "active_plan_previous_current_a": previous_current,
                "active_plan_hold_reason": held_from_mode,
            }

        return schedule

    def _should_restore_goe_schedule_baseline(self, next_mode: str) -> bool:
        """Restore scheduled setpoints when leaving or recovering an uncertain Next Trip."""
        leaving_next_trip = (
            self._goe_applied_mode == "automatic_stop"
            and next_mode != "automatic_stop"
        )
        default_modes = {
            "default_charge",
            "default_charge_target_reached",
            "default_charge_waiting_for_energy",
        }
        leaving_default_charge = (
            self._goe_applied_mode in default_modes
            and next_mode not in default_modes | {"automatic_stop"}
        )
        return (
            leaving_next_trip
            or leaving_default_charge
            or self._goe_baseline_restore_pending
        )


    async def _release_goe_reserve_hold(self) -> dict:
        """Release only a HEMS-owned GO-E Force State hold and verify restoration."""
        result = await self._apply_goe_ev_pv_priority(
            reserve_first=False,
            schedule_mode="control_unavailable",
        )
        if result.get("status") in {
            "restore_failed",
            "release_waiting_for_entity",
            "baseline_recovery_blocked",
        }:
            self._baseline_recovery_blocked = True
            return {
                "status": "force_state_restore_failed",
                "reason": (
                    "The saved GO-E Force State could not be safely restored; "
                    "HEMS retains the recovery baseline for a later retry."
                ),
                "ev_pv_allocation": result,
            }
        return result

    async def _apply_goe(self, data: dict, now: datetime) -> dict:
        """Use the existing go-e integration's ECO and Automatic Stop modes."""
        required_entities = (
            self._option(CONF_EV_CONNECTED_ENTITY),
            self._option(CONF_GOE_PV_SURPLUS_SWITCH_ENTITY),
            self._option(CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY),
            self._option(CONF_GOE_LOGIC_MODE_ENTITY),
            self._option("pv_power_entity"),
        )
        if not all(required_entities):
            release = await self._release_goe_reserve_hold()
            if release.get("status") == "force_state_restore_failed":
                return release
            reason = (
                "Map the go-e connection, PV-surplus, pause, logic-mode and PV-generation "
                "entities before enabling go-e control."
            )
            self._set_pv_data_status("not_configured", reason, now=now)
            return {
                "status": "not_configured",
                "reason": reason,
                "ev_pv_allocation": release,
            }

        config_entry_id, binding_error = self._goe_service_config_id()
        if binding_error:
            release = await self._release_goe_reserve_hold()
            if release.get("status") == "force_state_restore_failed":
                return release
            self._set_pv_data_status("configuration_error", binding_error, now=now)
            return {
                "status": "configuration_error",
                "reason": binding_error,
                "ev_pv_allocation": release,
            }
        self._goe_config_entry_id = config_entry_id
        self._pv_data_diagnostics["config_entry_id"] = config_entry_id

        if not self.hass.services.has_service(GOE_DOMAIN, GOE_PV_DATA_SERVICE):
            release = await self._release_goe_reserve_hold()
            if release.get("status") == "force_state_restore_failed":
                return release
            reason = "The go-e APIv2 set_pv_data service is unavailable."
            self._set_pv_data_status("service_missing", reason, now=now)
            return {
                "status": "goe_service_missing",
                "reason": reason,
                "ev_pv_allocation": release,
            }

        connected, connection_age = _boolean_state(
            self.hass, self._option(CONF_EV_CONNECTED_ENTITY), now
        )
        if connected is None:
            release = await self._release_goe_reserve_hold()
            if release.get("status") == "force_state_restore_failed":
                return release
            reason = "The vehicle connection signal is unavailable or stale."
            self._set_pv_data_status("connection_unavailable", reason, now=now)
            return {
                "status": "connection_unavailable",
                "reason": reason,
                "connection_age_seconds": connection_age,
                "ev_pv_allocation": release,
            }
        if not connected:
            # Release any optimizer-owned GO-E hold promptly, even if a later
            # phase/configuration validation exits this control cycle early.
            await self._apply_goe_ev_pv_priority(
                reserve_first=False,
                schedule_mode="disconnected",
            )
            self._set_pv_data_status(
                "waiting_for_vehicle",
                "PV telemetry is sent only while the vehicle is physically connected.",
                now=now,
            )
            pending_plan = self.history.ev_energy_plan
            if isinstance(pending_plan, dict) and pending_plan.get("source") == "battery_baseline":
                self.history.clear_ev_energy_plan()
                await self.history.async_save(force=True)

        sensor_ages = data.get("sensor_age_seconds", {})
        # The EV charging-power input is accepted only from the mapped GO-E
        # charger. Coordinator validation rejects vehicle-cloud power sources.
        ev_power = data.get("ev_charging_power_w")
        ev_power_age = sensor_ages.get("ev_charging_power")
        if ev_power_age is None or ev_power_age > 60:
            ev_power = None
        trip = await self._departure_target(
            now, learned_plan=data.get("mobility_learning")
        )
        departure = (
            trip.get("departure_at")
            if isinstance(trip.get("departure_at"), datetime)
            else None
        )
        target_energy_wh = trip.get("required_energy_wh")
        if not isinstance(target_energy_wh, (int, float)):
            target_energy_wh = None

        # Maintain the independent reserve when no journey is within the
        # native GO-E planning horizon. Baseline recovery has no artificial
        # departure time and never configures the Next Trip stop-time field.
        trip_horizon_seconds = (
            (departure.astimezone(UTC) - now.astimezone(UTC)).total_seconds()
            if departure is not None
            else None
        )
        if departure is None or trip_horizon_seconds > 24 * 3600:
            baseline_trip = self._baseline_recovery_trip(data, now) if connected else None
            if baseline_trip is not None:
                trip = baseline_trip
                departure = None
                target_energy_wh = 0.0
            elif departure is not None and trip_horizon_seconds > 24 * 3600:
                trip = {**trip, "required_energy_wh": None}
                target_energy_wh = None
        phases = int(
            self._option(CONF_EV_CHARGING_PHASES, DEFAULTS[CONF_EV_CHARGING_PHASES])
        )
        current_limits = self._goe_current_limits()
        phase_mode_id = self._option(CONF_GOE_PHASE_MODE_ENTITY)
        phase_control_available = False
        if phase_mode_id:
            phase_state = self.hass.states.get(phase_mode_id)
            phase_options = (
                phase_state.attributes.get("options")
                if phase_state is not None
                else None
            )
            registry = er.async_get(self.hass)
            amp_entry = registry.async_get(
                self._option(CONF_GOE_CURRENT_LIMIT_ENTITY)
            )
            phase_entry = registry.async_get(phase_mode_id)
            same_goe_device = bool(
                amp_entry
                and phase_entry
                and amp_entry.platform == GOE_DOMAIN
                and phase_entry.platform == GOE_DOMAIN
                and amp_entry.device_id
                and amp_entry.device_id == phase_entry.device_id
            )
            if (
                not same_goe_device
                or phase_state is None
                or phase_state.state in {"unknown", "unavailable", "none", ""}
                or not isinstance(phase_options, (list, tuple))
                or not {"0", "1", "2"}.issubset({str(option) for option in phase_options})
            ):
                release = await self._release_goe_reserve_hold()
                if release.get("status") == "force_state_restore_failed":
                    return release
                return {
                    "status": "phase_mode_unavailable",
                    "reason": (
                        "The mapped go-e phase-mode select must expose the live options "
                        "0 (automatic), 1 (single phase) and 2 (three phases)."
                    ),
                    "ev_pv_allocation": release,
                }
            phase_control_available = True
        current_min_a, current_max_a, current_step_a = (
            current_limits if current_limits is not None else (6, 0, 1)
        )
        configured_current_cap_a = int(
            self._option(
                CONF_EV_MAX_CHARGING_CURRENT_A,
                DEFAULTS[CONF_EV_MAX_CHARGING_CURRENT_A],
            )
        )
        effective_current_cap_a = (
            int(
                normalize_number_setpoint(
                    min(configured_current_cap_a, current_max_a),
                    current_min_a,
                    current_max_a,
                    current_step_a,
                    round_down=True,
                )
                or 0
            )
            if current_limits is not None
            else 0
        )
        previous_phases = None
        if self._same_trip(trip, departure, target_energy_wh):
            previous_status = self._last_ev_action.get("status")
            if previous_status in {
                "automatic_stop",
                "default_charge",
                "default_charge_target_reached",
                "default_charge_waiting_for_energy",
            }:
                previous_phases = self._last_ev_action.get("charging_phases")

        # ID.4 SoC is read only when a new trip energy plan is created.
        # The stored GO-E Wh target is immutable for this trip; the live loop
        # uses only GO-E telemetry and HEMS-owned measurements/calculations.
        energy_plan = await self._get_or_create_ev_energy_plan(
            trip,
            data,
            now,
            float(target_energy_wh) if target_energy_wh is not None else None,
            connected=connected,
            charging_power_w=ev_power,
        )
        control_energy_wh = (
            float(energy_plan["charge_energy_shortfall_wh"])
            if energy_plan.get("status") == "ready"
            else None
        )
        energy_estimate_ready = control_energy_wh is not None
        available_energy_wh = energy_plan.get("available_battery_energy_wh")

        # A fresh ID.4 snapshot may establish that the independent baseline is
        # already met even when no journey currently falls inside the GO-E
        # scheduling horizon. This remains planning-only and never feeds live
        # charging regulation.
        optimizer_ev_shortfall_wh = control_energy_wh
        optimizer_ev_energy_basis = (
            "trip_energy_plan" if energy_estimate_ready else "unknown"
        )
        if optimizer_ev_shortfall_wh is None and target_energy_wh is None:
            try:
                planning_soc = float(data.get("ev_planning_soc_pct"))
                planning_soc_age = float(data.get("ev_planning_soc_age_seconds"))
                baseline_soc_pct = float(
                    self._option(
                        CONF_EV_BASELINE_SOC_PCT,
                        DEFAULTS[CONF_EV_BASELINE_SOC_PCT],
                    )
                )
            except (TypeError, ValueError, OverflowError):
                planning_soc = planning_soc_age = None
                baseline_soc_pct = None
            if (
                data.get("ev_planning_soc_status") == "ok"
                and planning_soc is not None
                and planning_soc_age is not None
                and isfinite(planning_soc)
                and isfinite(planning_soc_age)
                and 0 <= planning_soc <= 100
                and 0 <= planning_soc_age <= EV_SOC_PLANNING_MAX_AGE_SECONDS
                and baseline_soc_pct is not None
                and planning_soc >= baseline_soc_pct
            ):
                optimizer_ev_shortfall_wh = 0.0
                optimizer_ev_energy_basis = "planning_snapshot_baseline_satisfied"

        if trip.get("source") == "battery_baseline":
            baseline_charge_active = (
                self._goe_applied_mode == "default_charge"
                and self._last_ev_action.get("source") == "battery_baseline"
            )
            grid_export_age = sensor_ages.get("grid_export_power")
            if grid_export_age is None:
                grid_export_age = sensor_ages.get("grid_power")
            household_load_p90 = data.get("learned_house_load_next_hour_p90_w")
            if household_load_p90 is None:
                household_load_p90 = data.get("house_base_load_power_w")
            schedule = plan_ev_baseline_recovery(
                connected=connected,
                required_energy_wh=control_energy_wh,
                pv_forecast_next_hour_w=data.get("pv_forecast_next_hour_w"),
                pv_forecast_age_seconds=data.get("pv_forecast_age_seconds"),
                pv_forecast_coverage_pct=data.get(
                    "pv_forecast_next_hour_coverage_pct"
                ),
                household_load_forecast_p90_w=household_load_p90,
                grid_export_power_w=data.get("grid_export_power_w"),
                grid_export_age_seconds=grid_export_age,
                projected_quarter_net_import_kw=data.get(
                    "projected_quarter_net_import_kw"
                ),
                current_ev_power_w=ev_power,
                grid_limit_kw=float(
                    self._option(CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW])
                ),
                safety_margin_pct=float(
                    self._option(CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT])
                ),
                max_current_a=effective_current_cap_a,
                min_current_a=current_min_a,
                current_step_a=current_step_a,
                phases=phases,
                phase_control_available=phase_control_available,
                baseline_charge_active=baseline_charge_active,
            )
        else:
            schedule = plan_ev_charge_with_phase_control(
                phase_control_available=phase_control_available,
                preferred_phases=previous_phases,
                priority_override=trip.get("source") == "manual_trip",
                connected=connected,
                departure_at=departure,
                now=now,
                timezone_name=self.hass.config.time_zone or "UTC",
                required_energy_wh=control_energy_wh,
                projected_quarter_net_import_kw=data.get(
                    "projected_quarter_net_import_kw"
                ),
                current_ev_power_w=ev_power,
                grid_limit_kw=float(
                    self._option(CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW])
                ),
                safety_margin_pct=float(
                    self._option(CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT])
                ),
                max_current_a=effective_current_cap_a,
                min_current_a=current_min_a,
                current_step_a=current_step_a,
                phases=phases,
                schedule_lead_hours=int(
                    self._option(
                        CONF_EV_SCHEDULE_LEAD_HOURS,
                        DEFAULTS[CONF_EV_SCHEDULE_LEAD_HOURS],
                    )
                ),
                charging_efficiency_pct=float(
                    self._option(
                        CONF_EV_CHARGING_EFFICIENCY_PCT,
                        DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
                    )
                ),
            )
        if target_energy_wh is not None and not energy_estimate_ready:
            schedule = {
                **schedule,
                "mode": "eco",
                "planning_status": "waiting_for_energy_estimate",
                "reason": energy_plan.get("reason"),
            }
        elif (
            trip.get("source") == "battery_baseline"
            and energy_estimate_ready
            and control_energy_wh <= 100
        ):
            schedule = {
                **schedule,
                "mode": "eco",
                "planning_status": "baseline_recovered",
                "reason": (
                    "The GO-E session energy ledger confirms that the configured "
                    "ID.4 baseline SoC target has been restored. Return to PV ECO."
                ),
            }
        elif target_energy_wh is not None and control_energy_wh <= 100:
            schedule = {
                **schedule,
                "mode": "eco",
                "planning_status": "trip_energy_already_available",
                "reason": (
                    "The stored planning snapshot shows that the vehicle already has "
                    "enough energy for the trip while respecting the configured baseline."
                ),
            }

        pv_telemetry_issue = self._pv_telemetry_issue(data)
        if schedule.get("mode") == "automatic_stop" and pv_telemetry_issue:
            schedule = {
                **schedule,
                "mode": "eco",
                "reason": (
                    "Scheduled grid top-up is blocked because PV/battery telemetry "
                    f"is not ready: {pv_telemetry_issue}"
                ),
            }

        if (
            connected
            and departure is not None
            and target_energy_wh is not None
            and current_limits is None
        ):
            schedule = {
                **schedule,
                "mode": "eco",
                "reason": (
                    "The live go-e current min/max/step or 16 A adapter state cannot "
                    "be verified; scheduled grid charging is blocked."
                ),
            }

        # A confirmed Next Trip stays armed through planner-only changes (for
        # example, an ECO-window recalculation). It never overrides hard
        # telemetry/freshness, grid-headroom, connection or EV-completion gates.
        # If any of those prerequisites is no longer valid, the plan is not held.
        previous_action_status = self._last_ev_action.get("status")
        previous_target = self._last_ev_action.get("goe_target_energy_wh")
        stabilization_target_wh = control_energy_wh
        if stabilization_target_wh is None:
            try:
                stabilization_target_wh = (
                    float(previous_target) if previous_target is not None else None
                )
            except (TypeError, ValueError, OverflowError):
                stabilization_target_wh = None
        energy_completion_confirmed = bool(
            energy_estimate_ready
            and control_energy_wh is not None
            and control_energy_wh <= 100
        )
        active_plan_telemetry_ready = bool(
            connected
            and departure is not None
            and departure > now
            and not energy_completion_confirmed
            and current_limits is not None
            and data.get("quarter_import_status") == "ready"
            and data.get("projected_quarter_net_import_kw") is not None
            and ev_power is not None
            and ev_power_age is not None
            and ev_power_age <= 60
            and pv_telemetry_issue is None
        )
        previous_phase = None
        try:
            if previous_action_status == "automatic_stop":
                previous_phase = int(self._last_ev_action.get("charging_phases"))
        except (TypeError, ValueError, OverflowError):
            previous_phase = None
        previous_manual_override = bool(
            self._last_ev_action.get("source") == "manual_trip"
            and self._last_ev_action.get("priority_override")
            and self._last_ev_action.get("grid_limit_overridden")
        )
        safe_hold_current = (
            self._safe_active_trip_current(
                data,
                current_ev_power_w=ev_power,
                phases=previous_phase,
                current_limits=current_limits,
                current_cap_a=effective_current_cap_a,
                allow_existing_manual_override=previous_manual_override,
            )
            if active_plan_telemetry_ready and previous_phase in {1, 3}
            else None
        )
        # An armed Next Trip already has a charger-side ATE limit, so a temporary
        # stale WH session counter must not disarm it. Default/Basic is handled by
        # its separate fresh-WH/DWO guard below and is never held without that proof.
        active_hold_allowed = bool(
            active_plan_telemetry_ready
            and stabilization_target_wh is not None
            and previous_action_status == "automatic_stop"
        )
        schedule = self._stabilize_trip_schedule(
            schedule,
            trip,
            departure=departure,
            target_energy_wh=stabilization_target_wh,
            now=now,
            current_limit_a=effective_current_cap_a,
            phase_control_available=phase_control_available,
            timezone_name=self.hass.config.time_zone or "UTC",
            allow_active_plan_hold=active_hold_allowed,
            safe_current_a=safe_hold_current,
        )

        allocation_preview_control = {
            "source": trip.get("source"),
            "charge_energy_shortfall_wh": control_energy_wh,
            "optimizer_ev_charge_shortfall_wh": optimizer_ev_shortfall_wh,
            "priority_override": bool(schedule.get("priority_override")),
            "ev_pv_reserve_first": bool(
                self._last_ev_action.get("ev_pv_reserve_first")
            ),
        }
        allocation_preview = self._recommend_global_dispatch(
            data, now, ev_control=allocation_preview_control
        )
        reserve_first = bool(
            allocation_preview
            and allocation_preview.get("ev_pv_reserve_first")
            and schedule.get("mode") == "eco"
            and connected
        )
        ev_pv_allocation = await self._apply_goe_ev_pv_priority(
            reserve_first=reserve_first,
            schedule_mode=str(schedule.get("mode") or "unknown"),
        )
        if _goe_force_state_failure_requires_abort(ev_pv_allocation):
            return {
                "status": "force_state_restore_failed",
                "reason": (
                    "GO-E Force State could not be returned to its saved neutral "
                    "value; the requested GO-E schedule was not applied."
                ),
                "ev_pv_allocation": ev_pv_allocation,
                "source": trip.get("source"),
                "trip_key": trip.get("trip_key"),
            }

        lmo_id = self._option(CONF_GOE_LOGIC_MODE_ENTITY)
        fup_id = self._option(CONF_GOE_PV_SURPLUS_SWITCH_ENTITY)
        acp_id = self._option(CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY)
        writes = (
            ("goe_logic_mode", lmo_id, "select"),
            ("goe_pv_surplus", fup_id, "switch"),
            ("goe_allow_pause", acp_id, "switch"),
        )
        for role, entity_id, _ in writes:
            if not await self._capture_baseline(role, entity_id):
                return {
                    "status": "baseline_unavailable",
                    "reason": f"Could not capture the original value of {entity_id}.",
                }

        if phase_mode_id and not await self._capture_baseline(
            "goe_phase_mode", phase_mode_id
        ):
            return {
                "status": "baseline_unavailable",
                "reason": f"Could not capture the original phase mode of {phase_mode_id}.",
            }

        default_energy_control = None
        if schedule.get("mode") == "default_charge":
            current_entity = self._option(CONF_GOE_CURRENT_LIMIT_ENTITY)
            if not await self._capture_baseline("goe_current_limit", current_entity):
                return {
                    "status": "baseline_unavailable",
                    "reason": (
                        "Could not capture the original go-e current limit before "
                        "starting supervised Default/Basic charging."
                    ),
                }
            default_energy_control = await self._ensure_goe_default_energy_limit(
                schedule=schedule,
                now=now,
                trip_key=str(trip.get("trip_key") or ""),
            )
            if not default_energy_control["ok"]:
                schedule = {
                    **schedule,
                    "mode": "eco",
                    "planning_status": (
                        "baseline_recovery_blocked"
                        if trip.get("source") == "battery_baseline"
                        else schedule.get("planning_status")
                    ),
                    "default_fallback_blocked": True,
                    "reason": default_energy_control["reason"],
                }
            elif (
                trip.get("source") == "battery_baseline"
                and default_energy_control.get("status")
                == "default_charge_target_reached"
            ):
                schedule = {
                    **schedule,
                    "mode": "eco",
                    "planning_status": "baseline_recovery_dwo_ceiling_reached",
                    "reason": (
                        "The existing GO-E DWO/user energy ceiling was reached "
                        "before the ID.4 baseline target. HEMS will not raise or "
                        "override that user limit; wait for a new charging session."
                    ),
                }

        if schedule.get("mode") == "automatic_stop":
            target_entities = (
                ("goe_energy_target", self._option(CONF_GOE_ENERGY_TARGET_ENTITY)),
                ("goe_stop_time", self._option(CONF_GOE_STOP_TIME_ENTITY)),
                ("goe_current_limit", self._option(CONF_GOE_CURRENT_LIMIT_ENTITY)),
            )
            if not all(entity_id for _, entity_id in target_entities):
                schedule = {
                    **schedule,
                    "mode": "eco",
                    "reason": (
                        "Automatic Stop is not fully mapped; keep native PV-surplus charging."
                    ),
                }
            for role, entity_id in target_entities:
                if entity_id and not await self._capture_baseline(role, entity_id):
                    return {
                        "status": "baseline_unavailable",
                        "reason": f"Could not capture the original value of {entity_id}.",
                    }



        if schedule.get("mode") == "automatic_stop":
            # Keep a recovery intent while this multi-entity plan is applied.
            # A partial failure must not lose the fact that baselines may need
            # restoring on the next safe ECO transition.
            self._goe_baseline_restore_pending = True
            # Write the stop plan and current cap before switching the native
            # go-e controller into Automatic Stop mode.
            commands = (
                (
                    self._option(CONF_GOE_ENERGY_TARGET_ENTITY),
                    schedule["energy_wh"],
                ),
                (
                    self._option(CONF_GOE_STOP_TIME_ENTITY),
                    schedule["stop_time_seconds"] // 60,
                ),
                (
                    self._option(CONF_GOE_CURRENT_LIMIT_ENTITY),
                    schedule["current_a"],
                ),
                (fup_id, True),
                (acp_id, True),
                *(
                    ((phase_mode_id, schedule["phase_mode"]),)
                    if phase_mode_id and schedule.get("phase_mode") is not None
                    else ()
                ),
                (lmo_id, GOE_LMO_NEXT_TRIP),
            )
            for entity_id, value in commands:
                if not await self._write_entity(entity_id, value):
                    rollback = await self.async_restore_originals(
                        roles={
                            "goe_logic_mode",
                            "goe_pv_surplus",
                            "goe_allow_pause",
                            "goe_energy_target",
                            "goe_stop_time",
                            "goe_current_limit",
                            "goe_phase_mode",
                        }
                    )
                    self._goe_baseline_restore_pending = bool(rollback["failures"])
                    return {
                        "status": "write_failed",
                        "reason": "A go-e Automatic Stop setpoint could not be applied.",
                        "rollback": rollback,
                    }
            # Next Trip is now confirmed by the LMO setpoint. Only then release
            # the Default/Basic session energy ceiling so charging remains bounded
            # throughout the mode transition.
            if self._goe_applied_mode in {
                "default_charge",
                "default_charge_waiting_for_energy",
            } and GOE_CHARGE_ENERGY_LIMIT_ROLE in self.history.control_baselines:
                dwo_restore = await self.async_restore_originals(
                    roles={GOE_CHARGE_ENERGY_LIMIT_ROLE},
                    skip_default_mode_guard=True,
                )
                if dwo_restore["failures"]:
                    return {
                        "status": "baseline_restore_failed",
                        "reason": (
                            "Next Trip is active, but the prior Default/Basic DWO "
                            "energy ceiling could not be restored."
                        ),
                        "restore": dwo_restore,
                    }
            self._goe_baseline_restore_pending = False
        elif schedule.get("mode") == "default_charge":
            # DWO is a native charger-side Wh ceiling, based on the WH meter
            # since plug-in. It stays fixed until reached. Baseline progress is
            # accounted from its frozen snapshot plus fresh GO-E session energy;
            # a new trip target requires a separately accepted planning snapshot.
            if default_energy_control is None or not default_energy_control["ok"]:
                raise RuntimeError("The supervised GO-e DWO energy ceiling is not ready.")
            was_restore_pending = self._goe_baseline_restore_pending
            if self._should_restore_goe_schedule_baseline("default_charge"):
                self._goe_baseline_restore_pending = True
                restore_roles = {"goe_energy_target", "goe_stop_time"}
                if was_restore_pending:
                    restore_roles.add("goe_current_limit")
                restore = await self.async_restore_originals(roles=restore_roles)
                if restore.get("failures"):
                    return {
                        "status": "baseline_restore_failed",
                        "reason": (
                            "Could not safely leave Next Trip for immediate charging "
                            "because captured go-e setpoints could not be restored."
                        ),
                        "restore": restore,
                    }
                if was_restore_pending and "goe_current_limit" in restore["restored"]:
                    if not await self._capture_baseline(
                        "goe_current_limit",
                        self._option(CONF_GOE_CURRENT_LIMIT_ENTITY),
                    ):
                        return {
                            "status": "baseline_unavailable",
                            "reason": (
                                "Could not recapture the original go-e current limit "
                                "after recovery."
                            ),
                        }
                self._goe_baseline_restore_pending = False

            current_entity = self._option(CONF_GOE_CURRENT_LIMIT_ENTITY)
            if not await self._capture_baseline("goe_current_limit", current_entity):
                return {
                    "status": "baseline_unavailable",
                    "reason": "Could not capture the original go-e current limit.",
                }

            commands = self._default_charge_commands(
                current_entity=current_entity,
                current_a=int(schedule["current_a"]),
                pv_surplus_entity=fup_id,
                allow_pause_entity=acp_id,
                phase_mode_entity=phase_mode_id,
                phase_mode=schedule.get("phase_mode"),
                logic_mode_entity=lmo_id,
            )
            for entity_id, value in commands:
                if not await self._write_entity(entity_id, value):
                    rollback = await self.async_restore_originals(
                        roles={
                            "goe_logic_mode",
                            "goe_pv_surplus",
                            "goe_allow_pause",
                            "goe_phase_mode",
                            "goe_current_limit",
                            "goe_energy_target",
                            "goe_stop_time",
                            GOE_CHARGE_ENERGY_LIMIT_ROLE,
                        }
                    )
                    self._goe_baseline_restore_pending = bool(rollback["failures"])
                    return {
                        "status": "write_failed",
                        "reason": (
                            "A go-e Default/Basic immediate-charging setpoint could "
                            "not be confirmed."
                        ),
                        "rollback": rollback,
                    }
            self._goe_baseline_restore_pending = False
        else:
            # Restore captured schedule values only on a real transition back to
            # ECO. Steady ECO evaluations leave the user's manual values alone.
            if self._should_restore_goe_schedule_baseline(schedule.get("mode")):
                self._goe_baseline_restore_pending = True
                restore_roles = {
                    "goe_energy_target",
                    "goe_stop_time",
                    "goe_current_limit",
                }
                leaving_default = (
                    self._goe_applied_mode in {
                        "default_charge",
                        "default_charge_waiting_for_energy",
                    }
                    or GOE_CHARGE_ENERGY_LIMIT_ROLE in self.history.control_baselines
                )
                if leaving_default:
                    # First switch off Default/Basic while its DWO ceiling is
                    # still active. Only then may the original user DWO setting,
                    # which may be disabled, be restored.
                    if not await self._write_entity(lmo_id, GOE_LMO_ECO):
                        return {
                            "status": "baseline_restore_failed",
                            "reason": (
                                "Could not leave Default/Basic mode safely; its native "
                                "energy ceiling remains active."
                            ),
                        }
                    dwo_restore = await self.async_restore_originals(
                        roles={GOE_CHARGE_ENERGY_LIMIT_ROLE},
                        skip_default_mode_guard=True,
                    )
                    if dwo_restore["failures"]:
                        return {
                            "status": "baseline_restore_failed",
                            "reason": (
                                "ECO mode is selected but the original GO-e DWO "
                                "energy limit could not be restored."
                            ),
                            "restore": dwo_restore,
                        }
                restore = await self.async_restore_originals(roles=restore_roles)
                if restore.get("failures"):
                    return {
                        "status": "baseline_restore_failed",
                        "reason": (
                            "Could not safely leave scheduled/default charging "
                            "because one or more captured go-e setpoints could "
                            "not be restored."
                        ),
                        "restore": restore,
                    }
                self._goe_baseline_restore_pending = False
            commands = (
                *(((phase_mode_id, "0"),) if phase_mode_id else ()),
                (lmo_id, GOE_LMO_ECO),
                (fup_id, True),
                (acp_id, True),
            )
            for entity_id, value in commands:
                if not await self._write_entity(entity_id, value):
                    await self.async_restore_originals(
                        roles={
                            "goe_logic_mode",
                            "goe_pv_surplus",
                            "goe_allow_pause",
                            "goe_phase_mode",
                        }
                    )
                    return {
                        "status": "write_failed",
                        "reason": "A go-e ECO setpoint could not be applied.",
                    }

        # A requested allocation is not an effective allocation. Only a
        # freshly confirmed native Force State hold proves that the GO-E is
        # prevented from consuming PV while the Reserva has priority. Manual
        # overrides and unavailable/failed controls are respected, but must
        # never be reported to the optimizer as a successful reserve-first hold.
        reserve_first_confirmed = _goe_reserve_first_confirmed(
            reserve_first, ev_pv_allocation
        )
        if reserve_first and not reserve_first_confirmed:
            allocation_preview_control["ev_pv_reserve_first"] = False
            allocation_preview_control["ev_control_confirmed"] = False
            allocation_preview = self._recommend_global_dispatch(
                data, now, ev_control=allocation_preview_control
            )

        # The go-e needs the live PV/grid/battery feed in both ECO and Next Trip.
        if connected:
            self._schedule_pv_data(data, now)

        return {
            "status": (
                "automatic_stop"
                if schedule.get("mode") == "automatic_stop"
                else default_energy_control.get("status", "default_charge")
                if schedule.get("mode") == "default_charge" and default_energy_control
                else "eco"
            ),
            "source": trip.get("source", trip.get("status")),
            "departure_at": (
                departure.isoformat() if departure is not None else trip.get("departure_at")
            ),
            "target_energy_wh": target_energy_wh,
            "trip_key": trip.get("trip_key"),
            "reason": schedule.get("reason") or trip.get("reason"),
            "optimizer_ev_charge_shortfall_wh": optimizer_ev_shortfall_wh,
            "optimizer_ev_energy_basis": optimizer_ev_energy_basis,
            "ev_pv_reserve_first_requested": reserve_first,
            "ev_pv_reserve_first": reserve_first_confirmed,
            "ev_pv_allocation_action": (
                allocation_preview.get("ev_pv_allocation_action")
                if isinstance(allocation_preview, dict)
                else "optimizer_disabled_or_unavailable"
            ),
            "ev_pv_allocation_reason": (
                allocation_preview.get("reason")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "battery_target_soc_pct": (
                allocation_preview.get("battery_target_soc_pct")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "battery_target_source": (
                allocation_preview.get("battery_target_source")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "reserve_forecast_status": (
                allocation_preview.get("reserve_forecast_status")
                if isinstance(allocation_preview, dict)
                else "optimizer_disabled_or_unavailable"
            ),
            "reserve_forecast_horizon_hours": (
                allocation_preview.get("reserve_forecast_horizon_hours")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "reserve_forecast_deficit_kwh": (
                allocation_preview.get("reserve_forecast_deficit_kwh")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "reserve_forecast_valid_slots": (
                allocation_preview.get("reserve_forecast_valid_slots")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "reserve_forecast_min_load_confidence_pct": (
                allocation_preview.get("reserve_forecast_min_load_confidence_pct")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "reserve_forecast_reason": (
                allocation_preview.get("reserve_forecast_reason")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "reserve_forecast_truncated_reason": (
                allocation_preview.get("reserve_forecast_truncated_reason")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "reserve_forecast_target_was_capped": (
                allocation_preview.get("reserve_forecast_target_was_capped")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "battery_target_gap_kwh": (
                allocation_preview.get("battery_target_gap_kwh")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "solar_surplus_next_2h_kwh": (
                allocation_preview.get("solar_surplus_next_2h_kwh")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "solar_surplus_storable_next_2h_kwh": (
                allocation_preview.get("solar_surplus_storable_next_2h_kwh")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "ev_pv_surplus_margin_after_reserve_kwh": (
                allocation_preview.get("ev_pv_surplus_margin_after_reserve_kwh")
                if isinstance(allocation_preview, dict)
                else None
            ),
            "ev_pv_allocation": ev_pv_allocation,
            "planning_status": schedule.get(
                "planning_status", trip.get("status")
            ),
            "departure_support": trip.get("departure_support", 0),
            "completed_trip_support": trip.get("completed_trip_support", 0),
            "minimum_trip_support": trip.get("minimum_support", 3),
            "distance_km": trip.get("distance_km"),
            "required_energy_wh": target_energy_wh,
            "charge_energy_shortfall_wh": (
                control_energy_wh if energy_estimate_ready else None
            ),
            "goe_target_energy_wh": (
                control_energy_wh if energy_estimate_ready else None
            ),
            "available_vehicle_energy_wh": (
                available_energy_wh if energy_estimate_ready else None
            ),
            "journey_battery_energy_wh": energy_plan.get("journey_battery_energy_wh"),
            "baseline_target_soc_pct": energy_plan.get("minimum_target_soc_pct"),
            "baseline_target_energy_wh": energy_plan.get("minimum_battery_energy_wh"),
            "effective_baseline_target_soc_pct": energy_plan.get(
                "effective_minimum_target_soc_pct"
            ),
            "effective_baseline_target_energy_wh": energy_plan.get(
                "effective_minimum_battery_energy_wh"
            ),
            "combined_target_battery_energy_wh": energy_plan.get("target_battery_energy_wh"),
            "target_capacity_limited": bool(
                energy_plan.get("target_capacity_limited")
            ),
            "trip_energy_exceeds_capacity": bool(
                energy_plan.get("trip_energy_exceeds_capacity")
            ),
            "baseline_recovered": bool(energy_plan.get("baseline_recovered")),
            "baseline_session_progress_ac_wh": energy_plan.get("session_progress_ac_wh"),
            "baseline_remaining_charge_energy_wh": energy_plan.get("remaining_charge_energy_wh"),
            "planning_soc_pct": energy_plan.get("planning_soc_pct"),
            "planning_soc_updated_at": energy_plan.get("planning_soc_updated_at"),
            "planning_soc_age_seconds": energy_plan.get("planning_soc_age_seconds"),
            "planning_battery_capacity_kwh": energy_plan.get("battery_capacity_kwh"),
            "ev_energy_plan_created_at": energy_plan.get("created_at"),
            "ev_energy_plan_trip_key": energy_plan.get("trip_key"),
            "ev_energy_plan_source": energy_plan.get("source"),
            "scheduled_current_a": schedule.get("current_a"),
            "charging_phases": schedule.get("phases"),
            "phase_mode": schedule.get("phase_mode"),
            "deadline_feasible": schedule.get("deadline_feasible"),
            "deadline_at_risk": bool(schedule.get("deadline_at_risk")),
            "active_plan_held": bool(schedule.get("active_plan_held")),
            "active_plan_hold_reason": schedule.get("active_plan_hold_reason"),
            "estimated_charge_hours": schedule.get("estimated_charge_hours"),
            "grid_top_up_window_hours": schedule.get("grid_top_up_window_hours"),
            "available_headroom_w": schedule.get("headroom_w"),
            "available_current_a": schedule.get("available_current_a"),
            "priority_override": bool(schedule.get("priority_override")),
            "grid_limit_overridden": bool(schedule.get("grid_limit_overridden")),
            "goe_session_energy_wh": (
                default_energy_control.get("session_energy_wh")
                if default_energy_control
                else None
            ),
            "goe_energy_limit_wh": (
                default_energy_control.get("energy_limit_wh")
                if default_energy_control
                else None
            ),
            "goe_session_energy_age_seconds": (
                default_energy_control.get("session_energy_age_seconds")
                if default_energy_control
                else None
            ),
            "goe_energy_limit_waiting": (
                bool(default_energy_control.get("waiting"))
                if default_energy_control
                else False
            ),
            "goe_energy_limit_reason": (
                default_energy_control.get("reason")
                if default_energy_control
                else None
            ),
            "goe_energy_limit_user_restricted": (
                bool(default_energy_control.get("user_limit_restricts_target"))
                if default_energy_control
                else False
            ),
            "safe_current_limit_a": schedule.get("safe_current_limit_a"),
            "safe_grid_import_limit_w": schedule.get("safe_grid_import_limit_w"),
            "projected_non_ev_import_w": schedule.get("projected_non_ev_import_w"),
            "configured_grid_limit_kw": schedule.get("grid_limit_kw"),
            "safety_margin_pct": schedule.get("safety_margin_pct"),
            "default_fallback_blocked": schedule.get("default_fallback_blocked", False),
            "connection_age_seconds": connection_age,
            "pv_data_error": self._pv_last_error,
            "goe_pv_telemetry": dict(self._pv_data_diagnostics),
            "energy_target_source": trip.get("source", trip.get("status")),
        }


    async def async_start(self) -> None:
        """Start the 4-second go-e PV-data keepalive when active control is enabled."""
        if not self._control_active():
            await self.async_stop()
            return
        if self._pv_unsub is None:
            self._pv_unsub = async_track_time_interval(
                self.hass,
                self._handle_pv_tick,
                timedelta(seconds=GOE_PV_DATA_INTERVAL_SECONDS),
            )

    async def async_update_mode(self) -> None:
        """Serialize mode changes against the active control loop."""
        async with self._apply_lock:
            if self._control_active():
                if not self._baseline_recovery_blocked:
                    await self.async_start()
                else:
                    await self.async_stop()
                return
            await self.async_stop()
            if self.history.control_baselines:
                restore = await self.async_restore_originals()
                if not restore["failures"]:
                    self._goe_applied_mode = None
                    self._goe_baseline_restore_pending = False

    @callback
    def _handle_pv_tick(self, now: datetime) -> None:
        """Queue a non-blocking go-e update at the EVSE's required cadence."""
        self.hass.async_create_task(self._async_pv_tick(now))

    async def _async_pv_tick(self, now: datetime) -> None:
        """Feed fresh grid/PV/battery values while HEMS owns the go-e mode."""
        if not self._control_active():
            self._set_pv_data_status("disabled", "HEMS is not in Active mode.", now=now)
            return
        if self._last_ev_action.get("status") not in {
            "eco",
            "automatic_stop",
            "default_charge",
            "default_charge_target_reached",
            "default_charge_waiting_for_energy",
        }:
            self._set_pv_data_status(
                "waiting_for_control",
                "The go-e control loop has not confirmed ECO or Next Trip yet.",
                now=now,
            )
            return
        data = self.coordinator.data
        if not isinstance(data, dict) or data.get("grid_status") != "ok":
            self._set_pv_data_status(
                "waiting_for_grid", "Valid grid telemetry is not available.", now=now
            )
            return
        ages = data.get("sensor_age_seconds", {})
        source = data.get("grid_power_source")
        grid_roles = (
            ("grid_import_power", "grid_export_power")
            if source == "separate_import_export_sensors"
            else ("grid_power",)
        )
        if any(
            ages.get(role) is None
            or ages[role] > GOE_GRID_SAMPLE_MAX_AGE_SECONDS
            for role in grid_roles
        ):
            self._set_pv_data_status(
                "waiting_for_fresh_grid",
                "Grid power is stale or incomplete; no values are sent to the wallbox.",
                now=now,
            )
            return
        telemetry_issue = self._pv_telemetry_issue(data)
        if telemetry_issue:
            status = (
                "waiting_for_fresh_pv"
                if "PV generation" in telemetry_issue or "PV-generator" in telemetry_issue
                else "waiting_for_fresh_battery"
            )
            self._set_pv_data_status(status, telemetry_issue, now=now)
            return
        connected, _ = _boolean_state(
            self.hass, self._option(CONF_EV_CONNECTED_ENTITY), now
        )
        if connected is True:
            self._schedule_pv_data(data, now)
        elif connected is False:
            self._set_pv_data_status(
                "waiting_for_vehicle",
                "The vehicle is disconnected; the go-e service is not called.",
                now=now,
            )
        else:
            self._set_pv_data_status(
                "connection_unavailable",
                "The vehicle connection state is unavailable or stale.",
                now=now,
            )

    async def async_stop(self) -> None:
        """Stop the keepalive and cancel an in-flight PV-data update."""
        if self._pv_unsub is not None:
            self._pv_unsub()
            self._pv_unsub = None
        if self._pv_task is not None and not self._pv_task.done():
            self._pv_task.cancel()
            try:
                await self._pv_task
            except asyncio.CancelledError:
                pass

    def _schedule_pv_data(self, data: dict, now: datetime) -> None:
        """Keep the go-e PV-surplus data alive without blocking metering."""
        if self._pv_task is not None and not self._pv_task.done():
            return
        if now.timestamp() - self._pv_last_sent < GOE_PV_DATA_INTERVAL_SECONDS - 0.25:
            return
        grid_power = data.get("grid_power_w")
        ages = data.get("sensor_age_seconds", {})
        source = data.get("grid_power_source")
        grid_roles = (
            ("grid_import_power", "grid_export_power")
            if source == "separate_import_export_sensors"
            else ("grid_power",)
        )
        if (
            grid_power is None
            or any(
                ages.get(role) is None
                or ages[role] > GOE_GRID_SAMPLE_MAX_AGE_SECONDS
                for role in grid_roles
            )
        ):
            reason = "Grid telemetry is missing or stale; no PV data sent."
            self._pv_last_error = reason
            self._set_pv_data_status("waiting_for_fresh_grid", reason, now=now)
            return
        telemetry_issue = self._pv_telemetry_issue(data)
        if telemetry_issue:
            status = (
                "waiting_for_fresh_pv"
                if "PV generation" in telemetry_issue or "PV-generator" in telemetry_issue
                else "waiting_for_fresh_battery"
            )
            self._set_pv_data_status(status, telemetry_issue, now=now)
            return
        if not self._goe_config_entry_id:
            reason = "The target go-e config entry could not be resolved."
            self._set_pv_data_status("configuration_error", reason, now=now)
            return
        payload = {
            "configid": self._goe_config_entry_id,
            "pgrid": round(float(grid_power), 1),
            "ppv": round(float(data["pv_power_w"]), 1),
            "require_ack": True,
        }
        if (
            self._option("battery_soc_entity")
            or self._option("battery_power_entity")
            or self._option(CONF_BATTERY_STANDBY_ENTITY)
        ):
            # go-e uses positive battery discharge and negative battery charge;
            # HEMS normalizes the sign the other way around.
            payload["pakku"] = round(-float(data["battery_power_w"]), 1)
        self._pv_last_sent = now.timestamp()
        self._pv_data_diagnostics["last_attempt_at"] = now.isoformat()
        self._pv_data_diagnostics["last_payload"] = {
            key: value for key, value in payload.items() if key != "require_ack"
        }
        self._set_pv_data_status(
            "awaiting_acknowledgement",
            "PV/grid/battery values sent; waiting for the go-e API acknowledgement.",
            now=now,
        )
        self._pv_task = self.hass.async_create_task(
            self._async_send_pv_data(payload, now)
        )

    async def _async_send_pv_data(self, payload: dict, sent_at: datetime) -> None:
        """Send PV surplus data and retain the go-e API acknowledgement for diagnostics."""
        try:
            response = await self.hass.services.async_call(
                GOE_DOMAIN,
                GOE_PV_DATA_SERVICE,
                payload,
                blocking=True,
                return_response=True,
            )
            if isinstance(response, dict) and response.get("error"):
                error = str(response["error"])[:250]
                self._pv_last_error = error
                self._pv_data_diagnostics["last_error"] = error
                self._set_pv_data_status("rejected", error, now=sent_at)
            elif isinstance(response, dict) and str(response.get("success", "")).lower() in {
                "true",
                "1",
            }:
                self._pv_last_error = None
                self._pv_data_diagnostics["last_error"] = None
                self._pv_data_diagnostics["last_acknowledged_at"] = datetime.now(
                    UTC
                ).isoformat()
                self._pv_data_diagnostics["last_response"] = "success"
                self._set_pv_data_status(
                    "acknowledged",
                    "The go-e API acknowledged the PV/grid/battery update.",
                    now=sent_at,
                )
            else:
                error = "The go-e service returned no explicit success acknowledgement."
                self._pv_last_error = error
                self._pv_data_diagnostics["last_error"] = error
                self._pv_data_diagnostics["last_response"] = str(response)[:250]
                self._set_pv_data_status("unconfirmed", error, now=sent_at)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - device failures must not stop metering
            error = f"{type(err).__name__}: {err}"[:250]
            self._pv_last_error = error
            self._pv_data_diagnostics["last_error"] = error
            self._pv_data_diagnostics["last_response"] = None
            self._set_pv_data_status("error", error, now=sent_at)
            _LOGGER.warning("HEMS go-e PV data update failed: %s", err)

    async def async_apply(self, data: dict, now: datetime) -> dict:
        """Serialize device decisions so overlapping refreshes cannot race setpoints."""
        async with self._apply_lock:
            if getattr(self, "_shutdown_requested", False):
                await self.async_stop()
                restore = await self.async_restore_originals()
                return {
                    "status": (
                        "baseline_recovery_blocked"
                        if restore.get("failures")
                        else "shutdown_pending"
                    ),
                    "reason": (
                        "HEMS is retrying saved device baselines before unloading; "
                        "new device ownership is disabled."
                    ),
                    "baseline_restore": restore,
                }
            return await self._async_apply_locked(data, now)

    async def _async_apply_locked(self, data: dict, now: datetime) -> dict:
        """Apply the two coordinated control loops when explicitly enabled."""
        previous_ev_action = dict(self._last_ev_action)
        if not self._control_active():
            await self.async_stop()
            restore = {"restored": [], "failures": []}
            if self.history.control_baselines:
                restore = await self.async_restore_originals()
            if not restore["failures"]:
                self._goe_applied_mode = None
                self._goe_baseline_restore_pending = False
                self._baseline_recovery_blocked = False
                self._global_dispatch_action = None
            return {
                "status": "disabled",
                "reason": "Monitor and Shadow modes never write to devices.",
                "baseline_restore": restore,
                "goe_pv_telemetry": dict(self._pv_data_diagnostics),
            }

        # A previous session may have left an unrestored device baseline.
        # Never take control again until every outstanding baseline is recovered.
        if self._baseline_recovery_blocked:
            await self.async_stop()
            restore = await self.async_restore_originals()
            if restore["failures"]:
                reason = (
                    "Active control is blocked because one or more previous device "
                    "setpoints could not be restored. HEMS will retry when entities "
                    "become available."
                )
                blocked = {
                    "status": "baseline_recovery_blocked",
                    "reason": reason,
                    "baseline_restore": restore,
                }
                self._last_ev_action = blocked
                self._last_fronius_action = blocked
                return {
                    "status": "baseline_recovery_blocked",
                    "reason": reason,
                    "ev": blocked,
                    "fronius": blocked,
                    "baseline_restore": restore,
                    "goe_pv_telemetry": dict(self._pv_data_diagnostics),
                }
            self._goe_applied_mode = None
            self._goe_baseline_restore_pending = False

        # Also recover the keepalive if Active was selected without a full reload.
        await self.async_start()
        try:
            ev_result = await self._apply_goe(data, now)
        except Exception as err:
            _LOGGER.error(
                "HEMS go-e controller failed",
                exc_info=(type(err), err, err.__traceback__),
            )
            ev_result = {"status": "error", "reason": str(err)[:250]}
        ev_control_confirmed = _goe_control_result_is_confirmed(ev_result)
        ev_result = {
            **ev_result,
            "ev_control_confirmed": ev_control_confirmed,
        }
        if not ev_control_confirmed:
            if ev_result.get("status") in {
                "eco",
                "automatic_stop",
                "default_charge",
                "default_charge_target_reached",
                "default_charge_waiting_for_energy",
            }:
                # The schedule itself succeeded, but the requested EV/Reserva
                # hand-off did not. Release only a HEMS-owned Force State; manual
                # Force On/Off remains untouched.
                recovery = await self._release_goe_reserve_hold()
            else:
                # A partially-applied or failed GO-E transition is rolled back
                # as one unit, including mode, current, phase, timer and Force State.
                recovery = await self.async_restore_originals(
                    roles={
                        "goe_energy_target",
                        GOE_CHARGE_ENERGY_LIMIT_ROLE,
                        "goe_stop_time",
                        "goe_current_limit",
                        "goe_phase_mode",
                        "goe_pv_surplus",
                        "goe_allow_pause",
                        "goe_logic_mode",
                        GOE_EV_PV_FORCE_STATE_ROLE,
                    }
                )
            ev_result["control_recovery"] = recovery
        if ev_control_confirmed and ev_result.get("status") in {
            "eco",
            "automatic_stop",
            "default_charge",
            "default_charge_target_reached",
            "default_charge_waiting_for_energy",
        }:
            self._goe_applied_mode = ev_result["status"]
            self._goe_baseline_restore_pending = False
        if self._baseline_recovery_blocked:
            reason = (
                "A GO-E setpoint could not be safely restored after a partial "
                "control transition. New device writes are blocked until all "
                "saved baselines have been recovered."
            )
            fronius_restore = await self._release_fronius_control()
            fronius_result = {
                "status": "baseline_recovery_blocked",
                "reason": reason,
                "baseline_restore": fronius_restore,
            }
            self._last_ev_action = ev_result
            self._last_fronius_action = fronius_result
            return {
                "status": "baseline_recovery_blocked",
                "reason": reason,
                "ev": ev_result,
                "fronius": fronius_result,
                "goe_pv_telemetry": dict(self._pv_data_diagnostics),
            }

        try:
            # Fronius receives the confirmed or explicitly unconfirmed EV state
            # from this same control cycle; it never infers EV success itself.
            fronius_result = await self._apply_fronius(
                data, now, ev_control=ev_result
            )
        except Exception as err:
            _LOGGER.error(
                "HEMS Fronius controller failed",
                exc_info=(type(err), err, err.__traceback__),
            )
            try:
                fronius_restore = await self._release_fronius_control()
            except Exception as restore_err:  # noqa: BLE001 - report the failed safety rollback
                self._baseline_recovery_blocked = True
                _LOGGER.error(
                    "HEMS Fronius rollback raised an exception",
                    exc_info=(
                        type(restore_err),
                        restore_err,
                        restore_err.__traceback__,
                    ),
                )
                fronius_result = {
                    "status": "baseline_restore_failed",
                    "reason": (
                        "The Fronius controller raised an error and its native "
                        "baseline restoration also raised an error."
                    ),
                    "error": str(err)[:250],
                    "restore_error": str(restore_err)[:250],
                }
            else:
                fronius_result = {
                    "status": (
                        "baseline_restore_failed"
                        if fronius_restore.get("failures")
                        else "error"
                    ),
                    "reason": (
                        "The Fronius controller raised an error; its previous "
                        "native setpoints could not be fully restored."
                        if fronius_restore.get("failures")
                        else str(err)[:250]
                    ),
                    "restore": fronius_restore,
                }
        if self._baseline_recovery_blocked:
            fronius_result = {
                "status": "baseline_recovery_blocked",
                "reason": (
                    "Fronius setpoints could not be fully restored. Device writes "
                    "remain blocked while the persisted baselines are retried."
                ),
                "detail": fronius_result,
            }
        previous_mode = previous_ev_action.get("status") or "unconfirmed"
        next_mode = ev_result.get("status") or "unknown"
        if next_mode != previous_mode:
            _LOGGER.info(
                "HEMS GO-E control transition %s -> %s (source=%s, trip=%s, "
                "current=%s A, phases=%s, held=%s): %s",
                previous_mode,
                next_mode,
                ev_result.get("source"),
                ev_result.get("trip_key"),
                ev_result.get("scheduled_current_a"),
                ev_result.get("charging_phases"),
                ev_result.get("active_plan_held", False),
                ev_result.get("reason"),
            )
        self._last_ev_action = ev_result
        self._last_fronius_action = fronius_result
        return {
            "status": (
                "baseline_recovery_blocked"
                if self._baseline_recovery_blocked
                else "active"
            ),
            "ev": ev_result,
            "fronius": fronius_result,
            "goe_pv_telemetry": dict(self._pv_data_diagnostics),
        }

    async def async_plan_trip(
        self,
        *,
        departure: datetime,
        distance_km: float,
    ) -> dict:
        """Persist a one-off trip and freeze its planning-only ID.4 SoC snapshot."""
        if departure.tzinfo is None:
            raise ValueError("Departure must include a timezone.")
        if departure <= datetime.now(departure.tzinfo):
            raise ValueError("Departure must be in the future.")
        energy_wh = required_trip_charge_energy_wh(
            distance_km=float(distance_km),
            consumption_kwh_per_100km=float(self._option(
                CONF_EV_CONSUMPTION_KWH_PER_100KM,
                DEFAULTS[CONF_EV_CONSUMPTION_KWH_PER_100KM],
            )),
            charging_efficiency_pct=float(self._option(
                CONF_EV_CHARGING_EFFICIENCY_PCT,
                DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
            )),
            buffer_pct=float(self._option(
                CONF_EV_TARGET_SOC_BUFFER_PCT,
                DEFAULTS[CONF_EV_TARGET_SOC_BUFFER_PCT],
            )),
        )
        if energy_wh is None:
            raise ValueError("Trip distance or energy settings are outside safe limits.")
        plan = {
            "source": "manual_trip",
            "departure_at": departure.isoformat(),
            "distance_km": round(float(distance_km), 1),
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.history.set_trip_plan(plan)
        self.history.clear_ev_energy_plan()
        trip = {
            "trip_key": f"manual_trip|{departure.isoformat()}|{float(distance_km):.1f}",
            "source": "manual_trip",
            "distance_km": round(float(distance_km), 1),
        }
        planning_data = (
            self.coordinator.data
            if isinstance(self.coordinator.data, dict)
            else {}
        )
        planning_now = datetime.now(UTC)
        connected_state, _ = _boolean_state(
            self.hass,
            self._option(CONF_EV_CONNECTED_ENTITY),
            planning_now,
        )
        energy_plan = await self._get_or_create_ev_energy_plan(
            trip,
            planning_data,
            planning_now,
            float(energy_wh),
            connected=connected_state,
            charging_power_w=planning_data.get("ev_charging_power_w"),
        )
        await self.history.async_save(force=True)
        await self.coordinator.async_request_refresh()
        return {**plan, "energy_plan_status": energy_plan.get("status")}

    async def async_clear_trip(self) -> None:
        """Remove a pending manual trip plan."""
        self.history.clear_trip_plan()
        self.history.clear_ev_energy_plan()
        await self.history.async_save(force=True)
        await self.coordinator.async_request_refresh()

    async def async_restore_originals(
        self,
        *,
        roles: set[str] | None = None,
        skip_default_mode_guard: bool = False,
    ) -> dict[str, Any]:
        """Restore device baselines in dependency order through capability checks.

        GO-e numerical targets and phase selection are restored before the
        operating mode is switched back to ECO. Fronius limits are restored
        before the switch that enables their enforcement.
        """
        restored = []
        failures = []
        restore_roles = set(roles) if roles is not None else set(
            self.history.control_baselines
        )
        default_modes = {
            "default_charge",
            "default_charge_target_reached",
            "default_charge_waiting_for_energy",
        }
        dwo_baseline = self.history.control_baselines.get(
            GOE_CHARGE_ENERGY_LIMIT_ROLE
        )
        if isinstance(dwo_baseline, dict) and dwo_baseline.get("entity_id"):
            self._goe_energy_limit_entity_id = dwo_baseline["entity_id"]
        default_may_be_active = (
            self._goe_applied_mode in default_modes
            or (
                isinstance(dwo_baseline, dict)
                and dwo_baseline.get("session_target_wh") is not None
            )
        )
        if (
            GOE_CHARGE_ENERGY_LIMIT_ROLE in restore_roles
            and default_may_be_active
            and not skip_default_mode_guard
        ):
            lmo_id = self._option(CONF_GOE_LOGIC_MODE_ENTITY)
            if not await self._write_entity(lmo_id, GOE_LMO_ECO):
                failures.append(
                    {
                        "role": GOE_CHARGE_ENERGY_LIMIT_ROLE,
                        "entity_id": dwo_baseline.get("entity_id")
                        if isinstance(dwo_baseline, dict)
                        else None,
                        "error": (
                            "Could not switch the charger to ECO before releasing "
                            "its active Default/Basic energy ceiling."
                        ),
                    }
                )
                restore_roles.discard(GOE_CHARGE_ENERGY_LIMIT_ROLE)
        fronius_global_roles = {
            "fronius_charge_limit",
            "fronius_charge_limit_switch",
            "fronius_discharge_limit",
            "fronius_discharge_limit_switch",
        }
        if (
            fronius_global_roles.issubset(restore_roles)
            and fronius_global_roles.issubset(self.history.control_baselines)
        ):
            # A forced charge/discharge pair can contain a negative setpoint.
            # Disable BOTH limits before restoring either saved number so that
            # the Fronius combined-limit validator never sees an invalid
            # intermediate pair. async_restore_originals then writes both
            # numbers first and restores the original switch states last.
            disable_failures = []
            for role in (
                "fronius_charge_limit_switch",
                "fronius_discharge_limit_switch",
            ):
                baseline = self.history.control_baselines[role]
                entity_id = (
                    baseline.get("entity_id") if isinstance(baseline, dict) else None
                )
                if not entity_id or not await self._write_entity(entity_id, False):
                    disable_failures.append(
                        {
                            "role": role,
                            "entity_id": entity_id,
                            "error": (
                                "Could not disable the Fronius limit before restoring "
                                "the paired battery setpoints."
                            ),
                        }
                    )
            if disable_failures:
                failures.extend(disable_failures)
                restore_roles.difference_update(fronius_global_roles)

        baselines = sorted(
            self.history.control_baselines.items(),
            key=lambda item: BASELINE_RESTORE_PRIORITY.get(item[0], 100),
        )
        for role, baseline in baselines:
            if role not in restore_roles:
                continue
            if not isinstance(baseline, dict):
                failures.append(
                    {
                        "role": role,
                        "entity_id": None,
                        "error": "The stored baseline is malformed.",
                    }
                )
                _LOGGER.warning("Unable to restore malformed HEMS baseline for %s.", role)
                continue
            entity_id = baseline.get("entity_id")
            domain = baseline.get("domain")
            value = baseline.get("value")
            try:
                if not entity_id or not domain or value is None:
                    raise ValueError("The stored baseline is incomplete.")
                if domain not in {"switch", "number", "select"}:
                    raise ValueError(f"Unsupported baseline domain: {domain}.")
                if role == GOE_CHARGE_ENERGY_LIMIT_ROLE:
                    stored_unit = baseline.get("unit", "Wh")
                    current_state = self.hass.states.get(entity_id)
                    current_unit = (
                        current_state.attributes.get("unit_of_measurement")
                        if current_state is not None
                        else None
                    ) or stored_unit
                    if stored_unit not in {"Wh", "kWh"} or current_unit not in {"Wh", "kWh"}:
                        raise ValueError("The stored DWO baseline uses an unsupported energy unit.")
                    if stored_unit != current_unit:
                        value_wh = float(value) * (1000 if stored_unit == "kWh" else 1)
                        value = value_wh / 1000 if current_unit == "kWh" else value_wh
                if not await self._write_entity(entity_id, value):
                    raise ValueError("The original value is not currently supported by the entity.")
                restored.append(role)
            except Exception as err:  # noqa: BLE001 - keep other controls restorable
                failures.append({"role": role, "entity_id": entity_id, "error": str(err)[:200]})
                _LOGGER.warning(
                    "Unable to restore HEMS control baseline for %s: %s", entity_id, err
                )

        # Remove every successfully restored role immediately. Failed values
        # stay durable for retry, without repeatedly writing successful roles.
        if restored:
            self.history.remove_control_baselines(set(restored))
        if failures:
            self._baseline_recovery_blocked = True
        elif roles is None:
            self._baseline_recovery_blocked = False
        await self.history.async_save(force=True)
        return {"restored": restored, "failures": failures}

    async def async_shutdown(self) -> dict[str, Any]:
        """Drain in-flight control before restoring device setpoints for unload."""
        # Set the gate before waiting for the lock so no subsequent coordinator
        # refresh can enter a new actuation cycle. A cycle already holding the
        # lock is allowed to finish; restoration then runs strictly afterwards.
        self._shutdown_requested = True
        async with self._apply_lock:
            await self.async_stop()
            if self._pv_task is not None and not self._pv_task.done():
                self._pv_task.cancel()
                try:
                    await self._pv_task
                except asyncio.CancelledError:
                    pass
            restore = await self.async_restore_originals()
            if not restore["failures"]:
                self._goe_applied_mode = None
                self._goe_baseline_restore_pending = False
                self._global_dispatch_action = None
            return restore
