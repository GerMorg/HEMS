"""Import and metadata checks against the current supported Home Assistant runtime."""

import importlib
import json
from pathlib import Path

from homeassistant.config_entries import OptionsFlowWithReload
from homeassistant.helpers import selector

from custom_components.home_energy_manager.config_flow import HEMSOptionsFlow

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "home_energy_manager"


def test_all_home_assistant_modules_import() -> None:
    """Import every integration module under the pinned Home Assistant release."""
    modules = (
        "__init__",
        "button",
        "config_flow",
        "const",
        "coordinator",
        "diagnostics",
        "discovery",
        "history",
        "select",
        "sensor",
    )
    for module in modules:
        importlib.import_module(f"custom_components.home_energy_manager.{module}")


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


def test_manifest_and_translations_are_valid_json() -> None:
    """Validate metadata and ensure both UI translation files parse."""
    manifest = json.loads((INTEGRATION / "manifest.json").read_text())
    assert manifest["domain"] == "home_energy_manager"
    assert manifest["config_flow"] is True
    assert manifest["version"] == "0.1.0"
    assert manifest["single_config_entry"] is True

    for filename in ("strings.json", "translations/de.json", "translations/en.json"):
        json.loads((INTEGRATION / filename).read_text())
