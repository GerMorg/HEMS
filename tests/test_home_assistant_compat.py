"""Import, metadata and translation checks against the supported HA runtime."""

import asyncio
import importlib
import json
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import probatio
from homeassistant.config_entries import OptionsFlowWithReload
from homeassistant.const import Platform
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector

import custom_components.home_energy_manager as integration_module
from custom_components.home_energy_manager import actuator as actuator_module
from custom_components.home_energy_manager.actuator import HEMSControlAdapter
from custom_components.home_energy_manager.button import (
    HEMSPlanTripButton,
    HEMSRediscoverButton,
)
from custom_components.home_energy_manager.config_flow import (
    HEMSOptionsFlow,
    _entity_option_label,
    normalise_options,
)
from custom_components.home_energy_manager.const import (
    CONF_AUTOMATIC_CONTROL_ENABLED,
    CONF_BATTERY_POWER_MAX_AGE_SECONDS,
    CONF_BATTERY_STANDBY_ENTITY,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MODE,
    MODE_ACTIVE,
    MODE_SHADOW,
    MODES,
    PLATFORMS,
    ROLE_BATTERY_POWER,
    ROLE_BATTERY_SOC,
    VERSION,
    migrate_operating_mode_options,
)
from custom_components.home_energy_manager.coordinator import (
    BATTERY_STANDBY_POWER_TOLERANCE_W,
    HEMSCoordinator,
    _battery_flow_required,
    _battery_standby_power_mismatch_w,
    _latest_total_load_sample_age_seconds,
    _max_age_for_role,
    _normalise_value,
    _read_binary_state,
    _read_numeric_state,
    _resolve_battery_power,
)
from custom_components.home_energy_manager.select import HEMSModeSelect
from custom_components.home_energy_manager.sensor import (
    RETIRED_SENSOR_KEYS,
    SENSORS,
    HEMSSensor,
    _active_sensor_descriptions,
    _cleanup_unneeded_sensor_entities,
    _ev_control_summary,
    _model_runtime_status,
)

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "home_energy_manager"


def test_model_runtime_status_exposes_activation_and_dependency_gates() -> None:
    coordinator = SimpleNamespace(
        data={
            "mode": "active",
            "pv_forecast_status": "ready",
            "pv_forecast_points": 96,
            "pv_forecast_profile_24h": [{"watts": 1000}],
            "pv_forecast_source": "GeoSphere",
            "pv_forecast_verified_count": 8,
            "pv_forecast_verification_metrics": [{"source": "GeoSphere"}],
            "learning_status": "established",
            "learning_confidence_pct": 82.0,
            "learning_support_days": 24,
            "learning_history_intervals": 1200,
            "learning_calendar_status": "ready",
            "mobility_learning": {
                "status": "learning",
                "completed_trip_support": 2,
                "minimum_support": 3,
                "reason": "Need one more completed trip.",
            },
            "shadow_energy_plan_status": "ready",
            "shadow_energy_plan_reason": None,
            "control_status": {
                "ev": {
                    "planning_status": "trip_energy_already_available",
                    "source": "manual_trip",
                    "uses_vehicle_soc_for_live_control": False,
                },
                "fronius": {
                    "status": "active",
                    "action": "protect_battery",
                    "reason": "Low Reserva SoC.",
                    "forecast_alignment_status": "unavailable_or_misaligned",
                    "optimizer_schedule_status": "used",
                    "optimizer_scheduled_charge_kw": 0.0,
                    "optimizer_scheduled_discharge_kw": 0.5,
                    "optimizer_scheduled_grid_import_kw": 3.2,
                    "optimizer_scheduled_stress_grid_import_kw": 4.1,
                    "optimizer_schedule_validated_slots": 96,
                },
            },
        },
        options={
            "mode": "active",
            "shadow_economics_enabled": False,
            "global_optimizer_enabled": True,
        },
    )
    status = _model_runtime_status(coordinator)
    models = status["models"]
    assert status["operating_mode"] == "active"
    assert models["pv_forecast"]["status"] == "running"
    assert models["pv_forecast_verification"]["status"] == "scoring"
    assert models["household_load_learning"]["status"] == "ready"
    assert models["mobility_learning"]["completed_trip_support"] == 2
    assert models["economic_dispatch"]["enabled"] is True
    assert models["economic_dispatch"]["status"] == "ready"
    assert models["global_optimizer"]["status"] == "active"
    assert (
        models["global_optimizer"]["forecast_alignment_status"]
        == "unavailable_or_misaligned"
    )
    assert models["global_optimizer"]["optimizer_schedule_status"] == "used"
    assert models["global_optimizer"]["optimizer_scheduled_charge_kw"] == 0.0
    assert models["global_optimizer"]["optimizer_scheduled_discharge_kw"] == 0.5
    assert models["global_optimizer"]["optimizer_scheduled_grid_import_kw"] == 3.2
    assert models["global_optimizer"]["optimizer_scheduled_stress_grid_import_kw"] == 4.1
    assert models["global_optimizer"]["optimizer_schedule_validated_slots"] == 96
    assert models["ev_charge_planner"]["uses_vehicle_soc_for_live_control"] is False


def test_model_runtime_counts_learned_mobility_only_with_goe_connection_entity() -> None:
    coordinator = SimpleNamespace(
        data={
            "mode": "shadow",
            "mobility_learning": {
                "status": "learned",
                "completed_trip_support": 4,
                "minimum_support": 3,
                "reason": None,
            },
            "control_status": {
                "ev": {"planning_status": "manual_trip", "status": "eco"},
            },
        },
        options={
            "mode": "shadow",
            "ev_connected_entity": "binary_sensor.goe_car_connected",
            "ev_odometer_entity": "sensor.id4_odometer",
        },
    )
    status = _model_runtime_status(coordinator)
    mobility = status["models"]["mobility_learning"]
    assert mobility["enabled"] is True
    assert mobility["ready"] is True
    assert mobility["status"] == "learned"
    assert mobility["connection_entity_configured"] is True
    assert mobility["odometer_entity_configured"] is True
    assert status["models"]["ev_charge_planner"]["ready"] is True
    assert status["models_ready"] >= 2


def test_austrian_calendar_features_are_ready_without_optional_ha_calendar() -> None:
    coordinator = SimpleNamespace(
        data={
            "mode": "monitor",
            "learning_calendar_status": "not_configured",
            "learning_calendar_state": "niederoesterreich",
            "control_status": {},
        },
        options={"mode": "monitor"},
    )
    calendar = _model_runtime_status(coordinator)["models"]["calendar_features"]
    assert calendar["enabled"] is True
    assert calendar["ready"] is True
    assert calendar["status"] == "ready"
    assert "Built-in Austrian calendar" in calendar["reason"]


def test_odometer_without_goe_connection_does_not_enable_mobility_learning() -> None:
    coordinator = SimpleNamespace(
        data={
            "mode": "monitor",
            "mobility_learning": {"status": "learned", "completed_trip_support": 5},
            "control_status": {},
        },
        options={
            "mode": "monitor",
            "ev_odometer_entity": "sensor.id4_odometer",
        },
    )
    mobility = _model_runtime_status(coordinator)["models"]["mobility_learning"]
    assert mobility["enabled"] is False
    assert mobility["ready"] is False
    assert mobility["status"] == "connection_entity_not_configured"
    assert mobility["odometer_entity_configured"] is True
    assert "GO-E vehicle-connection" in mobility["reason"]


def test_model_runtime_status_marks_optional_models_disabled_in_monitor() -> None:
    coordinator = SimpleNamespace(
        data={"mode": "monitor", "control_status": {}},
        options={
            "mode": "monitor",
            "shadow_economics_enabled": False,
            "global_optimizer_enabled": False,
        },
    )
    models = _model_runtime_status(coordinator)["models"]
    assert models["economic_dispatch"]["status"] == "disabled"
    assert models["global_optimizer"]["status"] == "disabled"
    assert models["pv_forecast"]["enabled"] is True
    assert models["household_load_learning"]["enabled"] is True


def test_all_home_assistant_modules_import() -> None:
    """Import every integration module under the pinned Home Assistant release."""
    modules = (
        "__init__",
        "button",
        "date",
        "number",
        "time",
        "trip_form",
        "actuator",
        "config_flow",
        "const",
        "coordinator",
        "diagnostics",
        "discovery",
        "forecast_provider",
        "history",
        "installation",
        "select",
        "sensor",
    )
    for module in modules:
        importlib.import_module(f"custom_components.home_energy_manager.{module}")

    assert integration_module.DateTime is datetime
    assert isinstance(datetime.now(UTC), integration_module.DateTime)
    validated_departure = cv.datetime("2026-12-20T07:30:00+01:00")
    assert isinstance(validated_departure, integration_module.DateTime)

    for module in (
        "calendar_features",
        "control",
        "dispatch",
        "energy",
        "forecast_metrics",
        "global_optimizer",
        "learning",
        "mobility",
        "solar",
    ):
        imported = importlib.import_module(
            f"custom_components.home_energy_manager.hem_core.{module}"
        )
        assert Path(imported.__file__).is_relative_to(INTEGRATION)


def test_historical_ev_connection_state_is_retained_without_relaxing_live_freshness() -> None:
    now = datetime.now(UTC)
    changed_at = now - timedelta(hours=6)
    state = SimpleNamespace(
        state="off", last_reported=changed_at, last_updated=changed_at, last_changed=changed_at
    )
    hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda entity_id: state if entity_id == "binary_sensor.ev_connected" else None
        )
    )
    assert _read_binary_state(
        hass, "binary_sensor.ev_connected", now, max_age_seconds=None
    ) == (False, 21_600.0)
    assert _read_binary_state(
        hass, "binary_sensor.ev_connected", now, max_age_seconds=120
    ) == (None, 21_600.0)


def test_trip_learning_support_is_visible_when_control_is_disabled() -> None:
    sensor = SimpleNamespace(
        entity_description=SimpleNamespace(key="ev_trip_plan_status"),
        coordinator=SimpleNamespace(
            data={
            "entity_map": {"ev_soc": "sensor.id4_soc"},
            "control_status": {"status": "disabled"},
            "mode": "shadow",
            "mobility_learning": {
                "status": "warming_up",
                "reason": "Need more completed journeys.",
                "departure_support": 2,
                "completed_trip_support": 1,
                "minimum_support": 3,
                "connection_sample_count": 80,
                "reconnect_transition_count": 1,
                "post_reconnect_soc_report_count": 1,
                "pending_return_soc_count": 0,
            },
        },
            history=SimpleNamespace(trip_plan=None, trip_draft=None),
            options={},
        ),
    )
    attributes = HEMSSensor.extra_state_attributes.fget(sensor)
    assert attributes["completed_trip_support"] == 1
    assert attributes["departure_support"] == 2
    assert attributes["mobility_learning_status"] == "warming_up"
    assert attributes["reconnect_transition_count"] == 1


def test_upgrade_removes_only_the_retired_combined_trip_datetime_entity(
    monkeypatch,
) -> None:
    from custom_components.home_energy_manager import date as date_module
    from custom_components.home_energy_manager.date import (
        _remove_retired_datetime_entity,
    )

    removed: list[str] = []

    class FakeRegistry:
        def async_remove(self, entity_id: str) -> None:
            removed.append(entity_id)

    entries = [
        SimpleNamespace(
            domain="datetime",
            unique_id="entry123_id4_trip_departure",
            entity_id="datetime.hems_id4_abfahrt",
        ),
        SimpleNamespace(
            domain="datetime",
            unique_id="entry123_other_datetime",
            entity_id="datetime.hems_other",
        ),
        SimpleNamespace(
            domain="date",
            unique_id="entry123_id4_trip_date",
            entity_id="date.hems_abfahrtsdatum",
        ),
    ]
    registry = FakeRegistry()
    monkeypatch.setattr(date_module.er, "async_get", lambda hass: registry)
    monkeypatch.setattr(
        date_module.er,
        "async_entries_for_config_entry",
        lambda current_registry, entry_id: entries,
    )

    _remove_retired_datetime_entity(object(), SimpleNamespace(entry_id="entry123"))

    assert removed == ["datetime.hems_id4_abfahrt"]


def test_options_flow_uses_home_assistants_reload_helper() -> None:
    """Ensure the options flow follows the supported reload lifecycle."""
    assert issubclass(HEMSOptionsFlow, OptionsFlowWithReload)


def test_selector_configurations_are_valid() -> None:
    """Build the selector configs used by the setup wizard."""
    selector.NumberSelector(
        selector.NumberSelectorConfig(min=1, max=100, step=0.1, mode="box")
    )
    selector.NumberSelector(
        selector.NumberSelectorConfig(min=0, max=50, step=1, mode="slider")
    )
    selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=["positive_import", "negative_import"],
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )
    selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))
    selector.EntitySelector(selector.EntitySelectorConfig(domain="calendar"))


def test_ev_control_summary_distinguishes_feasible_and_at_risk_deadlines() -> None:
    assert _ev_control_summary(
        {"status": "automatic_stop", "deadline_feasible": True}
    ) == "Next Trip aktiv – Ziel voraussichtlich rechtzeitig erreichbar"
    assert _ev_control_summary(
        {"status": "automatic_stop", "deadline_feasible": False}
    ) == "Next Trip aktiv – Abfahrtsziel gefährdet"
    assert _ev_control_summary({"status": "automatic_stop"}) == "Next Trip aktiv"
    assert _ev_control_summary({"status": "eco"}) == (
        "ECO aktiv – PV-Überschuss hat Vorrang"
    )
    assert _ev_control_summary({"status": "write_failed"}) == (
        "GO-e-Steuerung nicht bestätigt (write_failed)"
    )


