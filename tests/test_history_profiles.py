from custom_components.home_energy_manager.history import EnergyHistory


def test_learning_samples_are_folded_into_compact_daily_profile() -> None:
    history = EnergyHistory.__new__(EnergyHistory)
    history.samples = []
    history.daily_profiles = []
    history._daily_profile_index = {}
    history._trim = lambda: None

    history.add_learning_sample(
        {
            "timestamp": "2026-12-12T10:05:00+00:00",
            "house_load_w": 800,
            "total_house_load_w": 1200,
            "ev_charging_power_w": 400,
        },
        timezone_name="Europe/Vienna",
        region_code="AT-12",
    )
    history.add_learning_sample(
        {
            "timestamp": "2026-12-12T10:10:00+00:00",
            "house_load_w": 1000,
            "total_house_load_w": 1500,
            "ev_charging_power_w": 500,
        },
        timezone_name="Europe/Vienna",
        region_code="AT-12",
    )

    profile = history.daily_profiles[0]
    assert profile["date"] == "2026-12-12"
    slot = profile["slots"][44]  # 11:00–11:15 local; UTC 10:xx = Vienna 11:xx
    assert slot == [1800.0, 2, 2700.0, 2, 900.0, 2]
    assert len(profile["slots"]) == 96
