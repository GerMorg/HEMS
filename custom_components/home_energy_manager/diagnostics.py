"""Diagnostics support for HEMS."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, VERSION


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    """Return non-sensitive diagnostics without leaking home coordinates."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    data = coordinator.data
    excluded = {"latitude", "longitude", "pv_array_1_kwp", "pv_array_2_kwp"}
    safe_options = {
        key: value
        for key, value in coordinator.options.items()
        if key.lower() not in excluded
        and not any(
            part in key.lower()
            for part in ("password", "secret", "token", "api_key")
        )
    }
    return {
        "integration_version": VERSION,
        "configured_options": safe_options,
        "entity_map": data.get("entity_map", {}),
        "discovered_entities": data.get("discovered", {}),
        "available_roles": data.get("available", {}),
        "sensor_age_seconds": data.get("sensor_age_seconds", {}),
        "role_diagnostics": data.get("role_diagnostics", {}),
        "data_quality_status": data.get("data_quality_status"),
        "optimizer_status": data.get("optimizer_status"),
        "last_action": data.get("last_action"),
        "last_action_reason": data.get("last_action_reason"),
        "update_count": data.get("update_count"),
        "installation_status": data.get("installation_status", {}),
        "setup_status": data.get("setup_status"),
        "updated_at": data.get("updated_at"),
        "forecast": {
            "source": data.get("pv_forecast_source"),
            "status": data.get("pv_forecast_status"),
            "points": data.get("pv_forecast_points"),
            "next_hour_coverage_pct": data.get("pv_forecast_next_hour_coverage_pct"),
            "today_coverage_pct": data.get("pv_forecast_today_coverage_pct"),
            "tomorrow_coverage_pct": data.get("pv_forecast_tomorrow_coverage_pct"),
            "has_probability_band": data.get("pv_forecast_has_confidence_band"),
            "verified_samples": data.get("pv_forecast_verified_samples"),
            "mae_w": data.get("pv_forecast_mae_w"),
            "rmse_w": data.get("pv_forecast_rmse_w"),
            "bias_w": data.get("pv_forecast_bias_w"),
            "wape_pct": data.get("pv_forecast_wape_pct"),
            "accuracy_by_source_and_lead": data.get("pv_forecast_accuracy", []),
            "attribution": data.get("pv_forecast_attribution"),
            "error": data.get("pv_forecast_error"),
        },
        "house_load_model": {
            "status": data.get("house_load_forecast_status"),
            "confidence_pct": data.get("house_load_forecast_confidence_pct"),
            "horizon_hours": data.get("house_load_forecast_horizon_hours"),
            "training_samples": data.get("learned_samples"),
        },
        "economic_dispatch": {
            "status": data.get("shadow_energy_plan_status"),
            "reason": data.get("shadow_energy_plan_reason"),
            "plan": {
                key: value
                for key, value in (data.get("shadow_energy_plan") or {}).items()
                if key in {
                    "forecast_uncertainty_weight_pct",
                    "forecast_stress_model",
                    "forecast_stress_is_probability",
                    "load_p90_explicit_slots",
                    "load_p90_fallback_slots",
                    "pv_p10_explicit_slots",
                    "pv_p10_fallback_slots",
                    "baseline_risk_adjusted_cost_eur",
                    "optimized_risk_adjusted_total_cost_eur",
                    "estimated_risk_adjusted_savings_eur",
                    "stress_peak_grid_import_kw",
                    "model_limitations",
                }
            },
        },
        "history": {
            "learning_samples": len(coordinator.history.samples),
            "completed_quarter_hours": len(coordinator.history.intervals),
            "stored_pv_forecast_snapshots": len(coordinator.history.pv_forecasts),
            "verified_pv_forecast_snapshots": sum(
                1
                for item in coordinator.history.pv_forecasts
                if item.get("actual_w") is not None
            ),
            "current_interval_samples": (
                coordinator.history.current_interval or {}
            ).get("sample_count", 0),
        },
        "snapshot_values": {
            "grid_power_w": data.get("grid_power_w"),
            "grid_import_power_w": data.get("grid_import_power_w"),
            "grid_export_power_w": data.get("grid_export_power_w"),
            "grid_power_source": data.get("grid_power_source"),
            "grid_status": data.get("grid_status"),
            "pv_power_w": data.get("pv_power_w"),
            "pv_energy_total_kwh": data.get("pv_energy_total_kwh"),
            "house_load_power_w": data.get("house_load_power_w"),
            "house_base_load_power_w": data.get("house_base_load_power_w"),
            "battery_soc_pct": data.get("battery_soc_pct"),
            "ev_charging_power_w": data.get("ev_charging_power_w"),
            "monthly_peak_import_kw": data.get("monthly_peak_import_kw"),
        },
    }