def test_manifest_and_translations_are_valid_json() -> None:
    """Validate metadata and ensure every setup/options step is translated."""
    manifest = json.loads((INTEGRATION / "manifest.json").read_text())
    assert manifest["domain"] == "home_energy_manager"
    assert manifest["config_flow"] is True
    assert manifest["version"] == VERSION
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert project["project"]["version"] == VERSION
    assert manifest["single_config_entry"] is True
    assert Platform.DATE in PLATFORMS
    assert Platform.TIME in PLATFORMS
    assert Platform.NUMBER in PLATFORMS

    required_steps = {"install", "entities", "grid", "behavior", "forecast", "economics", "control"}
    required_forecast_fields = {
        "pv_forecast_source",
        "geosphere_model",
        "latitude",
        "longitude",
        "austrian_state",
        "special_day_calendar_entity",
        "pv_array_1_kwp",
        "pv_array_1_tilt_deg",
        "pv_array_1_azimuth_deg",
        "pv_array_2_kwp",
        "pv_array_2_tilt_deg",
        "pv_array_2_azimuth_deg",
        "pv_system_losses_pct",
        "pv_temperature_coefficient_pct_per_c",
        "pv_inverter_max_ac_kw",
        "pv_noct_c",
        "pv_ground_albedo",
    }
    for filename in ("strings.json", "translations/de.json", "translations/en.json"):
        translations = json.loads((INTEGRATION / filename).read_text())
        options = translations["options"]["step"]
        assert {"date", "time", "number", "button"} <= translations["entity"].keys()
        assert "id4_trip_date" in translations["entity"]["date"]
        assert "id4_trip_time" in translations["entity"]["time"]
        assert "id4_trip_distance" in translations["entity"]["number"]
        assert {"plan_id4_trip", "clear_id4_trip"} <= translations["entity"]["button"].keys()
        assert required_steps <= options.keys()
        assert "tariffs" not in options
        assert all(
            placeholder in options["install"]["description"]
            for placeholder in (
                "{installation_summary}",
                "{hacs_status}",
                "{helios_energy_sensor_status}",
            )
        )
        assert required_forecast_fields <= options["forecast"]["data"].keys()
        assert {
            "shadow_economics_enabled",
            "import_energy_price_eur_kwh",
            "export_compensation_eur_kwh",
            "variable_grid_fee_eur_kwh",
            "battery_capacity_kwh",
            "battery_max_charge_kw",
            "battery_max_discharge_kw",
            "battery_reserve_soc_pct",
            "battery_round_trip_efficiency_pct",
            "battery_wear_cost_eur_kwh",
        } <= options["economics"]["data"].keys()
        assert {
            "ev_connected_entity",
            "goe_pv_surplus_switch_entity",
            "goe_charge_pause_switch_entity",
            "goe_logic_mode_entity",
            "goe_energy_target_entity",
            "goe_stop_time_entity",
            "goe_current_limit_entity",
            "fronius_discharge_limit_entity",
            "fronius_discharge_limit_switch_entity",
            "ev_charging_efficiency_pct",
            "battery_protect_soc_pct",
            "battery_saver_discharge_pct",
        } <= options["control"]["data"].keys()
        for step in options.values():
            assert set(step.get("data_description", {})) <= set(step.get("data", {}))
        selector_keys = {
            "grid_import_direction",
            "grid_export_direction",
            "legacy_grid_direction",
            "battery_direction",
            "ev_direction",
            "operating_mode",
            "forecast_source",
            "geosphere_model",
            "austrian_state",
        }
        assert selector_keys <= translations["selector"].keys()
        assert "active" in translations["selector"]["operating_mode"]
        assert "mode" in options["behavior"]["data"]
        assert "automatic_control_enabled" not in options["control"]["data"]
        assert {"grid_limit_kw", "safety_margin_pct"} <= options["grid"]["data"].keys()
        assert not {
            "import_price_eur_kwh",
            "export_price_eur_kwh",
            "capacity_price_eur_kw_month",
        } & options["grid"]["data"].keys()
        assert "pv_energy_total_entity" in options["entities"]["data"]
        assert "grid_import_power_entity" in options["entities"]["data"]
        assert "grid_export_power_entity" in options["entities"]["data"]
        assert "grid_power_entity" in options["entities"]["data"]
        assert "pv_power_entity" in options["entities"]["data"]
        assert "battery_standby_entity" in options["entities"]["data"]
        assert "house_load_power_entity" not in options["entities"]["data"]
        assert "grid_import_power_sign" in options["behavior"]["data"]
        assert "grid_export_power_sign" in options["behavior"]["data"]
        assert "house_load_includes_ev_charger" in options["behavior"]["data"]
        assert "house_load_include_battery_flow" not in options["behavior"]["data"]
        assert "house_load_include_battery_flow" not in options["behavior"]["data_description"]
        assert "battery_power_sign" in options["behavior"]["data"]
        assert "battery_power_max_age_seconds" in options["behavior"]["data"]
        assert "ev_charging_power_sign" in options["behavior"]["data"]
        assert "auto_discover_entities" in options["entities"]["data"]
        assert "discovered_summary" in options["entities"]["description"]
        assert {
            "power_sensor_max_age_seconds",
            "battery_power_max_age_seconds",
            "soc_sensor_max_age_seconds",
            "forecast_sensor_max_age_seconds",
            "max_power_sanity_kw",
        } <= options["behavior"]["data"].keys()


def test_battery_power_sensor_uses_independent_freshness_limit() -> None:
    """Accept slower battery telemetry while retaining strict age diagnostics."""
    now = datetime.now(UTC)
    reported_at = now - timedelta(seconds=300)
    state = SimpleNamespace(
        state="1.25",
        attributes={"unit_of_measurement": "kW", "friendly_name": "Battery power"},
        last_reported=reported_at,
    )
    hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda entity_id: state if entity_id == "sensor.battery" else None
        )
    )

    assert _max_age_for_role(
        ROLE_BATTERY_POWER,
        {"power_sensor_max_age_seconds": 120},
    ) == 900
    assert _max_age_for_role(
        ROLE_BATTERY_POWER,
        {"power_sensor_max_age_seconds": 120, CONF_BATTERY_POWER_MAX_AGE_SECONDS: 600},
    ) == 600

    value, unit, age, status, _ = _read_numeric_state(
        hass, "sensor.battery", now, max_age_seconds=120
    )
    assert status == "stale"
    assert value == 1.25
    assert unit == "kW"
    assert age == 300

    value, unit, age, status, _ = _read_numeric_state(
        hass, "sensor.battery", now, max_age_seconds=900
    )
    assert status == "ok"
    assert age == 300
    assert _normalise_value(
        ROLE_BATTERY_POWER, value, unit, max_power_w=100_000
    ) == (1250.0, "ok")


def test_option_normalisation_removes_retired_and_duplicate_settings() -> None:
    """Keep the saved options minimal and prefer dedicated grid-flow sensors."""
    options = normalise_options(
        {
            "grid_import_power_entity": "sensor.grid_import",
            "grid_export_power_entity": "sensor.grid_export",
            "grid_power_entity": "sensor.legacy_grid",
            "house_load_power_entity": "sensor.old_house_load",
            "house_load_power_sign": "negative_consumption",
            "import_price_eur_kwh": 0.32,
            "export_price_eur_kwh": 0.08,
            "capacity_price_eur_kw_month": 3.5,
        }
    )

    assert options["grid_import_power_entity"] == "sensor.grid_import"
    assert options["grid_export_power_entity"] == "sensor.grid_export"
    assert options["grid_power_entity"] is None
    assert "house_load_power_entity" not in options
    assert "house_load_power_sign" not in options
    assert "import_price_eur_kwh" not in options
    assert "export_price_eur_kwh" not in options
    assert "capacity_price_eur_kw_month" not in options
    assert options["house_load_includes_ev_charger"] is False
    assert options[CONF_BATTERY_POWER_MAX_AGE_SECONDS] == 900


def test_option_normalisation_accepts_austrian_state_and_optional_calendar() -> None:
    options = normalise_options(
        {
            "austrian_state": "vorarlberg",
            "special_day_calendar_entity": "calendar.school_holidays",
        }
    )
    assert options["austrian_state"] == "vorarlberg"
    assert options["special_day_calendar_entity"] == "calendar.school_holidays"

    invalid = normalise_options({"austrian_state": "not-a-state"})
    assert invalid["austrian_state"] == "unknown"


def test_option_normalisation_preserves_optional_pv_coordinates() -> None:
    """Keep manually entered PV coordinates and avoid inventing a 0,0 default."""
    options = normalise_options(
        {
            CONF_LATITUDE: 47.691234,
            CONF_LONGITUDE: 16.071234,
        }
    )
    assert options[CONF_LATITUDE] == 47.691234
    assert options[CONF_LONGITUDE] == 16.071234

    # Before the forecast form is submitted, HA coordinates remain the fallback.
    without_coordinates = normalise_options({})
    assert CONF_LATITUDE not in without_coordinates
    assert CONF_LONGITUDE not in without_coordinates

    # Invalid coordinates are discarded instead of silently clamped to another place.
    invalid = normalise_options(
        {CONF_LATITUDE: "nan", CONF_LONGITUDE: 200.0}
    )
    assert CONF_LATITUDE not in invalid
    assert CONF_LONGITUDE not in invalid


def test_pv_coordinates_survive_complete_options_submission_and_reopen() -> None:
    """Exercise the complete forecast -> economics save -> reopen sequence."""
    async def submit_and_reopen() -> None:
        latitude = 47.691234
        longitude = 16.071234
        flow = HEMSOptionsFlow()
        flow.flow_id = "coordinate-save-flow"
        flow.handler = "test-entry"
        flow.context = {}
        flow.hass = SimpleNamespace(
            config=SimpleNamespace(latitude=48.0, longitude=17.0)
        )
        flow._options = {}

        economics_form = await flow.async_step_forecast(
            user_input={
                CONF_LATITUDE: latitude,
                CONF_LONGITUDE: longitude,
            }
        )
        assert economics_form["type"] is FlowResultType.FORM
        assert economics_form["step_id"] == "economics"

        control_form = await flow.async_step_economics(user_input={})
        assert control_form["type"] is FlowResultType.FORM
        assert control_form["step_id"] == "control"
        result = await flow.async_step_control(user_input={})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_LATITUDE] == latitude
        assert result["data"][CONF_LONGITUDE] == longitude

        # Home Assistant supplies the saved options on the next options-flow run.
        flow._options = dict(result["data"])
        reopened = await flow.async_step_forecast()
        serialized = probatio.to_field_list(
            reopened["data_schema"],
            custom_serializer=cv.custom_serializer,
        )
        encoded = json.dumps(serialized)
        assert str(latitude) in encoded
        assert str(longitude) in encoded

    asyncio.run(submit_and_reopen())


def test_option_normalisation_clamps_invalid_values_and_keeps_legacy_meter() -> None:
    """Validate retained numeric values and preserve the signed-meter migration path."""
    options = normalise_options(
        {
            "grid_power_entity": "sensor.legacy_grid",
            "power_sensor_max_age_seconds": 999999,
            "soc_sensor_max_age_seconds": -1,
            "battery_power_max_age_seconds": 999999,
            "max_power_sanity_kw": float("nan"),
            "pv_array_1_kwp": "not-a-number",
            "mode": "automatic",
        }
    )

    assert options["grid_power_entity"] == "sensor.legacy_grid"
    assert options["power_sensor_max_age_seconds"] == 3600
    assert options["soc_sensor_max_age_seconds"] == 60
    assert options[CONF_BATTERY_POWER_MAX_AGE_SECONDS] == 3600
    assert options["max_power_sanity_kw"] == 100.0
    assert options["pv_array_1_kwp"] == 0.0
    assert options["mode"] == "monitor"


def test_entity_mapping_labels_include_friendly_name_and_entity_id() -> None:
    """Display names stay readable without hiding exact IDs needed for setup."""
    hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda entity_id: SimpleNamespace(
                attributes={"friendly_name": "Grid import"}
            )
        )
    )
    assert _entity_option_label(hass, "sensor.grid_import") == (
        "Grid import (sensor.grid_import)"
    )


def test_legacy_control_toggle_migrates_to_unified_active_mode() -> None:
    """A previously explicit hardware-control opt-in remains explicitly active."""
    runtime_migrated = migrate_operating_mode_options(
        {"mode": MODE_SHADOW, CONF_AUTOMATIC_CONTROL_ENABLED: True}
    )
    assert runtime_migrated == {"mode": MODE_ACTIVE}

    string_migrated = migrate_operating_mode_options(
        {"mode": MODE_SHADOW, CONF_AUTOMATIC_CONTROL_ENABLED: "on"}
    )
    assert string_migrated == {"mode": MODE_ACTIVE}

    runtime_passive = migrate_operating_mode_options(
        {"mode": MODE_SHADOW, CONF_AUTOMATIC_CONTROL_ENABLED: False}
    )
    assert runtime_passive == {"mode": MODE_SHADOW}

    migrated = normalise_options(
        {CONF_MODE: MODE_SHADOW, CONF_AUTOMATIC_CONTROL_ENABLED: True}
    )
    assert migrated["mode"] == MODE_ACTIVE
    assert CONF_AUTOMATIC_CONTROL_ENABLED not in migrated

    passive = normalise_options(
        {CONF_MODE: MODE_SHADOW, CONF_AUTOMATIC_CONTROL_ENABLED: False}
    )
    assert passive["mode"] == MODE_SHADOW
    assert CONF_AUTOMATIC_CONTROL_ENABLED not in passive

    invalid_mode = migrate_operating_mode_options({"mode": "unknown"})
    assert invalid_mode["mode"] == "monitor"


def test_pv_keepalive_continues_in_eco_and_next_trip_modes() -> None:
    """Keep the go-e dynamic PV feed alive in both supported charging modes."""
    async def exercise() -> None:
        now = datetime.now(UTC)
        ev_state = SimpleNamespace(
            state="on", last_reported=now, last_updated=now, last_changed=now
        )
        hass = SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: ev_state))
        for status in ("eco", "automatic_stop"):
            coordinator = SimpleNamespace(
                history=SimpleNamespace(),
                options={
                    "mode": MODE_ACTIVE,
                    "ev_connected_entity": "binary_sensor.ev_connected",
                    "pv_power_entity": "sensor.pv_generation",
                },
                data={
                    "grid_status": "ok",
                    "grid_power_source": "signed_grid_sensor",
                    "sensor_age_seconds": {"grid_power": 1, "pv_power": 1},
                    "pv_power_w": 2400,
                },
            )
            adapter = HEMSControlAdapter(hass, coordinator)
            adapter._last_ev_action = {"status": status}
            adapter._schedule_pv_data = Mock()
            await adapter._async_pv_tick(now)
            adapter._schedule_pv_data.assert_called_once_with(coordinator.data, now)

    asyncio.run(exercise())



