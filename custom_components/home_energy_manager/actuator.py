"""Guarded Home Assistant adapters for native go-e and Fronius controls."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from math import isfinite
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
    CONF_BATTERY_MAX_DISCHARGE,
    CONF_BATTERY_PROTECT_SOC_PCT,
    CONF_BATTERY_RESERVE_SOC,
    CONF_BATTERY_SAVER_DISCHARGE_PCT,
    CONF_BATTERY_STANDBY_ENTITY,
    CONF_EV_BATTERY_CAPACITY_KWH,
    CONF_EV_CHARGING_EFFICIENCY_PCT,
    CONF_EV_CHARGING_PHASES,
    CONF_EV_CONNECTED_ENTITY,
    CONF_EV_CONSUMPTION_KWH_PER_100KM,
    CONF_EV_MAX_CHARGING_CURRENT_A,
    CONF_EV_SCHEDULE_LEAD_HOURS,
    CONF_EV_SOLAR_OVERFLOW_ENABLED,
    CONF_EV_SOLAR_OVERFLOW_MAX_SOC_PCT,
    CONF_EV_TARGET_SOC_BUFFER_PCT,
    CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY,
    CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY,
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
    plan_ev_charge_with_phase_control,
    plan_solar_overflow_absorption,
    recommend_battery_discharge_limit,
)
from .hem_core.mobility import (
    infer_next_trip_plan,
    manual_trip_target_soc,
    required_charge_energy_wh,
    stop_time_seconds,
)

_LOGGER = logging.getLogger(__name__)
GOE_DOMAIN = "goecharger_api2"
GOE_PV_DATA_SERVICE = "set_pv_data"
GOE_PV_DATA_INTERVAL_SECONDS = 4.0
EV_CONNECTION_MAX_AGE_SECONDS = 120
GOE_FRESH_SOC_THRESHOLD_SECONDS = 900
GOE_GRID_SAMPLE_MAX_AGE_SECONDS = 30
GOE_WRITE_VERIFY_TIMEOUT_SECONDS = 3.0
GOE_DEFAULT_FALLBACK_MAX_SOC_AGE_SECONDS = EV_SOC_PLANNING_MAX_AGE_SECONDS
GOE_INITIAL_STALE_SOC_TRANCHE_WH = 5_000.0
GOE_SESSION_ENERGY_MAX_AGE_SECONDS = 120
GOE_CHARGE_ENERGY_LIMIT_ROLE = "goe_charge_energy_limit"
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
    "fronius_discharge_limit": 80,
    "fronius_discharge_limit_switch": 90,
}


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
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    age = max(0.0, (now - stamp).total_seconds())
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
        mapped_options = (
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
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=now.tzinfo or UTC)
        age = max(0.0, (now - stamp).total_seconds())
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
        ev_soc: float | None,
        ev_soc_age: float | None,
    ) -> dict:
        """Apply and supervise a charger-side DWO cap for Default/Basic charging.

        DWO is an absolute Wh ceiling against go-e's session counter (WH). It is
        persisted as a control baseline, then kept fixed through normal 15-second
        HEMS cycles. It is only extended after the VW SoC source reports a newer
        snapshot and the previous DWO target has already been reached.
        """
        dwo_id, wh_id = self._goe_energy_limit_entities()
        if not dwo_id or not wh_id:
            return {
                "ok": False,
                "reason": (
                    "GO-e Default/Basic fallback is blocked: the same charger must "
                    "expose its native DWO energy-limit number and WH session-energy sensor."
                ),
            }
        if (
            ev_soc is None
            or ev_soc_age is None
            or not 0 <= ev_soc_age <= GOE_DEFAULT_FALLBACK_MAX_SOC_AGE_SECONDS
        ):
            return {
                "ok": False,
                "reason": (
                    "GO-e Default/Basic fallback is blocked because no valid ID.4 "
                    "SoC snapshot from the last 24 hours is available."
                ),
            }

        session_wh, session_age, session_error = self._goe_session_energy_wh(
            wh_id, now
        )
        role = GOE_CHARGE_ENERGY_LIMIT_ROLE
        if not await self._capture_baseline(role, dwo_id):
            return {
                "ok": False,
                "reason": (
                    "GO-e Default/Basic fallback is blocked because the original "
                    "DWO energy-limit setting could not be captured."
                ),
            }
        baseline = self.history.control_baseline(role, dwo_id)
        if baseline is None:
            return {"ok": False, "reason": "The stored go-e DWO baseline is unavailable."}
        if baseline.get("unit", "Wh") not in {"Wh", "kWh"}:
            return {
                "ok": False,
                "reason": "The stored go-e DWO baseline uses an unsupported unit.",
            }

        # If an earlier DWO target is already active, retain it unless the WH
        # counter proves that it was reached and the VW SoC timestamp advances.
        active_target = baseline.get("session_target_wh")
        session_start = baseline.get("session_start_wh")
        soc_age_at_set = baseline.get("soc_age_at_set")
        new_session = (
            isinstance(session_start, (int, float))
            and session_wh is not None
            and session_wh < float(session_start) - 25.0
        )
        if session_error and active_target is not None and not new_session:
            return {
                "ok": True,
                "waiting": True,
                "status": "default_charge_waiting_for_energy",
                "reason": (
                    "The existing GO-e energy ceiling remains active, but the live "
                    f"session-energy readback is not current: {session_error}"
                ),
                "session_energy_wh": None,
                "energy_limit_wh": float(active_target),
                "session_energy_age_seconds": session_age,
            }
        if session_error or session_wh is None:
            return {
                "ok": False,
                "reason": (
                    "GO-e Default/Basic fallback is blocked because HEMS cannot "
                    f"read a fresh WH session-energy counter: {session_error}"
                ),
            }

        fresh_soc_snapshot = (
            isinstance(soc_age_at_set, (int, float))
            and ev_soc_age < float(soc_age_at_set)
        )
        if active_target is not None and not new_session:
            try:
                active_target_wh = float(active_target)
            except (TypeError, ValueError, OverflowError):
                return {
                    "ok": False,
                    "reason": "The stored GO-e DWO session target is invalid.",
                }
            if session_wh < active_target_wh - 25.0:
                # A newer SoC snapshot may justify an earlier stop. It may never
                # extend the original energy ceiling before the previous target.
                if fresh_soc_snapshot and schedule.get("energy_wh") is not None:
                    proposed = session_wh + float(schedule["energy_wh"])
                    if proposed < active_target_wh - 10.0:
                        active_target_wh = proposed
                        should_write = True
                    else:
                        should_write = False
                    # Remember this snapshot even when it does not justify
                    # increasing the existing energy ceiling. A later extension
                    # requires a still newer VW reading after DWO is reached.
                    baseline["soc_age_at_set"] = float(ev_soc_age)
                    baseline["soc_pct_at_set"] = float(ev_soc)
                    await self.history.async_save(force=True)
                else:
                    should_write = False
            elif fresh_soc_snapshot and schedule.get("energy_wh") is not None:
                # The charger has reached the prior native energy ceiling. Only a
                # newer vehicle snapshot can authorise another bounded tranche.
                active_target_wh = session_wh + float(schedule["energy_wh"])
                should_write = True
            else:
                return {
                    "ok": True,
                    "waiting": True,
                    "status": "default_charge_waiting_for_soc",
                    "reason": (
                        "The GO-e energy ceiling has been reached. HEMS is waiting "
                        "for a newer ID.4 SoC snapshot before authorising more energy."
                    ),
                    "session_energy_wh": session_wh,
                    "energy_limit_wh": active_target_wh,
                    "session_energy_age_seconds": session_age,
                }
        else:
            # When the cloud SoC is delayed, never turn an old estimate into an
            # unrestricted charge tranche. The live go-e WH session meter bounds
            # the first tranche; the next genuinely newer VW snapshot can extend it.
            requested_energy_wh = float(schedule.get("energy_wh") or 0)
            if ev_soc_age > GOE_FRESH_SOC_THRESHOLD_SECONDS:
                requested_energy_wh = min(
                    requested_energy_wh, GOE_INITIAL_STALE_SOC_TRANCHE_WH
                )
            active_target_wh = session_wh + requested_energy_wh
            should_write = True

        # Re-check an already active ceiling when the VW snapshot ages beyond
        # the 15-minute confidence window. This also safely tightens a DWO target
        # created by an earlier HEMS version before the new tranche guard existed.
        if ev_soc_age > GOE_FRESH_SOC_THRESHOLD_SECONDS:
            session_origin_wh = (
                float(session_start)
                if isinstance(session_start, (int, float))
                else session_wh
            )
            stale_snapshot_ceiling_wh = max(
                session_origin_wh + GOE_INITIAL_STALE_SOC_TRANCHE_WH,
                session_wh + 10.0,
            )
            if active_target_wh > stale_snapshot_ceiling_wh:
                active_target_wh = stale_snapshot_ceiling_wh
                should_write = True

        # Respect an already configured user DWO ceiling. HEMS may lower it for
        # this trip but never silently raise or disable the user's manual limit.
        try:
            original_limit = float(baseline.get("value", 0) or 0)
            if baseline.get("unit", "Wh") == "kWh":
                original_limit *= 1000
        except (TypeError, ValueError, OverflowError):
            return {
                "ok": False,
                "reason": "The original user DWO limit is not a valid number.",
            }
        user_limit_restricts_target = original_limit > 0 and original_limit < active_target_wh
        if original_limit > 0:
            if original_limit <= session_wh + 10.0:
                return {
                    "ok": False,
                    "reason": (
                        "The pre-existing user GO-E energy limit has already been "
                        "reached or is too close to the current session energy."
                    ),
                }
            active_target_wh = min(active_target_wh, original_limit)

        if active_target_wh <= session_wh + 10.0:
            return {
                "ok": False,
                "reason": "The remaining trip energy is too small for a safe DWO tranche.",
            }

        dwo_state_value = self._goe_energy_limit_state_value(
            dwo_id, active_target_wh
        )
        if dwo_state_value is None:
            return {
                "ok": False,
                "reason": "The GO-E DWO number unit is not supported or available.",
            }
        if should_write:
            self._goe_baseline_restore_pending = True
            if not await self._write_entity(dwo_id, dwo_state_value):
                rollback = await self.async_restore_originals(
                    roles={GOE_CHARGE_ENERGY_LIMIT_ROLE}
                )
                self._goe_baseline_restore_pending = bool(rollback["failures"])
                return {
                    "ok": False,
                    "reason": (
                        "The GO-e native DWO energy ceiling could not be confirmed; "
                        "the original DWO setting was restored where possible."
                    ),
                    "restore": rollback,
                }
            baseline["session_target_wh"] = round(active_target_wh, 1)
            baseline["session_start_wh"] = round(
                session_wh if new_session or session_start is None else float(session_start),
                1,
            )
            baseline["soc_age_at_set"] = float(ev_soc_age)
            baseline["soc_pct_at_set"] = float(ev_soc)
            await self.history.async_save(force=True)

        return {
            "ok": True,
            "waiting": False,
            "status": "default_charge",
            "reason": (
                "GO-e Default/Basic is supervised by a native wallbox energy ceiling."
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
        }

    def _number_limits(self, entity_id: str | None) -> tuple[float, float, float] | None:
        """Read a number entity's current native min/max/step from HA state."""
        if not entity_id or entity_id.split(".", 1)[0] != "number":
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in {"unavailable", "none", ""}:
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
        if adapter_state is None or adapter_state.state not in {"on", "off"}:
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

    def _entity_state_matches(
        self,
        state,
        domain: str,
        value: object,
        entity_id: str | None = None,
    ) -> bool:
        """Compare a reported HA state with a normalized actuator setpoint."""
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
        """Call an entity service and verify go-e's reported state transition.

        go-e APIv2 returns key-write results for these entities, but its ATT/ATE
        number tags do not expose the integration's explicit output validator.
        Waiting for the HA entity to report the requested value provides a
        consistent post-write guard without coupling HEMS to go-e internals.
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
            await self.hass.services.async_call(
                service_domain,
                service,
                service_data,
                blocking=True,
            )
            if not verify_goe:
                return True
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
        if state is None or state.state in {"unavailable", "none", ""}:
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
            is_current = entity_id == self._option(CONF_GOE_CURRENT_LIMIT_ENTITY)
            round_down = (
                is_current
                or entity_id == self._option(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY)
                or entity_id == self._option(CONF_GOE_STOP_TIME_ENTITY)
            )
            round_up = (
                entity_id == self._option(CONF_GOE_ENERGY_TARGET_ENTITY)
                or is_energy_limit
            )
            normalized = normalize_number_setpoint(
                requested, minimum, maximum, step,
                round_down=round_down, round_up=round_up,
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

    async def _release_fronius_control(self) -> None:
        """Return Fronius setpoints to their captured native baseline."""
        await self.async_restore_originals(
            roles={"fronius_discharge_limit", "fronius_discharge_limit_switch"}
        )

    async def _apply_fronius(
        self,
        data: dict,
        now: datetime,
        *,
        ev_control: dict | None = None,
    ) -> dict:
        """Apply battery policy, releasing the cap for a priority manual departure."""
        if not self._fronius_watchdog_ready():
            await self._release_fronius_control()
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
            await self._release_fronius_control()
            return {
                "status": "stale_battery_soc",
                "reason": "Battery SoC must be fresh within 15 minutes.",
            }

        manual_trip_priority = bool(
            ev_control
            and ev_control.get("source") == "manual_trip"
            and ev_control.get("priority_override")
            and ev_control.get("grid_limit_overridden")
            and ev_control.get("status") == "default_charge"
        )
        battery_soc = data.get("battery_soc_pct")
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
                await self._release_fronius_control()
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

        if data.get("quarter_import_status") != "ready":
            await self._release_fronius_control()
            return {
                "status": "grid_data_unavailable",
                "reason": "A complete, fresh quarter-hour net-grid projection is required.",
            }
        if data.get("pv_forecast_age_seconds") is None or data["pv_forecast_age_seconds"] > 21_600:
            await self._release_fronius_control()
            return {
                "status": "stale_pv_forecast",
                "reason": "The PV forecast must be no older than six hours.",
            }
        load_age = data.get("load_forecast_sample_age_seconds")
        if load_age is None or load_age > 3600:
            await self._release_fronius_control()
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
        )
        if plan.get("limit_pct") is None:
            await self._release_fronius_control()
            return plan
        if float(plan["limit_pct"]) >= 100.0:
            # Normal operation needs no active Fronius cap. Do not enable a
            # redundant 100% limiter or claim ownership without a real adjustment.
            await self._release_fronius_control()
            return plan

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
            await self.async_restore_originals(
                roles={"fronius_discharge_limit", "fronius_discharge_limit_switch"}
            )
            return {
                "status": "write_failed",
                "reason": "The Fronius control entities did not accept the requested value.",
            }
        return plan

    async def _departure_target(
        self,
        now: datetime,
        ev_soc: float | None,
        *,
        learned_plan: dict | None = None,
    ) -> dict:
        """Prefer a one-off user trip; otherwise use the learned mobility pattern."""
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
                    stored_target = manual.get("target_soc_pct")
                    if ev_soc is None:
                        return {
                            "status": "waiting_for_vehicle_soc",
                            "departure_at": departure,
                            "distance_km": distance_km,
                            "target_soc_pct": stored_target,
                            "source": "manual_trip",
                            "reason": (
                                "The planned trip is saved, but the ID.4 SoC "
                                "measurement is missing or older than 30 minutes."
                            ),
                        }
                    try:
                        stored_target_value = float(stored_target)
                    except (TypeError, ValueError, OverflowError):
                        stored_target_value = None
                    if (
                        stored_target_value is not None
                        and isfinite(stored_target_value)
                        and 0 <= stored_target_value <= 100
                    ):
                        return {
                            "status": "manual",
                            "departure_at": departure,
                            "distance_km": distance_km,
                            "target_soc_pct": round(stored_target_value, 1),
                            "source": "manual_trip",
                        }
                    try:
                        target = manual_trip_target_soc(
                            current_soc_pct=float(ev_soc),
                            distance_km=distance_km,
                            battery_capacity_kwh=float(
                                self._option(
                                    CONF_EV_BATTERY_CAPACITY_KWH,
                                    DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
                                )
                            ),
                            consumption_kwh_per_100km=float(
                                self._option(
                                    CONF_EV_CONSUMPTION_KWH_PER_100KM,
                                    DEFAULTS[CONF_EV_CONSUMPTION_KWH_PER_100KM],
                                )
                            ),
                            buffer_pct=float(
                                self._option(
                                    CONF_EV_TARGET_SOC_BUFFER_PCT,
                                    DEFAULTS[CONF_EV_TARGET_SOC_BUFFER_PCT],
                                )
                            ),
                        )
                    except (ValueError, TypeError, OverflowError) as err:
                        reason = str(err)
                        status = (
                            "configuration_error"
                            if "capacity" in reason.lower()
                            or "consumption" in reason.lower()
                            else "range_insufficient"
                        )
                        return {
                            "status": status,
                            "departure_at": departure,
                            "distance_km": distance_km,
                            # A journey beyond estimated full-charge range must
                            # not be treated as ready. Still prepare 100% where
                            # the configuration is valid, while surfacing the
                            # explicit range warning to the user.
                            "target_soc_pct": (
                                100.0 if status == "range_insufficient" else None
                            ),
                            "source": "manual_trip",
                            "reason": reason,
                        }
                    # Older persisted plans may predate the absolute target.
                    # Calculate it once and store it; never move the goal as SoC rises.
                    manual["target_soc_pct"] = round(float(target), 1)
                    self.history.set_trip_plan(manual)
                    await self.history.async_save(force=True)
                    return {
                        "status": "manual",
                        "departure_at": departure,
                        "distance_km": distance_km,
                        "target_soc_pct": round(float(target), 1),
                        "source": "manual_trip",
                    }
                if departure.tzinfo is not None and departure <= now:
                    self.history.clear_trip_plan()

        learned = learned_plan if isinstance(learned_plan, dict) else infer_next_trip_plan(
            self.history.samples,
            now=now,
            timezone_name=self.hass.config.time_zone or "UTC",
            buffer_pct=float(
                self._option(
                    CONF_EV_TARGET_SOC_BUFFER_PCT,
                    DEFAULTS[CONF_EV_TARGET_SOC_BUFFER_PCT],
                )
            ),
        )
        if learned.get("status") != "learned" or ev_soc is None:
            return learned
        try:
            departure = datetime.fromisoformat(
                str(learned["departure_at"]).replace("Z", "+00:00")
            )
            delta = float(learned["target_soc_delta_pct"])
            buffer = float(learned["target_soc_buffer_pct"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"status": "warming_up"}
        if departure.tzinfo is None:
            return {"status": "warming_up"}
        required_target = ev_soc + delta + buffer
        if required_target > 100:
            return {
                **learned,
                "status": "range_insufficient",
                "departure_at": departure,
                "target_soc_pct": 100.0,
                "source": "mobility_history",
                "reason": (
                    "The learned trip plus its safety buffer exceeds the "
                    "available battery even at 100 percent SoC. HEMS will "
                    "prepare the maximum charge but cannot mark the vehicle ready."
                ),
            }
        return {
            **learned,
            "departure_at": departure,
            "target_soc_pct": round(max(ev_soc, required_target), 1),
            "source": "mobility_history",
        }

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

    def _same_manual_trip(
        self,
        trip: dict,
        departure: datetime | None,
        target_soc: float | None,
    ) -> bool:
        """Return true only while the previously controlled one-off trip is unchanged."""
        previous = self._last_ev_action
        if (
            trip.get("source") != "manual_trip"
            or departure is None
            or target_soc is None
            or previous.get("source") != "manual_trip"
        ):
            return False
        try:
            previous_departure = datetime.fromisoformat(
                str(previous["departure_at"]).replace("Z", "+00:00")
            )
            previous_target = float(previous["target_soc_pct"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return False
        return (
            previous_departure == departure
            and abs(previous_target - float(target_soc)) < 0.1
        )

    def _stabilize_manual_trip_schedule(
        self,
        schedule: dict,
        trip: dict,
        *,
        departure: datetime | None,
        target_soc: float | None,
        ev_soc: float | None,
        now: datetime,
        current_limit_a: int,
        phase_control_available: bool,
        timezone_name: str,
        charging_efficiency_pct: float,
    ) -> dict:
        """Prevent mode/phase chatter while the same manual trip is still outstanding."""
        previous = self._last_ev_action
        if (
            not self._same_manual_trip(trip, departure, target_soc)
            or departure is None
            or target_soc is None
            or ev_soc is None
            or target_soc <= ev_soc + 0.5
            or departure <= now
        ):
            return schedule

        previous_status = previous.get("status")
        previous_phases = previous.get("charging_phases")
        try:
            previous_phases = int(previous_phases)
        except (TypeError, ValueError, OverflowError):
            previous_phases = None
        if previous_phases not in {1, 3}:
            previous_phases = int(schedule.get("phases") or 3)

        energy_wh = required_charge_energy_wh(
            current_soc_pct=float(ev_soc),
            target_soc_pct=float(target_soc),
            battery_capacity_kwh=float(
                self._option(
                    CONF_EV_BATTERY_CAPACITY_KWH,
                    DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
                )
            ),
            charging_efficiency_pct=charging_efficiency_pct,
        )
        if energy_wh is None:
            return schedule

        if previous_status in {
            "default_charge",
            "default_charge_waiting_for_soc",
            "default_charge_waiting_for_energy",
        } and schedule.get("mode") != "default_charge":
            # Once the native Next Trip estimator has failed and the bounded
            # fallback has started, do not toggle back and forth as a changing
            # cloud SoC moves the calculated deadline across a threshold. Still
            # reduce the fallback current when a newer SoC snapshot proves less
            # energy is needed.
            if current_limit_a < 1:
                return schedule
            current_a = schedule.get("recommended_current_a")
            if current_a is None:
                current_a = previous.get("scheduled_current_a")
            try:
                current_a = int(current_a)
            except (TypeError, ValueError, OverflowError):
                current_a = int(current_limit_a)
            if not 1 <= current_a <= current_limit_a:
                current_a = int(current_limit_a)
            return {
                **schedule,
                "mode": "default_charge",
                "reason": (
                    "The same manual trip is already in supervised Default/Basic "
                    "fallback. Keep that bounded strategy until its target is met "
                    "or the trip expires."
                ),
                "energy_wh": energy_wh,
                "current_a": current_a,
                "recommended_current_a": current_a,
                "stop_time_seconds": stop_time_seconds(departure, timezone_name),
                "phases": previous_phases,
                "phase_mode": (
                    ("1" if previous_phases == 1 else "2")
                    if phase_control_available
                    else None
                ),
                "priority_override": True,
                "deadline_feasible": False,
                "grid_limit_overridden": bool(
                    schedule.get(
                        "grid_limit_overridden",
                        previous.get("grid_limit_overridden", False),
                    )
                ),
            }

        if (
            previous_status == "automatic_stop"
            and schedule.get("mode") == "eco"
            and schedule.get("priority_override")
        ):
            # Once Next Trip is armed, a small SoC/time recalculation must not
            # disarm it and then re-arm it on the next 15-second cycle.
            current_a = schedule.get("recommended_current_a")
            if current_a is None:
                current_a = previous.get("scheduled_current_a")
            try:
                current_a = int(current_a)
            except (TypeError, ValueError, OverflowError):
                return schedule
            if not 1 <= current_a <= current_limit_a:
                return schedule
            return {
                **schedule,
                "mode": "automatic_stop",
                "reason": (
                    "Keep the already armed Next Trip schedule for this manual "
                    "journey; small SoC/time changes do not switch the charger "
                    "back to ECO before the target is reached."
                ),
                "energy_wh": energy_wh,
                "current_a": current_a,
                "stop_time_seconds": stop_time_seconds(departure, timezone_name),
                "phases": previous_phases,
                "phase_mode": (
                    ("1" if previous_phases == 1 else "2")
                    if phase_control_available
                    else None
                ),
                "priority_override": True,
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
            "default_charge_waiting_for_soc",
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
            reason = (
                "Map the go-e connection, PV-surplus, pause, logic-mode and PV-generation "
                "entities before enabling go-e control."
            )
            self._set_pv_data_status("not_configured", reason, now=now)
            return {"status": "not_configured", "reason": reason}

        config_entry_id, binding_error = self._goe_service_config_id()
        if binding_error:
            self._set_pv_data_status("configuration_error", binding_error, now=now)
            return {"status": "configuration_error", "reason": binding_error}
        self._goe_config_entry_id = config_entry_id
        self._pv_data_diagnostics["config_entry_id"] = config_entry_id

        if not self.hass.services.has_service(GOE_DOMAIN, GOE_PV_DATA_SERVICE):
            reason = "The go-e APIv2 set_pv_data service is unavailable."
            self._set_pv_data_status("service_missing", reason, now=now)
            return {"status": "goe_service_missing", "reason": reason}

        connected, connection_age = _boolean_state(
            self.hass, self._option(CONF_EV_CONNECTED_ENTITY), now
        )
        if connected is None:
            reason = "The vehicle connection signal is unavailable or stale."
            self._set_pv_data_status("connection_unavailable", reason, now=now)
            return {
                "status": "connection_unavailable",
                "reason": reason,
                "connection_age_seconds": connection_age,
            }
        if not connected:
            self._set_pv_data_status(
                "waiting_for_vehicle",
                "PV telemetry is sent only while the vehicle is physically connected.",
                now=now,
            )

        sensor_ages = data.get("sensor_age_seconds", {})
        ev_soc_age = data.get("ev_soc_age_seconds", sensor_ages.get("ev_soc"))
        ev_soc = data.get("ev_soc_pct")
        if ev_soc is None:
            ev_soc = data.get("ev_soc_last_known_pct")
        if (
            ev_soc_age is None
            or not 0 <= ev_soc_age <= EV_SOC_PLANNING_MAX_AGE_SECONDS
        ):
            ev_soc = None
        ev_power = data.get("ev_charging_power_w")
        ev_power_age = sensor_ages.get("ev_charging_power")
        if ev_power_age is None or ev_power_age > 60:
            ev_power = None
        trip = await self._departure_target(
            now, ev_soc, learned_plan=data.get("mobility_learning")
        )
        departure = (
            trip.get("departure_at")
            if isinstance(trip.get("departure_at"), datetime)
            else None
        )
        target_soc = trip.get("target_soc_pct")
        if not isinstance(target_soc, (int, float)):
            target_soc = None

        # A manually planned journey has priority. Otherwise, when the
        # forecast predicts PV export after the battery fills, consume some
        # of the stored energy in the connected EV before that surplus arrives.
        solar_current_limit_a = None
        battery_power = data.get("battery_power_w")
        battery_power_age = sensor_ages.get("battery_power")
        max_battery_discharge_kw = float(
            self._option(
                CONF_BATTERY_MAX_DISCHARGE,
                DEFAULTS[CONF_BATTERY_MAX_DISCHARGE],
            )
        )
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
                return {
                    "status": "phase_mode_unavailable",
                    "reason": (
                        "The mapped go-e phase-mode select must expose the live options "
                        "0 (automatic), 1 (single phase) and 2 (three phases)."
                    ),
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
        if (
            trip.get("source") != "manual_trip"
            and self._option(CONF_EV_SOLAR_OVERFLOW_ENABLED, True)
            and ev_soc is not None
            and data.get("battery_soc_pct") is not None
            and battery_power is not None
            and battery_power_age is not None
            and battery_power_age <= 60
            and ev_power is not None
            and max_battery_discharge_kw > 0
            and phases in {1, 3}
            and current_limits is not None
        ):
            current_battery_discharge_w = max(0.0, -float(battery_power))
            other_battery_discharge_w = max(
                0.0, current_battery_discharge_w - max(0.0, float(ev_power))
            )
            battery_headroom_w = max(
                0.0,
                max_battery_discharge_kw * 1000 - other_battery_discharge_w,
            )
            # With active psm control, the later departure planner may select
            # three phases. Keep this battery-derived current cap conservative
            # for that maximum phase count rather than the static fallback.
            solar_phases = 3 if phase_control_available else phases
            solar_current_limit_a = int(
                battery_headroom_w // (230.0 * solar_phases)
            )
            overflow = plan_solar_overflow_absorption(
                pv_profile=data.get("pv_forecast_profile_24h", []),
                load_profile=data.get("learning_total_load_profile_24h", []),
                battery_soc_pct=data.get("battery_soc_pct"),
                battery_capacity_kwh=float(
                    self._option(CONF_BATTERY_CAPACITY, DEFAULTS[CONF_BATTERY_CAPACITY])
                ),
                battery_reserve_soc_pct=max(
                    float(self._option(
                        CONF_BATTERY_RESERVE_SOC,
                        DEFAULTS[CONF_BATTERY_RESERVE_SOC],
                    )),
                    float(self._option(
                        CONF_BATTERY_PROTECT_SOC_PCT,
                        DEFAULTS[CONF_BATTERY_PROTECT_SOC_PCT],
                    )),
                ),
                ev_soc_pct=ev_soc,
                ev_battery_capacity_kwh=float(
                    self._option(
                        CONF_EV_BATTERY_CAPACITY_KWH,
                        DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
                    )
                ),
                ev_charging_efficiency_pct=float(
                    self._option(
                        CONF_EV_CHARGING_EFFICIENCY_PCT,
                        DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
                    )
                ),
                ev_max_target_soc_pct=float(
                    self._option(
                        CONF_EV_SOLAR_OVERFLOW_MAX_SOC_PCT,
                        DEFAULTS[CONF_EV_SOLAR_OVERFLOW_MAX_SOC_PCT],
                    )
                ),
            )
            if (
                overflow.get("status") == "shift_available"
                and solar_current_limit_a >= current_min_a
            ):
                deadline = datetime.fromisoformat(overflow["deadline_at"])
                if target_soc is None or overflow["target_soc_pct"] > target_soc:
                    target_soc = overflow["target_soc_pct"]
                if departure is None or deadline < departure:
                    departure = deadline
                trip = {
                    **trip,
                    "source": (
                        "solar_overflow"
                        if trip.get("source") != "mobility_history"
                        else "mobility_history"
                    ),
                    "departure_at": departure,
                    "target_soc_pct": target_soc,
                    "solar_overflow": overflow,
                }

        previous_phases = None
        if self._same_manual_trip(trip, departure, target_soc):
            previous_status = self._last_ev_action.get("status")
            if previous_status in {
                "automatic_stop",
                "default_charge",
                "default_charge_waiting_for_soc",
                "default_charge_waiting_for_energy",
            }:
                previous_phases = self._last_ev_action.get("charging_phases")

        schedule = plan_ev_charge_with_phase_control(
            phase_control_available=phase_control_available,
            preferred_phases=previous_phases,
            priority_override=trip.get("source") == "manual_trip",
            connected=connected,
            ev_soc_pct=ev_soc,
            target_soc_pct=target_soc,
            departure_at=departure,
            now=now,
            timezone_name=self.hass.config.time_zone or "UTC",
            battery_capacity_kwh=float(
                self._option(
                    CONF_EV_BATTERY_CAPACITY_KWH,
                    DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
                )
            ),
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
            max_current_a=(
                min(effective_current_cap_a, solar_current_limit_a)
                if trip.get("solar_overflow") and solar_current_limit_a is not None
                else effective_current_cap_a
            ),
            min_current_a=current_min_a,
            current_step_a=current_step_a,
            phases=phases,
            schedule_lead_hours=(
                min(
                    24,
                    max(
                        int(
                            self._option(
                                CONF_EV_SCHEDULE_LEAD_HOURS,
                                DEFAULTS[CONF_EV_SCHEDULE_LEAD_HOURS],
                            )
                        ),
                        int(max(1, (departure - now).total_seconds() // 3600 + 1)),
                    ),
                )
                if trip.get("solar_overflow") and departure is not None
                else int(
                    self._option(
                        CONF_EV_SCHEDULE_LEAD_HOURS,
                        DEFAULTS[CONF_EV_SCHEDULE_LEAD_HOURS],
                    )
                )
            ),
            charging_efficiency_pct=float(
                self._option(
                    CONF_EV_CHARGING_EFFICIENCY_PCT,
                    DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
                )
            ),
        )
        schedule = self._stabilize_manual_trip_schedule(
            schedule,
            trip,
            departure=departure,
            target_soc=target_soc,
            ev_soc=ev_soc,
            now=now,
            current_limit_a=effective_current_cap_a,
            phase_control_available=phase_control_available,
            timezone_name=self.hass.config.time_zone or "UTC",
            charging_efficiency_pct=float(
                self._option(
                    CONF_EV_CHARGING_EFFICIENCY_PCT,
                    DEFAULTS[CONF_EV_CHARGING_EFFICIENCY_PCT],
                )
            ),
        )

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

        if schedule.get("mode") == "default_charge" and (
            ev_soc is None
            or ev_soc_age is None
            or not 0 <= ev_soc_age <= GOE_DEFAULT_FALLBACK_MAX_SOC_AGE_SECONDS
        ):
            age_text = (
                "unavailable"
                if ev_soc_age is None
                else f"{ev_soc_age:.0f} seconds old"
            )
            schedule = {
                **schedule,
                "mode": "eco",
                "default_fallback_blocked": True,
                "reason": (
                    "The departure target is at risk, but supervised Default/Basic "
                    "charging needs a valid ID.4 SoC snapshot from the last 24 hours. "
                    f"The current SoC is {age_text}."
                ),
            }

        if (
            connected
            and departure is not None
            and target_soc is not None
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
                ev_soc=ev_soc,
                ev_soc_age=ev_soc_age,
            )
            if not default_energy_control["ok"]:
                schedule = {
                    **schedule,
                    "mode": "eco",
                    "default_fallback_blocked": True,
                    "reason": default_energy_control["reason"],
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
                "default_charge_waiting_for_soc",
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
            # since plug-in. It stays fixed until reached; a newer VW snapshot
            # is required before HEMS can authorise another energy tranche.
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
                        "default_charge_waiting_for_soc",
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
            "target_soc_pct": target_soc,
            "reason": schedule.get("reason") or trip.get("reason"),
            "planning_status": trip.get("status"),
            "departure_support": trip.get("departure_support", 0),
            "completed_trip_support": trip.get("completed_trip_support", 0),
            "minimum_trip_support": trip.get("minimum_support", 3),
            "distance_km": trip.get("distance_km"),
            "required_energy_wh": schedule.get("energy_wh"),
            "scheduled_current_a": schedule.get("current_a"),
            "charging_phases": schedule.get("phases"),
            "phase_mode": schedule.get("phase_mode"),
            "deadline_feasible": schedule.get("deadline_feasible"),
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
            "solar_overflow": trip.get("solar_overflow"),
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
            "default_charge_waiting_for_soc",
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
            return await self._async_apply_locked(data, now)

    async def _async_apply_locked(self, data: dict, now: datetime) -> dict:
        """Apply the two coordinated control loops when explicitly enabled."""
        if not self._control_active():
            await self.async_stop()
            restore = {"restored": [], "failures": []}
            if self.history.control_baselines:
                restore = await self.async_restore_originals()
            if not restore["failures"]:
                self._goe_applied_mode = None
                self._goe_baseline_restore_pending = False
                self._baseline_recovery_blocked = False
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
        try:
            # Fronius receives the confirmed EV decision so a manual trip can
            # release battery support in the same control cycle.
            fronius_result = await self._apply_fronius(
                data, now, ev_control=ev_result
            )
        except Exception as err:
            _LOGGER.error(
                "HEMS Fronius controller failed",
                exc_info=(type(err), err, err.__traceback__),
            )
            fronius_result = {"status": "error", "reason": str(err)[:250]}
        if ev_result.get("status") in {
            "eco",
            "automatic_stop",
            "default_charge",
            "default_charge_waiting_for_soc",
            "default_charge_waiting_for_energy",
        }:
            self._goe_applied_mode = ev_result["status"]
            self._goe_baseline_restore_pending = False
        self._last_ev_action = ev_result
        self._last_fronius_action = fronius_result
        return {
            "status": "active",
            "ev": ev_result,
            "fronius": fronius_result,
            "goe_pv_telemetry": dict(self._pv_data_diagnostics),
        }

    async def async_plan_trip(
        self,
        *,
        departure: datetime,
        distance_km: float,
        current_soc_pct: float,
        current_soc_updated_at: str | None = None,
        current_soc_age_seconds: float | None = None,
    ) -> dict:
        """Persist a one-off trip plan expressed as distance and departure."""
        if departure.tzinfo is None:
            raise ValueError("Departure must include a timezone.")
        if departure <= datetime.now(departure.tzinfo):
            raise ValueError("Departure must be in the future.")
        target = manual_trip_target_soc(
            current_soc_pct=float(current_soc_pct),
            distance_km=float(distance_km),
            battery_capacity_kwh=float(
                self._option(
                    CONF_EV_BATTERY_CAPACITY_KWH,
                    DEFAULTS[CONF_EV_BATTERY_CAPACITY_KWH],
                )
            ),
            consumption_kwh_per_100km=float(
                self._option(
                    CONF_EV_CONSUMPTION_KWH_PER_100KM,
                    DEFAULTS[CONF_EV_CONSUMPTION_KWH_PER_100KM],
                )
            ),
            buffer_pct=float(
                self._option(
                    CONF_EV_TARGET_SOC_BUFFER_PCT,
                    DEFAULTS[CONF_EV_TARGET_SOC_BUFFER_PCT],
                )
            ),
        )
        plan = {
            "source": "manual_trip",
            "departure_at": departure.isoformat(),
            "distance_km": round(float(distance_km), 1),
            "target_soc_pct": target,
            "initial_soc_pct": round(float(current_soc_pct), 1),
            "initial_soc_updated_at": current_soc_updated_at,
            "initial_soc_age_seconds": (
                round(float(current_soc_age_seconds), 1)
                if current_soc_age_seconds is not None
                else None
            ),
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.history.set_trip_plan(plan)
        await self.history.async_save(force=True)
        await self.coordinator.async_request_refresh()
        return plan

    async def async_clear_trip(self) -> None:
        """Remove a pending manual trip plan."""
        self.history.clear_trip_plan()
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
            "default_charge_waiting_for_soc",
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

    async def async_shutdown(self) -> None:
        """Cancel timers and restore mapped device setpoints to their baselines."""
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