def test_operating_mode_selector_includes_active_and_displays_saved_value() -> None:
    """The dashboard selector must be able to represent every persisted mode."""
    assert {MODE_ACTIVE, MODE_SHADOW, "monitor"} <= set(MODES)
    entity = SimpleNamespace(
        coordinator=SimpleNamespace(options={CONF_MODE: MODE_ACTIVE})
    )
    assert HEMSModeSelect.current_option.fget(entity) == MODE_ACTIVE


def test_operating_mode_selector_falls_back_from_invalid_persisted_value() -> None:
    entity = SimpleNamespace(
        coordinator=SimpleNamespace(options={CONF_MODE: "mystery"})
    )
    assert HEMSModeSelect.current_option.fget(entity) == "monitor"


def test_household_balance_requires_battery_power_when_battery_is_mapped() -> None:
    assert _battery_flow_required({ROLE_BATTERY_POWER: "sensor.battery_power"})
    assert _battery_flow_required({ROLE_BATTERY_SOC: "sensor.battery_soc"})
    assert _battery_flow_required({}, "binary_sensor.battery_standby")
    assert not _battery_flow_required({})


def test_battery_power_zero_requires_fresh_fronius_standby_signal() -> None:
    assert _resolve_battery_power(
        800.0,
        measured_age_seconds=869.0,
        battery_standby=True,
        battery_standby_status="ok",
    ) == (0.0, "verified_standby_zero")
    assert _resolve_battery_power(
        800.0,
        measured_age_seconds=20.0,
        battery_standby=True,
        battery_standby_status="ok",
    ) == (800.0, "measured")
    assert _resolve_battery_power(
        800.0,
        measured_age_seconds=869.0,
        battery_standby=False,
        battery_standby_status="ok",
    ) == (800.0, "measured_stale")
    assert _resolve_battery_power(
        None,
        measured_age_seconds=None,
        battery_standby=True,
        battery_standby_status="stale",
    ) == (None, "unavailable")


def test_live_battery_power_conflict_with_fresh_standby_is_diagnosed() -> None:
    mismatch = _battery_standby_power_mismatch_w(
        -255.69,
        measured_age_seconds=20.0,
        battery_standby=True,
        battery_standby_status="ok",
    )
    assert mismatch == 255.7
    assert mismatch > BATTERY_STANDBY_POWER_TOLERANCE_W

    # Small residuals are treated as measurement tolerance, not a conflict.
    assert (
        _battery_standby_power_mismatch_w(
            100.0,
            measured_age_seconds=20.0,
            battery_standby=True,
            battery_standby_status="ok",
        )
        is None
    )
    assert (
        _battery_standby_power_mismatch_w(
            -99.9,
            measured_age_seconds=20.0,
            battery_standby=True,
            battery_standby_status="ok",
        )
        is None
    )

    # A conflict is only asserted when both the measurement and standby proof
    # are fresh and the standby state is explicitly on.
    assert (
        _battery_standby_power_mismatch_w(
            500.0,
            measured_age_seconds=60.1,
            battery_standby=True,
            battery_standby_status="ok",
        )
        is None
    )
    assert (
        _battery_standby_power_mismatch_w(
            500.0,
            measured_age_seconds=20.0,
            battery_standby=True,
            battery_standby_status="stale",
        )
        is None
    )
    assert (
        _battery_standby_power_mismatch_w(
            500.0,
            measured_age_seconds=20.0,
            battery_standby=False,
            battery_standby_status="ok",
        )
        is None
    )
    assert (
        _battery_standby_power_mismatch_w(
            None,
            measured_age_seconds=None,
            battery_standby=True,
            battery_standby_status="ok",
        )
        is None
    )


def test_battery_standby_mapping_is_preserved_in_normalized_options() -> None:
    options = normalise_options(
        {CONF_BATTERY_STANDBY_ENTITY: "binary_sensor.fronius_battery_standby"}
    )
    assert options[CONF_BATTERY_STANDBY_ENTITY] == (
        "binary_sensor.fronius_battery_standby"
    )


def test_legacy_battery_flow_toggle_is_discarded() -> None:
    """Battery balancing is derived from the sensor map, not a second toggle."""
    options = normalise_options({"house_load_include_battery_flow": False})
    assert "house_load_include_battery_flow" not in options


def test_control_adapter_synchronizes_keepalive_with_operating_mode() -> None:
    async def exercise() -> None:
        coordinator = SimpleNamespace(
            options={CONF_MODE: MODE_ACTIVE},
            history=SimpleNamespace(control_baselines={}),
        )
        adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
        adapter.async_start = AsyncMock()
        adapter.async_stop = AsyncMock()
        adapter.async_restore_originals = AsyncMock()

        await adapter.async_update_mode()
        adapter.async_start.assert_awaited_once()
        adapter.async_stop.assert_not_awaited()

        coordinator.options[CONF_MODE] = MODE_SHADOW
        await adapter.async_update_mode()
        adapter.async_stop.assert_awaited_once()
        adapter.async_restore_originals.assert_not_awaited()

    asyncio.run(exercise())



def test_active_next_trip_is_latched_but_default_requires_fresh_supervision() -> None:
    departure = datetime(2026, 12, 22, 6, 50, tzinfo=UTC)
    trip = {"source": "manual_trip", "trip_key": "trip-1"}
    adapter = HEMSControlAdapter(
        SimpleNamespace(),
        SimpleNamespace(options={}, history=SimpleNamespace()),
    )
    adapter._last_ev_action = {
        "status": "automatic_stop",
        "trip_key": "trip-1",
        "departure_at": departure.isoformat(),
        "scheduled_current_a": 8,
        "charging_phases": 3,
        "goe_target_energy_wh": 8000.0,
    }
    schedule = adapter._stabilize_trip_schedule(
        {
            "mode": "eco",
            "priority_override": True,
            "recommended_current_a": 7,
            "phases": 1,
            "phase_mode": "0",
        },
        trip,
        departure=departure,
        target_energy_wh=8000.0,
        now=datetime(2026, 12, 21, 22, 0, tzinfo=UTC),
        current_limit_a=16,
        phase_control_available=True,
        timezone_name="UTC",
        allow_active_plan_hold=True,
        safe_current_a=7,
    )
    assert schedule["mode"] == "automatic_stop"
    assert schedule["phases"] == 3
    assert schedule["phase_mode"] == "2"
    assert schedule["current_a"] == 7

    # A previous Default state is not latched by this helper: retaining it
    # requires the separate, fresh DWO/WH supervision in the active writer.
    adapter._last_ev_action["status"] = "default_charge"
    fallback = adapter._stabilize_trip_schedule(
        {
            "mode": "automatic_stop",
            "phases": 1,
            "current_a": 6,
            "recommended_current_a": 9,
            "grid_limit_overridden": False,
        },
        trip,
        departure=departure,
        target_energy_wh=8000.0,
        now=datetime(2026, 12, 21, 22, 1, tzinfo=UTC),
        current_limit_a=16,
        phase_control_available=True,
        timezone_name="UTC",
    )
    assert fallback["mode"] == "automatic_stop"
    assert fallback["current_a"] == 6
    assert fallback["phases"] == 1

def test_active_control_pass_is_serialized() -> None:
    async def exercise() -> None:
        adapter = HEMSControlAdapter(
            SimpleNamespace(),
            SimpleNamespace(options={}, history=SimpleNamespace()),
        )
        active_calls = 0
        maximum_parallel_calls = 0

        async def apply_locked(data, now):
            nonlocal active_calls, maximum_parallel_calls
            active_calls += 1
            maximum_parallel_calls = max(maximum_parallel_calls, active_calls)
            await asyncio.sleep(0)
            active_calls -= 1
            return {"status": "active"}

        adapter._async_apply_locked = apply_locked
        now = datetime.now(UTC)
        results = await asyncio.gather(
            adapter.async_apply({}, now),
            adapter.async_apply({}, now),
            adapter.async_apply({}, now),
        )
        assert all(result["status"] == "active" for result in results)
        assert maximum_parallel_calls == 1

    asyncio.run(exercise())


def test_goe_baseline_is_restored_only_when_leaving_next_trip() -> None:
    """Steady ECO must not repeatedly rewrite the user's captured baseline."""
    adapter = HEMSControlAdapter(
        SimpleNamespace(),
        SimpleNamespace(options={}, history=SimpleNamespace()),
    )

    adapter._goe_applied_mode = "eco"
    assert not adapter._should_restore_goe_schedule_baseline("eco")
    assert not adapter._should_restore_goe_schedule_baseline("automatic_stop")

    adapter._goe_applied_mode = "automatic_stop"
    assert adapter._should_restore_goe_schedule_baseline("eco")
    assert not adapter._should_restore_goe_schedule_baseline("automatic_stop")

    # A previous restore failure remains pending even when the last control
    # cycle returned an error rather than a mode result.
    adapter._goe_applied_mode = "default_charge"
    assert not adapter._should_restore_goe_schedule_baseline("default_charge")
    assert not adapter._should_restore_goe_schedule_baseline("automatic_stop")
    assert adapter._should_restore_goe_schedule_baseline("eco")

    adapter._goe_applied_mode = None
    adapter._goe_baseline_restore_pending = True
    assert adapter._should_restore_goe_schedule_baseline("eco")


def test_goe_number_write_normalizes_before_treating_equal_state_as_noop() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        state = SimpleNamespace(
            state="6.2",
            attributes={},
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        service = AsyncMock(return_value=True)
        adapter = HEMSControlAdapter(
            SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: state)),
            SimpleNamespace(
                options={"goe_current_limit_entity": "number.goe_amp"},
                history=SimpleNamespace(),
            ),
        )
        adapter._number_limits = Mock(return_value=(6.0, 32.0, 1.0))
        adapter._call_entity_service = service

        assert await adapter._write_entity("number.goe_amp", 6.2)
        service.assert_awaited_once_with(
            "number.goe_amp",
            "number",
            6.0,
            "number",
            "set_value",
            {"entity_id": "number.goe_amp", "value": 6.0},
        )

    asyncio.run(exercise())


def test_baselines_restore_values_before_their_enabling_modes() -> None:
    async def exercise() -> None:
        roles = [
            "goe_logic_mode",
            "goe_pv_surplus",
            "goe_allow_pause",
            "goe_phase_mode",
            "goe_energy_target",
            "goe_charge_energy_limit",
            "goe_stop_time",
            "goe_current_limit",
            "fronius_discharge_limit_switch",
            "fronius_discharge_limit",
        ]
        baselines = {
            role: {
                "entity_id": f"test.{role}",
                "domain": "number" if role == "goe_charge_energy_limit" else "switch",
                "value": 0.0 if role == "goe_charge_energy_limit" else False,
                **({"unit": "Wh"} if role == "goe_charge_energy_limit" else {}),
            }
            for role in roles
        }
        writes = []
        history = SimpleNamespace(
            control_baselines=baselines,
            remove_control_baselines=lambda restored: [
                baselines.pop(role, None) for role in restored
            ],
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(
                states=SimpleNamespace(
                    get=lambda entity_id: (
                        SimpleNamespace(state="unknown", attributes={"unit_of_measurement": "Wh"})
                        if entity_id == "test.goe_charge_energy_limit"
                        else None
                    )
                )
            ),
            SimpleNamespace(options={}, history=history),
        )

        async def record_write(entity_id, value):
            writes.append(entity_id)
            return True

        adapter._write_entity = record_write
        result = await adapter.async_restore_originals()
        assert not result["failures"]
        assert writes == [
            "test.goe_energy_target",
            "test.goe_charge_energy_limit",
            "test.goe_stop_time",
            "test.goe_current_limit",
            "test.goe_phase_mode",
            "test.goe_pv_surplus",
            "test.goe_allow_pause",
            "test.goe_logic_mode",
            "test.fronius_discharge_limit",
            "test.fronius_discharge_limit_switch",
        ]
        assert not baselines

    asyncio.run(exercise())


def test_default_charge_disables_pv_surplus_restriction() -> None:
    adapter = HEMSControlAdapter(
        SimpleNamespace(),
        SimpleNamespace(options={}, history=SimpleNamespace()),
    )
    commands = adapter._default_charge_commands(
        current_entity="number.goe_amp",
        current_a=13,
        pv_surplus_entity="switch.goe_fup",
        allow_pause_entity="switch.goe_acp",
        phase_mode_entity="select.goe_psm",
        phase_mode="2",
        logic_mode_entity="select.goe_lmo",
    )
    assert commands == (
        ("number.goe_amp", 13),
        ("switch.goe_fup", False),
        ("switch.goe_acp", True),
        ("select.goe_psm", "2"),
        ("select.goe_lmo", "3"),
    )


def test_goe_energy_limit_discovers_sibling_entities_from_the_same_charger(monkeypatch) -> None:
    lmo_entry = SimpleNamespace(
        platform="goecharger_api2",
        device_id="device-a",
        config_entry_id="config-a",
    )
    dwo_entry = SimpleNamespace(
        platform="goecharger_api2",
        device_id="device-a",
        config_entry_id="config-a",
        domain="number",
        unique_id="goecharger_api2.goe_123_dwo",
        entity_id="number.custom_energy_cap",
    )
    wh_entry = SimpleNamespace(
        platform="goecharger_api2",
        device_id="device-a",
        config_entry_id="config-a",
        domain="sensor",
        unique_id="goecharger_api2.goe_123_wh",
        entity_id="sensor.goe_123_wh",
    )
    other_dwo = SimpleNamespace(
        platform="goecharger_api2",
        device_id="device-b",
        config_entry_id="config-b",
        domain="number",
        unique_id="goecharger_api2.goe_456_dwo",
        entity_id="number.goe_456_dwo",
    )

    class FakeRegistry:
        def async_get(self, entity_id):
            return lmo_entry if entity_id == "select.goe_123_lmo" else None

    monkeypatch.setattr(actuator_module.er, "async_get", lambda hass: FakeRegistry())
    monkeypatch.setattr(
        actuator_module.er,
        "async_entries_for_config_entry",
        lambda registry, config_entry_id: [dwo_entry, wh_entry, other_dwo],
    )
    adapter = HEMSControlAdapter(
        SimpleNamespace(),
        SimpleNamespace(
            options={"goe_logic_mode_entity": "select.goe_123_lmo"},
            history=SimpleNamespace(),
        ),
    )
    assert adapter._goe_energy_limit_entities() == (
        "number.custom_energy_cap",
        "sensor.goe_123_wh",
    )
    assert adapter._is_goe_energy_limit_entity("number.custom_energy_cap")


def test_goe_number_limits_reject_stale_native_capability_metadata() -> None:
    now = datetime.now(UTC)
    stale = now - timedelta(minutes=6)
    dwo_state = SimpleNamespace(
        state="unknown",
        attributes={
            "unit_of_measurement": "kWh",
            "min": 0.0,
            "max": 1000.0,
            "step": 10.0,
        },
        last_reported=stale,
        last_updated=stale,
        last_changed=stale,
    )
    adapter = HEMSControlAdapter(
        SimpleNamespace(
            states=SimpleNamespace(
                get=lambda entity_id: (
                    dwo_state if entity_id == "number.custom_dwo" else None
                )
            )
        ),
        SimpleNamespace(options={}, history=SimpleNamespace()),
    )
    adapter._goe_energy_limit_entity_id = "number.custom_dwo"
    assert adapter._number_limits("number.custom_dwo") is None


def test_goe_dwo_number_limits_normalise_kwh_step_and_wh_target() -> None:
    now = datetime.now(UTC)
    dwo_state = SimpleNamespace(
        state="unknown",
        attributes={
            "unit_of_measurement": "kWh",
            "min": 0.0,
            "max": 1000.0,
            "step": 10.0,
        },
        last_reported=now,
        last_updated=now,
        last_changed=now,
    )
    adapter = HEMSControlAdapter(
        SimpleNamespace(
            states=SimpleNamespace(
                get=lambda entity_id: dwo_state if entity_id == "number.custom_dwo" else None
            )
        ),
        SimpleNamespace(options={}, history=SimpleNamespace()),
    )
    adapter._goe_energy_limit_entity_id = "number.custom_dwo"

    assert adapter._number_limits("number.custom_dwo") == (0.0, 1000.0, 0.01)
    assert adapter._goe_energy_limit_state_value("number.custom_dwo", 7_000.0) == 7.0


def test_goe_dwo_baseline_restore_converts_captured_energy_unit() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        state = SimpleNamespace(
            state="6500",
            attributes={"unit_of_measurement": "Wh", "min": 0, "max": 1_000_000, "step": 10},
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        baselines = {
            "goe_charge_energy_limit": {
                "entity_id": "number.custom_dwo",
                "domain": "number",
                "value": 7.0,
                "unit": "kWh",
            }
        }
        history = SimpleNamespace(
            control_baselines=baselines,
            remove_control_baselines=lambda roles: [
                baselines.pop(role, None) for role in roles
            ],
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: state)),
            SimpleNamespace(options={}, history=history),
        )
        adapter._write_entity = AsyncMock(return_value=True)
        result = await adapter.async_restore_originals(
            roles={"goe_charge_energy_limit"},
            skip_default_mode_guard=True,
        )
        assert result["restored"] == ["goe_charge_energy_limit"]
        adapter._write_entity.assert_awaited_once_with("number.custom_dwo", 7000.0)

    asyncio.run(exercise())



def test_goe_default_energy_limit_is_fixed_until_session_wh_reaches_it() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        dwo_state = SimpleNamespace(
            state="unknown",
            attributes={
                "unit_of_measurement": "Wh",
                "min": 0,
                "max": 1_000_000,
                "step": 10,
            },
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        wh_state = SimpleNamespace(
            state="2500",
            attributes={"unit_of_measurement": "Wh"},
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        states = {"number.goe_dwo": dwo_state, "sensor.goe_wh": wh_state}
        baselines = {}

        def capture(role, **kwargs):
            baselines[role] = dict(kwargs)

        history = SimpleNamespace(
            control_baselines=baselines,
            control_baseline=lambda role, entity_id: (
                baselines.get(role)
                if baselines.get(role, {}).get("entity_id") == entity_id
                else None
            ),
            capture_control_baseline=capture,
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: states.get(entity_id))),
            SimpleNamespace(options={}, history=history),
        )
        adapter._goe_energy_limit_entities = Mock(
            return_value=("number.goe_dwo", "sensor.goe_wh")
        )
        adapter._write_entity = AsyncMock(return_value=True)
        schedule = {"energy_wh": 5000.0}

        first = await adapter._ensure_goe_default_energy_limit(
            schedule=schedule, now=now, trip_key="trip-1"
        )
        assert first["ok"]
        assert first["energy_limit_wh"] == 7500.0
        assert baselines["goe_charge_energy_limit"]["session_start_wh"] == 2500.0
        adapter._write_entity.assert_awaited_once_with("number.goe_dwo", 7500.0)

        second = await adapter._ensure_goe_default_energy_limit(
            schedule=schedule,
            now=now + timedelta(seconds=15),
            trip_key="trip-1",
        )
        assert second["energy_limit_wh"] == 7500.0
        adapter._write_entity.assert_awaited_once()

        wh_state.state = "7500"
        wh_state.last_reported = now + timedelta(minutes=10)
        wh_state.last_updated = wh_state.last_reported
        wh_state.last_changed = wh_state.last_reported
        third = await adapter._ensure_goe_default_energy_limit(
            schedule=schedule,
            now=now + timedelta(minutes=10),
            trip_key="trip-1",
        )
        assert third["status"] == "default_charge_target_reached"
        assert third["ok"] is True
        adapter._write_entity.assert_awaited_once()

        # A separate trip identity can authorise a new bounded session target.
        fourth = await adapter._ensure_goe_default_energy_limit(
            schedule={"energy_wh": 3000.0},
            now=now + timedelta(minutes=11),
            trip_key="trip-2",
        )
        assert fourth["ok"]
        assert fourth["energy_limit_wh"] == 10_500.0
        assert adapter._write_entity.await_count == 2

    asyncio.run(exercise())


def test_goe_default_energy_limit_requires_fresh_goe_session_wh() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        dwo_state = SimpleNamespace(
            state="10500",
            attributes={"unit_of_measurement": "Wh", "min": 0, "max": 1_000_000, "step": 10},
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        wh_state = SimpleNamespace(
            state="2500",
            attributes={"unit_of_measurement": "Wh"},
            last_reported=now - timedelta(minutes=5),
            last_updated=now - timedelta(minutes=5),
            last_changed=now - timedelta(minutes=5),
        )
        baselines = {
            "goe_charge_energy_limit": {
                "entity_id": "number.goe_dwo",
                "domain": "number",
                "value": 0.0,
                "unit": "Wh",
                "session_target_wh": 10500.0,
                "session_start_wh": 2500.0,
                "active_trip_key": "trip-1",
            }
        }
        history = SimpleNamespace(
            control_baselines=baselines,
            control_baseline=lambda role, entity_id: baselines.get(role),
            capture_control_baseline=Mock(),
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(
                states=SimpleNamespace(
                    get=lambda entity_id: {
                        "number.goe_dwo": dwo_state,
                        "sensor.goe_wh": wh_state,
                    }.get(entity_id)
                )
            ),
            SimpleNamespace(options={}, history=history),
        )
        adapter._goe_energy_limit_entities = Mock(
            return_value=("number.goe_dwo", "sensor.goe_wh")
        )
        adapter._write_entity = AsyncMock(return_value=True)

        result = await adapter._ensure_goe_default_energy_limit(
            schedule={"energy_wh": 8000.0},
            now=now,
            trip_key="trip-1",
        )
        assert result["ok"] is False
        assert "fresh WH session-energy counter" in result["reason"]
        adapter._write_entity.assert_not_awaited()

    asyncio.run(exercise())

def test_goe_default_energy_limit_respects_existing_user_ceiling() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        dwo_state = SimpleNamespace(
            state="6500",
            attributes={"unit_of_measurement": "Wh", "min": 0, "max": 1_000_000, "step": 10},
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        wh_state = SimpleNamespace(
            state="2000",
            attributes={"unit_of_measurement": "Wh"},
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        baselines = {
            "goe_charge_energy_limit": {
                "entity_id": "number.goe_dwo",
                "domain": "number",
                "value": 6500.0,
                "unit": "Wh",
            }
        }
        history = SimpleNamespace(
            control_baselines=baselines,
            control_baseline=lambda role, entity_id: baselines.get(role),
            capture_control_baseline=Mock(),
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(
                states=SimpleNamespace(
                    get=lambda entity_id: {
                        "number.goe_dwo": dwo_state,
                        "sensor.goe_wh": wh_state,
                    }.get(entity_id)
                )
            ),
            SimpleNamespace(options={}, history=history),
        )
        adapter._goe_energy_limit_entities = Mock(
            return_value=("number.goe_dwo", "sensor.goe_wh")
        )
        adapter._write_entity = AsyncMock(return_value=True)
        result = await adapter._ensure_goe_default_energy_limit(
            schedule={"energy_wh": 6000.0},
            now=now,
            trip_key="trip-1",
        )
        assert result["ok"]
        assert result["user_limit_restricts_target"]
        assert result["energy_limit_wh"] == 6500.0
        adapter._write_entity.assert_awaited_once_with("number.goe_dwo", 6500.0)

    asyncio.run(exercise())


def test_dwo_baseline_is_not_disabled_until_goe_leaves_default_mode() -> None:
    async def exercise() -> None:
        baselines = {
            "goe_charge_energy_limit": {
                "entity_id": "number.goe_dwo",
                "domain": "number",
                "value": 0.0,
                "unit": "Wh",
                "session_target_wh": 7000.0,
            },
            "goe_logic_mode": {
                "entity_id": "select.goe_lmo",
                "domain": "select",
                "value": "4",
            },
        }
        writes = []
        history = SimpleNamespace(
            control_baselines=baselines,
            remove_control_baselines=lambda roles: [
                baselines.pop(role, None) for role in roles
            ],
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(
                states=SimpleNamespace(
                    get=lambda entity_id: (
                        SimpleNamespace(
                            state="unknown",
                            attributes={"unit_of_measurement": "Wh"},
                        )
                        if entity_id == "number.goe_dwo"
                        else None
                    )
                )
            ),
            SimpleNamespace(
                options={"goe_logic_mode_entity": "select.goe_lmo"},
                history=history,
            ),
        )
        adapter._goe_applied_mode = "default_charge"

        async def record_write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = record_write
        result = await adapter.async_restore_originals()

        assert not result["failures"]
        assert writes[0] == ("select.goe_lmo", "4")
        assert writes[1] == ("number.goe_dwo", 0.0)
        assert writes[2] == ("select.goe_lmo", "4")
        assert not baselines

    asyncio.run(exercise())


def test_dwo_baseline_restore_can_be_deferred_until_next_trip_is_selected() -> None:
    async def exercise() -> None:
        baselines = {
            "goe_charge_energy_limit": {
                "entity_id": "number.goe_dwo",
                "domain": "number",
                "value": 0.0,
                "unit": "Wh",
                "session_target_wh": 7000.0,
            }
        }
        writes = []
        history = SimpleNamespace(
            control_baselines=baselines,
            remove_control_baselines=lambda roles: [
                baselines.pop(role, None) for role in roles
            ],
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(
                states=SimpleNamespace(
                    get=lambda entity_id: (
                        SimpleNamespace(
                            state="unknown",
                            attributes={"unit_of_measurement": "Wh"},
                        )
                        if entity_id == "number.goe_dwo"
                        else None
                    )
                )
            ),
            SimpleNamespace(options={}, history=history),
        )
        adapter._goe_applied_mode = "default_charge"

        async def record_write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = record_write
        result = await adapter.async_restore_originals(
            roles={"goe_charge_energy_limit"},
            skip_default_mode_guard=True,
        )
        assert result["restored"] == ["goe_charge_energy_limit"]
        assert writes == [("number.goe_dwo", 0.0)]

    asyncio.run(exercise())


def test_default_charge_waiting_statuses_are_recognised_as_owned_modes() -> None:
    adapter = HEMSControlAdapter(
        SimpleNamespace(),
        SimpleNamespace(options={}, history=SimpleNamespace()),
    )
    adapter._goe_applied_mode = "default_charge_waiting_for_energy"
    assert not adapter._should_restore_goe_schedule_baseline("default_charge")
    assert not adapter._should_restore_goe_schedule_baseline("automatic_stop")
    assert adapter._should_restore_goe_schedule_baseline("eco")


def test_goe_entity_state_matching_accepts_only_fresh_native_readback() -> None:
    """The verifier compares supported values only when the HA state is fresh."""
    now = datetime.now(UTC)
    fresh = {
        "last_reported": now,
        "last_updated": now,
        "last_changed": now,
    }
    adapter = HEMSControlAdapter(
        SimpleNamespace(),
        SimpleNamespace(options={}, history=SimpleNamespace()),
    )
    assert adapter._entity_state_matches(
        SimpleNamespace(state="12", **fresh), "number", 12
    )
    assert adapter._entity_state_matches(
        SimpleNamespace(state="5", **fresh), "select", "5"
    )
    assert adapter._entity_state_matches(
        SimpleNamespace(state="on", **fresh), "switch", True
    )
    assert not adapter._entity_state_matches(
        SimpleNamespace(state="off", **fresh), "switch", True
    )
    stale = now - timedelta(minutes=6)
    assert not adapter._entity_state_matches(
        SimpleNamespace(
            state="12",
            last_reported=stale,
            last_updated=stale,
            last_changed=stale,
        ),
        "number",
        12,
    )
    assert not adapter._entity_state_matches(
        SimpleNamespace(state="unknown", **fresh), "number", 12
    )


def test_goe_write_waits_for_entity_readback_and_unsubscribes(monkeypatch) -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        state = SimpleNamespace(
            state="6",
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        tracking = {}
        unsubscribed = []

        class FakeRegistry:
            def async_get(self, entity_id):
                return SimpleNamespace(platform="goecharger_api2")

        def track_state_change(hass, entity_ids, listener):
            tracking["listener"] = listener
            return lambda: unsubscribed.append(True)

        async def service_call(*args, **kwargs):
            def report_state() -> None:
                state.state = "12"
                state.last_reported = datetime.now(UTC)
                state.last_updated = state.last_reported
                state.last_changed = state.last_reported
                tracking["listener"](
                    SimpleNamespace(data={"new_state": state})
                )

            asyncio.get_running_loop().call_soon(report_state)

        hass = SimpleNamespace(
            states=SimpleNamespace(get=lambda entity_id: state),
            services=SimpleNamespace(async_call=AsyncMock(side_effect=service_call)),
        )
        monkeypatch.setattr(actuator_module.er, "async_get", lambda hass: FakeRegistry())
        monkeypatch.setattr(
            actuator_module, "async_track_state_change_event", track_state_change
        )
        adapter = HEMSControlAdapter(
            hass,
            SimpleNamespace(options={}, history=SimpleNamespace()),
        )

        confirmed = await adapter._call_entity_service(
            "number.goe_amp",
            "number",
            12,
            "number",
            "set_value",
            {"entity_id": "number.goe_amp", "value": 12},
        )
        assert confirmed
        assert unsubscribed == [True]

    asyncio.run(exercise())


def test_goe_write_returns_false_without_entity_readback(monkeypatch) -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        state = SimpleNamespace(
            state="6",
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        unsubscribed = []

        class FakeRegistry:
            def async_get(self, entity_id):
                return SimpleNamespace(platform="goecharger_api2")

        def track_state_change(hass, entity_ids, listener):
            return lambda: unsubscribed.append(True)

        async def service_call(*args, **kwargs):
            return None

        hass = SimpleNamespace(
            states=SimpleNamespace(get=lambda entity_id: state),
            services=SimpleNamespace(async_call=AsyncMock(side_effect=service_call)),
        )
        monkeypatch.setattr(actuator_module.er, "async_get", lambda hass: FakeRegistry())
        monkeypatch.setattr(
            actuator_module, "async_track_state_change_event", track_state_change
        )
        monkeypatch.setattr(actuator_module, "GOE_WRITE_VERIFY_TIMEOUT_SECONDS", 0.001)
        adapter = HEMSControlAdapter(
            hass,
            SimpleNamespace(options={}, history=SimpleNamespace()),
        )

        confirmed = await adapter._call_entity_service(
            "number.goe_amp",
            "number",
            12,
            "number",
            "set_value",
            {"entity_id": "number.goe_amp", "value": 12},
        )
        assert not confirmed
        assert unsubscribed == [True]

    asyncio.run(exercise())


def test_capture_baseline_refuses_to_replace_unresolved_previous_entity() -> None:
    async def exercise() -> None:
        captured = []
        existing = {
            "goe_current_limit": {
                "entity_id": "number.old_goe_amp",
                "domain": "number",
                "value": 6,
            }
        }
        history = SimpleNamespace(
            control_baselines=existing,
            control_baseline=lambda role, entity_id: None,
            capture_control_baseline=lambda *args, **kwargs: captured.append(args),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: None)),
            SimpleNamespace(options={}, history=history),
        )

        assert not await adapter._capture_baseline(
            "goe_current_limit", "number.new_goe_amp"
        )
        assert not captured
        assert existing["goe_current_limit"]["entity_id"] == "number.old_goe_amp"

    asyncio.run(exercise())


def test_unresolved_baselines_block_active_control_until_full_recovery() -> None:
    async def exercise() -> None:
        history = SimpleNamespace(control_baselines={"goe_logic_mode": {"value": "4"}})
        coordinator = SimpleNamespace(
            options={CONF_MODE: MODE_ACTIVE},
            history=history,
        )
        adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
        adapter._baseline_recovery_blocked = True
        adapter.async_stop = AsyncMock()
        adapter.async_restore_originals = AsyncMock(
            return_value={
                "restored": [],
                "failures": [{"role": "goe_logic_mode", "error": "unavailable"}],
            }
        )
        adapter._apply_goe = AsyncMock()
        adapter._apply_fronius = AsyncMock()

        result = await adapter.async_apply({}, datetime.now(UTC))

        assert result["status"] == "baseline_recovery_blocked"
        assert result["ev"]["status"] == "baseline_recovery_blocked"
        adapter.async_stop.assert_awaited_once()
        adapter._apply_goe.assert_not_awaited()
        adapter._apply_fronius.assert_not_awaited()

    asyncio.run(exercise())


def test_goe_baseline_restore_keeps_failed_roles_and_clears_successful_roles() -> None:
    async def exercise() -> None:
        baselines = {
            "goe_current_limit": {
                "entity_id": "number.goe_amp",
                "domain": "number",
                "value": 6,
            },
            "goe_logic_mode": {
                "entity_id": "select.goe_lmo",
                "domain": "select",
                "value": "4",
            },
            "invalid": {"entity_id": None, "domain": "select", "value": "4"},
            "corrupt": "not-a-baseline-object",
        }
        history = SimpleNamespace(
            control_baselines=baselines,
            remove_control_baselines=lambda roles: [
                baselines.pop(role, None) for role in roles
            ],
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(),
            SimpleNamespace(options={}, history=history),
        )
        adapter._write_entity = AsyncMock(side_effect=[True, False])
        result = await adapter.async_restore_originals()
        assert result["restored"] == ["goe_current_limit"]
        assert {item["role"] for item in result["failures"]} == {
            "goe_logic_mode",
            "invalid",
            "corrupt",
        }
        assert "goe_current_limit" not in baselines
        assert "goe_logic_mode" in baselines
        assert "invalid" in baselines
        assert adapter._baseline_recovery_blocked

    asyncio.run(exercise())


def test_goe_config_entry_is_resolved_from_all_mapped_controls(monkeypatch) -> None:
    registry_entries = {
        entity_id: SimpleNamespace(
            platform="goecharger_api2",
            device_id="goe-device",
            config_entry_id="goe-config-entry",
        )
        for entity_id in (
            "select.goe_logic",
            "switch.goe_pv",
            "switch.goe_pause",
            "select.goe_phase",
            "number.goe_energy",
            "number.goe_stop",
            "number.goe_amp",
            "binary_sensor.goe_connected",
        )
    }

    class FakeRegistry:
        def async_get(self, entity_id):
            return registry_entries.get(entity_id)

    monkeypatch.setattr(actuator_module.er, "async_get", lambda hass: FakeRegistry())
    options = {
        "goe_logic_mode_entity": "select.goe_logic",
        "goe_pv_surplus_switch_entity": "switch.goe_pv",
        "goe_charge_pause_switch_entity": "switch.goe_pause",
        "goe_phase_mode_entity": "select.goe_phase",
        "goe_energy_target_entity": "number.goe_energy",
        "goe_stop_time_entity": "number.goe_stop",
        "goe_current_limit_entity": "number.goe_amp",
        "ev_connected_entity": "binary_sensor.goe_connected",
    }
    adapter = HEMSControlAdapter(
        SimpleNamespace(),
        SimpleNamespace(options=options, history=SimpleNamespace()),
    )

    assert adapter._goe_service_config_id() == ("goe-config-entry", None)

    registry_entries["number.goe_amp"] = SimpleNamespace(
        platform="goecharger_api2",
        device_id="another-goe-device",
        config_entry_id="another-goe-entry",
    )
    config_id, error = adapter._goe_service_config_id()
    assert config_id is None
    assert "same physical charger" in error


def test_goe_pv_payload_contains_all_fresh_signed_measurements() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        async_call = AsyncMock(return_value={"success": "true"})
        hass = SimpleNamespace(
            services=SimpleNamespace(async_call=async_call),
            async_create_task=asyncio.create_task,
        )
        options = {
            "pv_power_entity": "sensor.pv_generation",
            "battery_soc_entity": "sensor.battery_soc",
            "battery_power_entity": "sensor.battery_power",
        }
        adapter = HEMSControlAdapter(
            hass,
            SimpleNamespace(options=options, history=SimpleNamespace()),
        )
        adapter._goe_config_entry_id = "goe-config-entry"
        data = {
            "grid_power_w": 1000.0,
            "grid_power_source": "signed_grid_sensor",
            "sensor_age_seconds": {
                "grid_power": 1,
                "pv_power": 1,
                "battery_power": 1,
            },
            "pv_power_w": 2400.0,
            "battery_power_w": 500.0,
        }

        adapter._schedule_pv_data(data, now)
        await adapter._pv_task

        sent = async_call.await_args.args[2]
        assert sent["configid"] == "goe-config-entry"
        assert sent["pgrid"] == 1000.0
        assert sent["ppv"] == 2400.0
        assert sent["pakku"] == -500.0
        assert sent["require_ack"] is True

    asyncio.run(exercise())


def test_goe_pv_data_is_withheld_when_battery_power_is_stale() -> None:
    coordinator = SimpleNamespace(
        options={
            "pv_power_entity": "sensor.pv_generation",
            "battery_soc_entity": "sensor.battery_soc",
            "battery_power_entity": "sensor.battery_power",
        },
        history=SimpleNamespace(),
    )
    adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
    data = {
        "pv_power_w": 1000.0,
        "battery_power_w": 400.0,
        "sensor_age_seconds": {"pv_power": 1, "battery_power": 61},
    }
    assert "battery is configured" in adapter._pv_telemetry_issue(data).lower()


def test_goe_allows_verified_standby_zero_when_battery_power_is_stale() -> None:
    coordinator = SimpleNamespace(
        options={
            "pv_power_entity": "sensor.pv_generation",
            "battery_soc_entity": "sensor.battery_soc",
            "battery_power_entity": "sensor.battery_power_helper",
            CONF_BATTERY_STANDBY_ENTITY: "binary_sensor.fronius_battery_standby",
        },
        history=SimpleNamespace(),
    )
    adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
    data = {
        "pv_power_w": 1000.0,
        "battery_power_w": 0.0,
        "battery_power_mode": "verified_standby_zero",
        "battery_standby": True,
        "battery_standby_age_seconds": 10.0,
        "sensor_age_seconds": {"pv_power": 1.0, "battery_power": 869.0},
    }

    assert adapter._pv_telemetry_issue(data) is None

    data["battery_standby_age_seconds"] = 61.0
    assert "standby signal" in adapter._pv_telemetry_issue(data).lower()


def test_goe_standby_zero_payload_sends_zero_battery_power() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        async_call = AsyncMock(return_value={"success": "true"})
        hass = SimpleNamespace(
            services=SimpleNamespace(async_call=async_call),
            async_create_task=asyncio.create_task,
        )
        options = {
            "pv_power_entity": "sensor.pv_generation",
            CONF_BATTERY_STANDBY_ENTITY: "binary_sensor.fronius_battery_standby",
        }
        adapter = HEMSControlAdapter(
            hass, SimpleNamespace(options=options, history=SimpleNamespace())
        )
        adapter._goe_config_entry_id = "goe-config-entry"
        data = {
            "grid_power_w": 1000.0,
            "grid_power_source": "signed_grid_sensor",
            "sensor_age_seconds": {"grid_power": 1.0, "pv_power": 1.0, "battery_power": 869.0},
            "pv_power_w": 2400.0,
            "battery_power_w": 0.0,
            "battery_power_mode": "verified_standby_zero",
            "battery_standby": True,
            "battery_standby_age_seconds": 10.0,
        }

        adapter._schedule_pv_data(data, now)
        await adapter._pv_task
        sent = async_call.await_args.args[2]
        assert sent["pakku"] == 0.0

    asyncio.run(exercise())


def test_goe_pv_feed_requires_and_records_explicit_acknowledgement() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        async_call = AsyncMock(
            return_value={"success": "true", "response": {"ids": {"pGrid": 1000}}}
        )
        hass = SimpleNamespace(services=SimpleNamespace(async_call=async_call))
        adapter = HEMSControlAdapter(
            hass,
            SimpleNamespace(options={}, history=SimpleNamespace()),
        )
        payload = {
            "configid": "goe-config-entry",
            "pgrid": 1000.0,
            "ppv": 2500.0,
            "pakku": -500.0,
            "require_ack": True,
        }

        await adapter._async_send_pv_data(payload, now)

        async_call.assert_awaited_once_with(
            "goecharger_api2",
            "set_pv_data",
            payload,
            blocking=True,
            return_response=True,
        )
        assert adapter._pv_data_diagnostics["status"] == "acknowledged"
        assert adapter._pv_data_diagnostics["last_acknowledged_at"]
        assert adapter._pv_data_diagnostics["last_response"] == "success"

    asyncio.run(exercise())

def test_behavior_submission_builds_serializable_forecast_form() -> None:
    """Exercise the HAR-reported transition and serialize it as Home Assistant does."""
    async def exercise_flow() -> None:
        flow = HEMSOptionsFlow()
        flow.flow_id = "test-flow"
        flow.handler = "test-entry"
        flow.context = {}
        flow.hass = SimpleNamespace(
            config=SimpleNamespace(latitude=47.1234, longitude=9.8765)
        )
        flow._options = {
            "auto_discover_entities": False,
            "grid_import_power_entity": "sensor.grid_import",
            "grid_export_power_entity": "sensor.grid_export",
            "pv_power_entity": "sensor.pv_power",
            "pv_energy_total_entity": "sensor.pv_energy",
            "battery_soc_entity": "sensor.battery_soc",
            "battery_power_entity": "sensor.battery_power",
            "ev_soc_entity": "sensor.ev_soc",
            "ev_charging_power_entity": "sensor.ev_power",
        }

        behavior_form = await flow.async_step_behavior()
        submitted_values = {
            "grid_import_power_sign": "positive_import",
            "grid_export_power_sign": "positive_flow",
            "battery_power_sign": "positive_charging",
            "ev_charging_power_sign": "positive_consumption",
            "house_load_includes_ev_charger": True,
            "power_sensor_max_age_seconds": 120,
            "battery_power_max_age_seconds": 900,
            "soc_sensor_max_age_seconds": 86400,
            "forecast_sensor_max_age_seconds": 21600,
            "max_power_sanity_kw": 100,
            "mode": "monitor",
        }

        # Home Assistant validates the POST body against the current step schema
        # before invoking async_step_behavior; model that validation explicitly.
        validated_values = behavior_form["data_schema"](submitted_values)
        forecast_form = await flow.async_step_behavior(validated_values)

        assert forecast_form["type"] is FlowResultType.FORM
        assert forecast_form["step_id"] == "forecast"

        # This is the same serializer used by Home Assistant's flow HTTP view.
        serialized_fields = probatio.to_field_list(
            forecast_form["data_schema"],
            custom_serializer=cv.custom_serializer,
        )
        encoded = json.dumps(serialized_fields)
        assert "latitude" in encoded
        assert "longitude" in encoded
        assert "austrian_state" in encoded
        assert "special_day_calendar_entity" in encoded

    asyncio.run(exercise_flow())


def test_final_options_submission_returns_create_entry_data() -> None:
    """Exercise the last form submit and ensure HA receives normalized options."""
    async def submit_options() -> None:
        flow = HEMSOptionsFlow()
        flow.flow_id = "test-flow"
        flow.handler = "test-entry"
        flow.context = {}
        economics_form = await flow.async_step_forecast(user_input={})
        assert economics_form["type"] is FlowResultType.FORM
        assert economics_form["step_id"] == "economics"
        control_form = await flow.async_step_economics(user_input={})
        assert control_form["type"] is FlowResultType.FORM
        assert control_form["step_id"] == "control"
        result = await flow.async_step_control(user_input={})

        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert "title" not in result
        assert result["data"]["mode"] == "monitor"
        assert result["data"]["power_sensor_max_age_seconds"] == 120
        assert result["data"]["house_load_includes_ev_charger"] is False
        assert result["data"]["shadow_economics_enabled"] is False
        assert result["data"]["battery_capacity_kwh"] == 0.0
        assert result["data"]["battery_wear_cost_eur_kwh"] == 0.05
        assert CONF_AUTOMATIC_CONTROL_ENABLED not in result["data"]
        assert "ev_solar_overflow_enabled" not in result["data"]

    asyncio.run(submit_options())


def test_behavior_form_only_shows_relevant_grid_and_optional_sensor_settings() -> None:
    """Prevent duplicate grid signs and hide corrections without matching sensors."""
    async def build_form(options: dict[str, object]) -> set[str]:
        flow = HEMSOptionsFlow()
        flow.flow_id = "test-flow"
        flow.handler = "test-entry"
        flow.context = {}
        flow._options = options
        result = await flow.async_step_behavior()
        return {
            getattr(key, "schema", key)
            for key in result["data_schema"].schema
        }

    async def verify_forms() -> None:
        separate = await build_form(
            {
                "grid_import_power_entity": "sensor.grid_import",
                "grid_export_power_entity": "sensor.grid_export",
            }
        )
        assert "grid_import_power_sign" in separate
        assert "grid_export_power_sign" in separate
        assert "grid_power_sign" not in separate
        assert "battery_power_sign" not in separate
        assert "battery_power_max_age_seconds" not in separate
        assert "ev_charging_power_sign" not in separate

        legacy = await build_form({"grid_power_entity": "sensor.grid"})
        assert "grid_power_sign" in legacy
        assert "grid_import_power_sign" not in legacy
        assert "grid_export_power_sign" not in legacy

        optional_sensors = await build_form(
            {
                "battery_power_entity": "sensor.battery_power",
                "ev_charging_power_entity": "sensor.ev_power",
            }
        )
        assert "battery_power_sign" in optional_sensors
        assert "battery_power_max_age_seconds" in optional_sensors
        assert "house_load_include_battery_flow" not in optional_sensors
        assert "ev_charging_power_sign" in optional_sensors
        assert "house_load_includes_ev_charger" in optional_sensors

    asyncio.run(verify_forms())


def test_sensor_inventory_is_lean_and_keeps_primary_outputs() -> None:
    """Expose useful measurements and consolidate intermediate diagnostics."""
    keys = {description.key for description in SENSORS}
    assert len(SENSORS) <= 28
    assert {
        "grid_import_power_w",
        "grid_export_power_w",
        "pv_power_w",
        "house_load_power_w",
        "battery_soc_pct",
        "battery_power_w",
        "ev_trip_plan_status",
        "ev_charging_power_w",
        "pv_model_forecast_today_kwh",
        "pv_model_forecast_tomorrow_kwh",
        "pv_forecast_status",
        "current_quarter_import_kw",
        "projected_quarter_import_kw",
        "monthly_peak_import_kw",
        "learned_house_load_next_hour_w",
        "learned_total_house_load_next_72h_kwh",
        "learned_total_house_load_next_7d_kwh",
        "learning_status",
        "data_quality_status",
    } <= keys
    assert keys.isdisjoint(RETIRED_SENSOR_KEYS)
    assert "battery_charge_power_w" in RETIRED_SENSOR_KEYS
    assert "shadow_energy_cost_baseline_eur" in RETIRED_SENSOR_KEYS


def test_optional_sensors_are_registered_only_for_configured_sources() -> None:
    coordinator = SimpleNamespace(data={"entity_map": {}}, options={})
    keys = {
        description.key
        for description in _active_sensor_descriptions(coordinator)
    }
    assert "battery_soc_pct" not in keys
    assert "battery_power_w" not in keys
    assert "ev_soc_pct" not in keys
    assert "ev_charging_power_w" not in keys
    assert "pv_energy_total_kwh" not in keys
    assert "pv_forecast_today_kwh" not in keys
    assert "house_base_load_power_w" not in keys
    assert "shadow_energy_plan_status" not in keys

    coordinator.data["entity_map"] = {
        "battery_soc": "sensor.battery_soc",
        "battery_power": "sensor.battery_power",
        "ev_charging_power": "sensor.ev_power",
        "pv_energy_total": "sensor.pv_energy",
        "pv_forecast_today": "sensor.pv_today",
    }
    coordinator.options = {
        "house_load_includes_ev_charger": True,
        "shadow_economics_enabled": True,
    }
    keys = {
        description.key
        for description in _active_sensor_descriptions(coordinator)
    }
    assert {
        "battery_soc_pct",
        "battery_power_w",
        "ev_charging_power_w",
        "pv_energy_total_kwh",
        "pv_forecast_today_kwh",
        "house_base_load_power_w",
        "shadow_energy_plan_status",
        "shadow_energy_cost_savings_eur",
    } <= keys


def test_sensor_cleanup_removes_only_retired_or_unconfigured_hems_entities(
    monkeypatch,
) -> None:
    from custom_components.home_energy_manager import sensor as sensor_module

    removed: list[str] = []

    class FakeRegistry:
        def async_remove(self, entity_id: str) -> None:
            removed.append(entity_id)

    entries = [
        SimpleNamespace(
            domain="sensor",
            unique_id="entry123_battery_charge_power_w",
            entity_id="sensor.hems_battery_charge_power",
        ),
        SimpleNamespace(
            domain="sensor",
            unique_id="entry123_ev_soc_pct",
            entity_id="sensor.hems_ev_soc",
        ),
        SimpleNamespace(
            domain="sensor",
            unique_id="entry123_grid_power_w",
            entity_id="sensor.hems_grid_power",
        ),
        SimpleNamespace(
            domain="binary_sensor",
            unique_id="entry123_old_binary",
            entity_id="binary_sensor.hems_old",
        ),
    ]
    registry = FakeRegistry()
    monkeypatch.setattr(sensor_module.er, "async_get", lambda hass: registry)
    monkeypatch.setattr(
        sensor_module.er,
        "async_entries_for_config_entry",
        lambda current_registry, entry_id: entries,
    )
    coordinator = SimpleNamespace(data={"entity_map": {}}, options={})
    entry = SimpleNamespace(entry_id="entry123")

    count = _cleanup_unneeded_sensor_entities(object(), entry, coordinator)

    assert count == 2
    assert removed == [
        "sensor.hems_battery_charge_power",
        "sensor.hems_ev_soc",
    ]



def test_manual_trip_target_is_distance_energy_and_ignores_legacy_soc() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        plan = {
            "departure_at": (now + timedelta(hours=4)).isoformat(),
            "distance_km": 100.0,
            "target_soc_pct": 82.0,
        }
        history = SimpleNamespace(
            trip_plan=plan,
            set_trip_plan=lambda value: setattr(history, "trip_plan", dict(value)),
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(),
            SimpleNamespace(
                options={
                    "ev_consumption_kwh_per_100km": 20.0,
                    "ev_charging_efficiency_pct": 90.0,
                    "ev_target_soc_buffer_pct": 5.0,
                },
                history=history,
            ),
        )

        first = await adapter._departure_target(now)
        second = await adapter._departure_target(now + timedelta(minutes=10))

        assert first["required_energy_wh"] == 23_334
        assert second["required_energy_wh"] == first["required_energy_wh"]
        assert "target_soc_pct" not in first
        assert history.trip_plan["target_soc_pct"] == 82.0  # legacy value is ignored
        history.async_save.assert_not_awaited()

    asyncio.run(exercise())


def test_manual_trip_energy_uses_configured_consumption_without_battery_capacity() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        plan = {
            "departure_at": (now + timedelta(hours=4)).isoformat(),
            "distance_km": 100.0,
        }
        history = SimpleNamespace(
            trip_plan=plan,
            set_trip_plan=lambda value: setattr(history, "trip_plan", dict(value)),
            async_save=AsyncMock(),
        )
        adapter = HEMSControlAdapter(
            SimpleNamespace(),
            SimpleNamespace(
                options={
                    "ev_consumption_kwh_per_100km": 20.0,
                    "ev_charging_efficiency_pct": 90.0,
                    "ev_target_soc_buffer_pct": 5.0,
                },
                history=history,
            ),
        )

        result = await adapter._departure_target(now)

        assert result["required_energy_wh"] == 23_334
        assert result["source"] == "manual_trip"
        assert "target_soc_pct" not in result
        history.async_save.assert_not_awaited()

    asyncio.run(exercise())

def test_ev_control_summary_distinguishes_supervised_default_and_blocked_fallback() -> None:
    assert _ev_control_summary(
        {"status": "default_charge", "deadline_feasible": False}
    ) == "Sofortladen aktiv – Ziel gefährdet, DWO begrenzt"
    assert _ev_control_summary(
        {"status": "eco", "default_fallback_blocked": True}
    ) == "Sofortladen gesperrt – Sicherheitsvoraussetzung fehlt"


def test_trip_plan_button_enables_after_form_and_live_prerequisites_are_ready() -> None:
    now = datetime.now(UTC)
    history = SimpleNamespace(
        trip_draft={
            "departure_at": (now + timedelta(days=1)).isoformat(),
            "distance_km": 100.0,
            "date_confirmed": True,
            "time_confirmed": True,
            "distance_confirmed": True,
            "submitted": False,
        }
    )
    coordinator = SimpleNamespace(
        last_update_success=False,
        history=history,
        options={
            "ev_consumption_kwh_per_100km": 20.0,
        },
        data={
        },
    )
    button = object.__new__(HEMSPlanTripButton)
    button.coordinator = coordinator

    assert HEMSPlanTripButton.available.fget(button) is True

    history.trip_draft["time_confirmed"] = False
    assert HEMSPlanTripButton.available.fget(button) is False


def _global_dispatch_adapter(now: datetime):
    states = {
        "switch.fronius_grid_charging": SimpleNamespace(
            state="off",
            last_reported=now,
            last_updated=now,
            last_changed=now,
        ),
        "switch.fronius_charge_limit": SimpleNamespace(state="on"),
        "switch.fronius_discharge_limit": SimpleNamespace(state="on"),
        "number.fronius_charge_limit": SimpleNamespace(state="100", attributes={}),
        "number.fronius_discharge_limit": SimpleNamespace(state="100", attributes={}),
    }
    hass = SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: states.get(entity_id)))
    coordinator = SimpleNamespace(
        history=SimpleNamespace(control_baselines={}),
        options={
            "global_optimizer_enabled": True,
            "battery_protect_soc_pct": 55.0,
            "battery_capacity_kwh": 10.0,
            "battery_max_charge_kw": 4.0,
            "battery_max_discharge_kw": 4.0,
            "battery_reserve_soc_pct": 20.0,
            "grid_limit_kw": 10.0,
            "safety_margin_pct": 10.0,
            "fronius_charge_limit_entity": "number.fronius_charge_limit",
            "fronius_charge_limit_switch_entity": "switch.fronius_charge_limit",
            "fronius_discharge_limit_entity": "number.fronius_discharge_limit",
            "fronius_discharge_limit_switch_entity": "switch.fronius_discharge_limit",
            "fronius_grid_charging_switch_entity": "switch.fronius_grid_charging",
        },
    )
    adapter = HEMSControlAdapter(hass, coordinator)
    adapter._fronius_global_entities_ready = lambda _now: (True, None, 10_000.0)
    adapter._capture_baseline = AsyncMock(return_value=True)
    adapter.async_restore_originals = AsyncMock(
        return_value={"restored": [], "failures": []}
    )
    return adapter


def test_global_optimizer_does_not_override_manual_trip_shortfall_for_peak_support() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        adapter = _global_dispatch_adapter(now)
        adapter._write_entity = AsyncMock(return_value=True)
        captured = {}

        def decide(**kwargs):
            captured.update(kwargs)
            return {
                "status": "ev_priority",
                "action": "native_ev_priority",
                "reason": "Manual trip energy takes priority.",
            }

        base_load_profile = [{"datetime": "base", "watts": 900.0}]
        total_load_profile = [{"datetime": "total", "watts": 4500.0}]
        data = {
            "sensor_age_seconds": {
                "battery_soc": 30,
                "battery_power": 10,
            },
            "battery_soc_pct": 80.0,
            "battery_power_w": 0.0,
            "load_forecast_sample_age_seconds": 60,
            "pv_forecast_age_seconds": 60,
            "projected_quarter_import_kw": 9.8,
            "quarter_import_status": "ready",
            "pv_forecast_profile_24h": [],
            "learning_load_profile_24h": base_load_profile,
            "learning_total_load_profile_24h": total_load_profile,
        }
        with patch.object(actuator_module, "recommend_global_dispatch", side_effect=decide):
            result = await adapter._apply_global_battery_dispatch(
                data,
                now,
                ev_control={
                    "source": "manual_trip",
                    "priority_override": True,
                    "grid_limit_overridden": False,
                    "charge_energy_shortfall_wh": 2500.0,
                },
            )

        assert result["action"] == "native_ev_priority"
        assert result["managed"] is False
        assert result["optimizer_authoritative"] is True
        assert captured["ev_priority"] is True
        assert captured["load_profile"] is total_load_profile
        adapter._write_entity.assert_not_awaited()

    asyncio.run(exercise())


def test_stale_ev_connection_fails_closed_for_low_reserva() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        adapter = _global_dispatch_adapter(now)
        adapter.coordinator.options["ev_connected_entity"] = "binary_sensor.goe_connected"
        stale = now - timedelta(minutes=10)
        state = SimpleNamespace(
            state="off",
            last_reported=stale,
            last_updated=stale,
            last_changed=stale,
        )
        original_get = adapter.hass.states.get
        adapter.hass.states.get = lambda entity_id: (
            state
            if entity_id == "binary_sensor.goe_connected"
            else original_get(entity_id)
        )
        adapter._write_entity = AsyncMock(return_value=True)
        captured = {}

        def decide(**kwargs):
            captured.update(kwargs)
            return {
                "status": "ready",
                "action": "native_self_consumption",
                "reason": "No forced dispatch was otherwise required.",
            }

        data = {
            "sensor_age_seconds": {
                "battery_soc": 30,
                "battery_power": 10,
            },
            "battery_soc_pct": 40.0,
            "battery_power_w": 0.0,
            "load_forecast_sample_age_seconds": 60,
            "pv_forecast_age_seconds": 60,
            "projected_quarter_import_kw": 2.0,
            "quarter_import_status": "ready",
            "pv_forecast_profile_24h": [],
            "learning_load_profile_24h": [],
            "learning_total_load_profile_24h": [],
        }
        with patch.object(actuator_module, "recommend_global_dispatch", side_effect=decide):
            result = await adapter._apply_global_battery_dispatch(
                data, now, ev_control=None
            )

        assert captured["ev_connected"] is None
        assert captured["house_base_load_power_w"] is None
        assert result["status"] == "active"
        assert result["action"] == "protect_battery"
        assert result["protected_house_load_kw"] == 0.0
        assert "possibly connected" in result["reason"]
        assert adapter._write_entity.await_args_list == [
            call("switch.fronius_charge_limit", False),
            call("switch.fronius_discharge_limit", False),
            call("number.fronius_charge_limit", 40),
            call("number.fronius_discharge_limit", 0),
            call("switch.fronius_charge_limit", True),
            call("switch.fronius_discharge_limit", True),
        ]

    asyncio.run(exercise())


def test_live_house_base_load_subtracts_fresh_goe_power_when_ev_connected() -> None:
    coordinator = SimpleNamespace(history=SimpleNamespace(), options={})
    adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
    adapter._pv_telemetry_issue = lambda _data: None
    data = {
        "grid_power_source": "separate_import_export_sensors",
        "house_load_power_w": 2200.0,
        "ev_charging_power_w": 1700.0,
        "sensor_age_seconds": {
            "grid_import_power": 5,
            "grid_export_power": 5,
            "ev_charging_power": 10,
        },
    }

    assert adapter._fresh_house_base_load_power_w(
        data, ev_connected=True
    ) == 500.0
    assert adapter._fresh_house_base_load_power_w(
        data, ev_connected=False
    ) == 2200.0


def test_live_house_base_load_fails_closed_when_goe_power_is_stale() -> None:
    coordinator = SimpleNamespace(history=SimpleNamespace(), options={})
    adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
    adapter._pv_telemetry_issue = lambda _data: None
    data = {
        "grid_power_source": "separate_import_export_sensors",
        "house_load_power_w": 2200.0,
        "ev_charging_power_w": 1700.0,
        "sensor_age_seconds": {
            "grid_import_power": 5,
            "grid_export_power": 5,
            "ev_charging_power": 61,
        },
    }

    assert adapter._fresh_house_base_load_power_w(
        data, ev_connected=True
    ) is None


def test_global_pv_charge_writes_valid_fronius_pair_before_enabling_limits() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        adapter = _global_dispatch_adapter(now)
        writes = []

        async def write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = write
        decision = {
            "status": "ready",
            "action": "force_pv_charge",
            "requested_power_kw": 2.0,
            "limit_pct": -20,
        }
        data = {
            "sensor_age_seconds": {
                "battery_soc": 30,
                "battery_power": 10,
            },
            "battery_soc_pct": 40.0,
            "battery_power_w": 0.0,
            "load_forecast_sample_age_seconds": 60,
            "pv_forecast_age_seconds": 60,
            "projected_quarter_import_kw": 0.0,
            "quarter_import_status": "ready",
            "pv_forecast_profile_24h": [],
            "learning_total_load_profile_24h": [],
        }
        with patch.object(actuator_module, "recommend_global_dispatch", return_value=decision):
            result = await adapter._apply_global_battery_dispatch(data, now, ev_control=None)

        assert result["status"] == "active"
        assert result["fronius_action"] == "force_pv_charge"
        assert writes == [
            ("switch.fronius_charge_limit", False),
            ("switch.fronius_discharge_limit", False),
            ("number.fronius_charge_limit", 40),
            ("number.fronius_discharge_limit", -20),
            ("switch.fronius_charge_limit", True),
            ("switch.fronius_discharge_limit", True),
        ]

    asyncio.run(exercise())


def test_global_battery_protection_caps_discharge_to_household_base_load() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        adapter = _global_dispatch_adapter(now)
        writes = []

        async def write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = write
        decision = {
            "status": "ready",
            "action": "protect_battery",
            "protected_house_load_kw": 1.0,
        }
        data = {
            "sensor_age_seconds": {
                "battery_soc": 30,
                "battery_power": 10,
            },
            "battery_soc_pct": 40.0,
            "battery_power_w": 0.0,
            "house_base_load_power_w": 800.0,
            "load_forecast_sample_age_seconds": 60,
            "pv_forecast_age_seconds": 60,
            "projected_quarter_import_kw": 0.0,
            "quarter_import_status": "ready",
            "pv_forecast_profile_24h": [],
            "learning_total_load_profile_24h": [],
        }
        with patch.object(actuator_module, "recommend_global_dispatch", return_value=decision):
            result = await adapter._apply_global_battery_dispatch(data, now, ev_control=None)

        assert result["status"] == "active"
        assert result["fronius_action"] == "protect_battery"
        assert result["protected_house_load_kw"] == 1.0
        assert writes == [
            ("switch.fronius_charge_limit", False),
            ("switch.fronius_discharge_limit", False),
            ("number.fronius_charge_limit", 40),
            ("number.fronius_discharge_limit", 10),
            ("switch.fronius_charge_limit", True),
            ("switch.fronius_discharge_limit", True),
        ]

    asyncio.run(exercise())


def test_global_peak_discharge_uses_positive_discharge_cap_and_negative_charge_floor() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        adapter = _global_dispatch_adapter(now)
        writes = []

        async def write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = write
        decision = {
            "status": "ready",
            "action": "force_discharge",
            "requested_power_kw": 2.01,
            "limit_pct": -21,
        }
        data = {
            "sensor_age_seconds": {
                "battery_soc": 30,
                "battery_power": 10,
            },
            "battery_soc_pct": 80.0,
            "battery_power_w": 0.0,
            "load_forecast_sample_age_seconds": 60,
            "pv_forecast_age_seconds": 60,
            "projected_quarter_import_kw": 9.8,
            "quarter_import_status": "ready",
            "pv_forecast_profile_24h": [],
            "learning_total_load_profile_24h": [],
        }
        with patch.object(actuator_module, "recommend_global_dispatch", return_value=decision):
            result = await adapter._apply_global_battery_dispatch(data, now, ev_control=None)

        assert result["status"] == "active"
        assert result["fronius_action"] == "force_discharge"
        assert writes == [
            ("switch.fronius_charge_limit", False),
            ("switch.fronius_discharge_limit", False),
            ("number.fronius_discharge_limit", 40),
            ("number.fronius_charge_limit", -21),
            ("switch.fronius_charge_limit", True),
            ("switch.fronius_discharge_limit", True),
        ]

    asyncio.run(exercise())


def test_global_fronius_restore_disables_both_limits_before_restoring_values() -> None:
    async def exercise() -> None:
        baselines = {
            "fronius_charge_limit": {
                "entity_id": "number.fronius_charge_limit",
                "domain": "number",
                "value": 40.0,
            },
            "fronius_charge_limit_switch": {
                "entity_id": "switch.fronius_charge_limit",
                "domain": "switch",
                "value": True,
            },
            "fronius_discharge_limit": {
                "entity_id": "number.fronius_discharge_limit",
                "domain": "number",
                "value": 100.0,
            },
            "fronius_discharge_limit_switch": {
                "entity_id": "switch.fronius_discharge_limit",
                "domain": "switch",
                "value": True,
            },
        }

        class History:
            control_baselines = baselines

            def remove_control_baselines(self, roles):
                for role in roles:
                    self.control_baselines.pop(role, None)

            async def async_save(self, force=False):
                return None

        coordinator = SimpleNamespace(
            history=History(),
            options={
                "fronius_charge_limit_entity": "number.fronius_charge_limit",
                "fronius_charge_limit_switch_entity": "switch.fronius_charge_limit",
                "fronius_discharge_limit_entity": "number.fronius_discharge_limit",
                "fronius_discharge_limit_switch_entity": "switch.fronius_discharge_limit",
            },
        )
        adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
        writes = []

        async def write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = write
        result = await adapter.async_restore_originals(
            roles={
                "fronius_charge_limit",
                "fronius_charge_limit_switch",
                "fronius_discharge_limit",
                "fronius_discharge_limit_switch",
            }
        )

        assert result["failures"] == []
        assert result["restored"] == [
            "fronius_charge_limit",
            "fronius_charge_limit_switch",
            "fronius_discharge_limit",
            "fronius_discharge_limit_switch",
        ]
        assert writes == [
            ("switch.fronius_charge_limit", False),
            ("switch.fronius_discharge_limit", False),
            ("number.fronius_charge_limit", 40.0),
            ("switch.fronius_charge_limit", True),
            ("number.fronius_discharge_limit", 100.0),
            ("switch.fronius_discharge_limit", True),
        ]
        assert adapter.history.control_baselines == {}

    asyncio.run(exercise())


def test_manual_trip_priority_releases_fronius_battery_above_protection_reserve() -> None:
    async def exercise() -> None:
        coordinator = SimpleNamespace(
            options={
                "fronius_discharge_limit_entity": "number.fronius_discharge_limit",
                "fronius_discharge_limit_switch_entity": "switch.fronius_discharge_limit",
                "battery_reserve_soc_pct": 20.0,
                "battery_protect_soc_pct": 55.0,
            },
            history=SimpleNamespace(),
        )
        adapter = HEMSControlAdapter(SimpleNamespace(), coordinator)
        adapter._fronius_watchdog_ready = lambda: True
        adapter._capture_baseline = AsyncMock(return_value=True)
        writes = []

        async def write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = write
        result = await adapter._apply_fronius(
            {
                "sensor_age_seconds": {"battery_soc": 10},
                "battery_soc_pct": 72.0,
            },
            datetime.now(UTC),
            ev_control={
                "source": "manual_trip",
                "status": "default_charge",
                "priority_override": True,
                "grid_limit_overridden": True,
            },
        )

        assert result["status"] == "trip_priority_support"
        assert result["limit_pct"] == 100
        assert result["protect_soc_pct"] == 55.0
        assert writes == [
            ("number.fronius_discharge_limit", 100),
            ("switch.fronius_discharge_limit", True),
        ]

    asyncio.run(exercise())


def test_trip_plan_button_reports_missing_vehicle_configuration() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        history = SimpleNamespace(
            trip_draft={
                "departure_at": (now + timedelta(days=1)).isoformat(),
                "distance_km": 100.0,
                "date_confirmed": True,
                "time_confirmed": True,
                "distance_confirmed": True,
                "submitted": False,
            }
        )
        button = object.__new__(HEMSPlanTripButton)
        button.coordinator = SimpleNamespace(
            history=history,
            options={},
            data={},
        )

        try:
            await HEMSPlanTripButton.async_press(button)
        except HomeAssistantError as err:
            assert "consumption estimate" in str(err).lower()
        else:
            raise AssertionError("Missing vehicle configuration must be reported.")

    asyncio.run(exercise())


def test_trip_plan_button_reports_incomplete_draft_when_pressed() -> None:
    async def exercise() -> None:
        button = object.__new__(HEMSPlanTripButton)
        button.coordinator = SimpleNamespace(
            history=SimpleNamespace(trip_draft={}),
        )
        try:
            await HEMSPlanTripButton.async_press(button)
        except HomeAssistantError as err:
            message = str(err).lower()
            assert "id.4 departure" in message
            assert "trip distance" in message
        else:
            raise AssertionError("Incomplete trip input must be reported.")

    asyncio.run(exercise())


def test_rediscover_button_reloads_entry_to_rebuild_optional_entities() -> None:
    async def exercise() -> None:
        config_entries = SimpleNamespace(async_reload=AsyncMock(return_value=True))
        button = SimpleNamespace(
            hass=SimpleNamespace(config_entries=config_entries),
            _entry=SimpleNamespace(entry_id="entry123"),
        )

        await HEMSRediscoverButton.async_press(button)

        config_entries.async_reload.assert_awaited_once_with("entry123")

    asyncio.run(exercise())


def test_forecast_refresh_is_scheduled_without_waiting_for_provider() -> None:
    """The 15-second metering loop only schedules one background provider task."""
    async def exercise() -> None:
        coordinator = HEMSCoordinator.__new__(HEMSCoordinator)
        coordinator.hass = SimpleNamespace(async_create_task=asyncio.create_task)
        coordinator._pv_forecast_task = None
        coordinator._pv_forecast_generation = 0
        coordinator._holiday_calendar_task = None
        coordinator._holiday_calendar_generation = 0
        coordinator._last_pv_forecast_poll = 0.0
        coordinator.history = SimpleNamespace(async_save=AsyncMock())
        coordinator._async_refresh_pv_forecast = AsyncMock()
        now = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)

        coordinator._schedule_pv_forecast_refresh(now, "UTC")
        first_task = coordinator._pv_forecast_task
        assert first_task is not None
        coordinator._schedule_pv_forecast_refresh(
            now + timedelta(seconds=15), "UTC"
        )
        assert coordinator._pv_forecast_task is first_task

        await first_task
        await coordinator.async_shutdown()

    asyncio.run(exercise())


def test_special_day_calendar_refresh_is_scheduled_off_the_metering_path() -> None:
    async def exercise() -> None:
        coordinator = HEMSCoordinator.__new__(HEMSCoordinator)
        coordinator.hass = SimpleNamespace(async_create_task=asyncio.create_task)
        coordinator.options = {
            "special_day_calendar_entity": "calendar.school_holidays"
        }
        coordinator._holiday_calendar_task = None
        coordinator._holiday_calendar_generation = 3
        coordinator._last_holiday_calendar_poll = 0.0
        coordinator._holiday_calendar_status = "not_configured"
        coordinator._holiday_calendar_days_off = {}
        coordinator._async_refresh_special_day_calendar = AsyncMock()
        now = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)

        coordinator._schedule_special_day_calendar_refresh(now, "Europe/Vienna")
        first_task = coordinator._holiday_calendar_task
        assert first_task is not None
        coordinator._schedule_special_day_calendar_refresh(
            now + timedelta(seconds=15), "Europe/Vienna"
        )
        assert coordinator._holiday_calendar_task is first_task

        await first_task
        coordinator._async_refresh_special_day_calendar.assert_awaited_once_with(
            "calendar.school_holidays", now, "Europe/Vienna", 3
        )

    asyncio.run(exercise())


def test_economics_form_exposes_only_configurable_assumptions() -> None:
    """The economic planner is opt-in and its key assumptions are editable."""
    async def exercise() -> None:
        flow = HEMSOptionsFlow()
        flow.flow_id = "test-flow"
        flow.handler = "test-entry"
        flow.context = {}
        flow._options = {}
        result = await flow.async_step_economics()
        assert result["type"] is FlowResultType.FORM
        fields = {
            getattr(key, "schema", key)
            for key in result["data_schema"].schema
        }
        assert {
            "shadow_economics_enabled",
            "import_energy_price_eur_kwh",
            "export_compensation_eur_kwh",
            "variable_grid_fee_eur_kwh",
            "battery_capacity_kwh",
            "battery_max_charge_kw",
            "battery_max_discharge_kw",
            "battery_reserve_soc_pct",
            "battery_round_trip_efficiency_pct",
            "battery_wear_cost_eur_kwh",
        } <= fields

    asyncio.run(exercise())


def test_global_optimizer_toggle_is_configured_on_device_control_page() -> None:
    async def exercise() -> None:
        flow = HEMSOptionsFlow()
        flow.flow_id = "test-flow"
        flow.handler = "test-entry"
        flow.context = {}
        flow._options = {}

        economics = await flow.async_step_economics()
        economics_fields = {
            getattr(key, "schema", key)
            for key in economics["data_schema"].schema
        }
        control = await flow.async_step_control()
        control_fields = {
            getattr(key, "schema", key)
            for key in control["data_schema"].schema
        }

        assert "global_optimizer_enabled" not in economics_fields
        assert "global_optimizer_enabled" in control_fields
        assert "ev_baseline_soc_pct" in control_fields

    asyncio.run(exercise())


def test_shadow_economics_options_are_normalized_and_opt_in() -> None:
    options = normalise_options(
        {
            "shadow_economics_enabled": "true",
            "import_energy_price_eur_kwh": "0.287",
            "export_compensation_eur_kwh": 0.081,
            "variable_grid_fee_eur_kwh": 0.15,
            "battery_capacity_kwh": 12.8,
            "battery_max_charge_kw": 6,
            "battery_max_discharge_kw": 5,
            "battery_reserve_soc_pct": 1000,
            "battery_round_trip_efficiency_pct": 110,
            "battery_wear_cost_eur_kwh": 0.08,
        }
    )
    assert options["shadow_economics_enabled"] is True
    assert options["import_energy_price_eur_kwh"] == 0.287
    assert options["export_compensation_eur_kwh"] == 0.081
    assert options["battery_capacity_kwh"] == 12.8
    assert options["battery_reserve_soc_pct"] == 80
    assert options["battery_round_trip_efficiency_pct"] == 100


def test_dispatch_load_freshness_uses_total_household_load_when_ev_is_subtracted() -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    samples = [
        {
            "timestamp": (now - timedelta(minutes=10)).isoformat(),
            "house_load_w": 900,
        }
    ]
    assert (
        _latest_total_load_sample_age_seconds(
            samples, now=now, house_load_includes_ev=True
        )
        is None
    )
    assert _latest_total_load_sample_age_seconds(
        samples, now=now, house_load_includes_ev=False
    ) == 600


def test_system_overview_version_matches_integration_release() -> None:
    """Keep the operator-facing architecture document aligned with the package."""
    overview = (Path(__file__).parents[1] / "docs" / "SYSTEM_OVERVIEW.md").read_text()
    assert f"**Version:** {VERSION}" in overview
    for model_label in (
        "PV-Prognose",
        "PV-Verifikation",
        "Haushaltslastlernen",
        "Kalenderfeatures",
        "Mobilitätslernen",
        "Netzspitzenabschätzung",
        "Economic Dispatch",
        "Global Optimizer",
        "EV-Fahrtplanung",
    ):
        assert model_label in overview


def test_ev_baseline_soc_target_is_normalized_and_defaults_to_forty_percent() -> None:
    assert normalise_options({})["ev_baseline_soc_pct"] == 40.0
    assert normalise_options({"ev_baseline_soc_pct": 12})["ev_baseline_soc_pct"] == 20.0
    assert normalise_options({"ev_baseline_soc_pct": 95})["ev_baseline_soc_pct"] == 80.0



def test_fronius_managed_action_transition_keeps_native_baselines_captured() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        adapter = _global_dispatch_adapter(now)
        writes = []

        async def write(entity_id, value):
            writes.append((entity_id, value))
            return True

        adapter._write_entity = write
        decisions = iter(
            [
                {
                    "status": "ready",
                    "action": "protect_battery",
                    "protected_house_load_kw": 1.0,
                },
                {
                    "status": "ready",
                    "action": "force_discharge",
                    "requested_power_kw": 2.0,
                    "limit_pct": -20,
                },
            ]
        )
        data = {
            "sensor_age_seconds": {
                "battery_soc": 30,
                "battery_power": 10,
            },
            "battery_soc_pct": 80.0,
            "battery_power_w": 0.0,
            "house_base_load_power_w": 800.0,
            "load_forecast_sample_age_seconds": 60,
            "pv_forecast_age_seconds": 60,
            "projected_quarter_import_kw": 9.8,
            "quarter_import_status": "ready",
            "pv_forecast_profile_24h": [],
            "learning_total_load_profile_24h": [],
        }

        with patch.object(
            actuator_module,
            "recommend_global_dispatch",
            side_effect=lambda **_kwargs: next(decisions),
        ):
            first = await adapter._apply_global_battery_dispatch(
                data, now, ev_control=None
            )
            second = await adapter._apply_global_battery_dispatch(
                data, now, ev_control=None
            )

        assert first["fronius_action"] == "protect_battery"
        assert second["fronius_action"] == "force_discharge"
        adapter.async_restore_originals.assert_not_awaited()
        assert len(writes) == 12

    asyncio.run(exercise())


def test_sensor_readers_reject_future_timestamps_but_allow_small_clock_skew() -> None:
    now = datetime.now(UTC)
    future = now + timedelta(minutes=5)
    state = SimpleNamespace(
        state="1250",
        attributes={"unit_of_measurement": "W"},
        last_reported=future,
        last_updated=future,
        last_changed=future,
    )
    binary_state = SimpleNamespace(
        state="on",
        attributes={},
        last_reported=future,
        last_updated=future,
        last_changed=future,
    )
    states = {
        "sensor.future_power": state,
        "binary_sensor.future_connected": binary_state,
    }
    hass = SimpleNamespace(states=SimpleNamespace(get=states.get))

    value, unit, age, status, _ = _read_numeric_state(
        hass, "sensor.future_power", now, max_age_seconds=120
    )
    assert value == 1250
    assert unit == "W"
    assert age == -300
    assert status == "future_timestamp"
    assert _read_binary_state(
        hass, "binary_sensor.future_connected", now, max_age_seconds=None
    ) == (None, -300)
    assert actuator_module._boolean_state(
        hass, "binary_sensor.future_connected", now
    ) == (None, None)
    assert actuator_module._state_age_seconds(future, now) is None
    assert actuator_module._state_age_seconds(
        now + timedelta(seconds=30), now
    ) == 0.0

    small_skew = now + timedelta(seconds=30)
    state.last_reported = small_skew
    binary_state.last_reported = small_skew
    assert _read_numeric_state(
        hass, "sensor.future_power", now, max_age_seconds=120
    )[2:4] == (0.0, "ok")
    assert _read_binary_state(
        hass, "binary_sensor.future_connected", now, max_age_seconds=None
    ) == (True, 0.0)


def test_fronius_write_requires_modbus_refresh_readback(monkeypatch) -> None:
    async def exercise(*, reports_requested_value: bool) -> bool:
        now = datetime.now(UTC)
        state = SimpleNamespace(
            state="10",
            last_reported=now,
            last_updated=now,
            last_changed=now,
        )
        class FakeRegistry:
            def async_get(self, entity_id):
                return SimpleNamespace(platform="fronius")

        async def service_call(*args, **kwargs):
            if reports_requested_value:
                state.state = "20"
                state.last_reported = datetime.now(UTC)
                state.last_updated = state.last_reported
                state.last_changed = state.last_reported

        hass = SimpleNamespace(
            states=SimpleNamespace(get=lambda entity_id: state),
            services=SimpleNamespace(async_call=AsyncMock(side_effect=service_call)),
        )
        monkeypatch.setattr(actuator_module.er, "async_get", lambda _hass: FakeRegistry())
        adapter = HEMSControlAdapter(
            hass,
            SimpleNamespace(options={}, history=SimpleNamespace()),
        )
        return await adapter._call_entity_service(
            "number.fronius_battery_limit",
            "number",
            20,
            "number",
            "set_value",
            {"entity_id": "number.fronius_battery_limit", "value": 20},
        )

    assert asyncio.run(exercise(reports_requested_value=True))
    assert not asyncio.run(exercise(reports_requested_value=False))


def test_capture_baseline_rejects_stale_device_state() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC)
        stale = now - timedelta(minutes=6)
        state = SimpleNamespace(
            state="0",
            attributes={"options": ["0", "1"]},
            last_reported=stale,
            last_updated=stale,
            last_changed=stale,
        )
        captured = []
        history = SimpleNamespace(
            control_baselines={},
            capture_control_baseline=lambda *args, **kwargs: captured.append(args),
            async_save=AsyncMock(),
        )
        adapter = object.__new__(HEMSControlAdapter)
        adapter._baseline_lock = asyncio.Lock()
        adapter.hass = SimpleNamespace(
            states=SimpleNamespace(get=lambda entity_id: state)
        )
        adapter.history = history
        adapter._goe_energy_limit_entity_id = None

        assert not await adapter._capture_baseline(
            "goe_phase_mode", "select.test_phase"
        )
        assert captured == []
        history.async_save.assert_not_awaited()

    asyncio.run(exercise())



def test_numeric_actuator_noop_comparison_rejects_stale_native_state() -> None:
    """A stale Fronius number may not be accepted as an already-applied setpoint."""
    now = datetime.now(UTC)
    stale = SimpleNamespace(
        state="20",
        attributes={},
        last_reported=now - timedelta(minutes=6),
        last_updated=now - timedelta(minutes=6),
        last_changed=now - timedelta(minutes=6),
    )
    adapter = HEMSControlAdapter(
        SimpleNamespace(
            states=SimpleNamespace(get=Mock(return_value=stale)),
        ),
        SimpleNamespace(
            history=SimpleNamespace(control_baselines={}),
            options={},
        ),
    )
    adapter._option = Mock(return_value=None)

    assert adapter._entity_value_matches("number.fronius_limit", 20) is False


def test_base_and_localized_config_flow_translation_keys_are_aligned() -> None:
    root = Path(__file__).parents[1] / "custom_components" / "home_energy_manager"
    sources = [
        json.loads((root / "strings.json").read_text()),
        json.loads((root / "translations" / "en.json").read_text()),
        json.loads((root / "translations" / "de.json").read_text()),
    ]

    def flattened_keys(value: dict, prefix: str = "") -> set[str]:
        keys: set[str] = set()
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(child, dict):
                keys.update(flattened_keys(child, path))
            else:
                keys.add(path)
        return keys

    expected = flattened_keys(sources[0])
    assert flattened_keys(sources[1]) == expected
    assert flattened_keys(sources[2]) == expected
