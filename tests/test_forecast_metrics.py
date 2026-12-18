from datetime import UTC, datetime, timedelta

from custom_components.home_energy_manager.hem_core.forecast_metrics import (
    build_pv_verification_snapshots,
    calculate_pv_forecast_metrics,
    verify_pv_forecast_snapshots,
)
from custom_components.home_energy_manager.history import EnergyHistory


def test_fixed_lead_forecasts_are_verified_and_scored_by_source_and_horizon() -> None:
    snapshots = []
    samples = []
    for day in range(1, 5):
        issued_at = datetime(2026, 12, day, 7, 0, tzinfo=UTC)
        valid_at = issued_at + timedelta(hours=1)
        snapshots.extend(
            build_pv_verification_snapshots(
                [
                    {
                        "datetime": valid_at.isoformat(),
                        "watts": 1200,
                        "model": "GeoSphere C-LAEF",
                    }
                ],
                issued_at=issued_at,
                source="geosphere_claef",
                lead_hours=(1,),
            )
        )
        for quarter in range(4):
            timestamp = valid_at + timedelta(minutes=15 * quarter)
            samples.append(
                {
                    "timestamp": timestamp.isoformat(),
                    "pv_power_w": 1000,
                    "normalization_version": 4,
                }
            )

    verified = verify_pv_forecast_snapshots(
        snapshots,
        samples,
        now=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
    )
    assert verified == 4
    metrics = calculate_pv_forecast_metrics(snapshots)
    assert metrics == [
        {
            "source": "geosphere_claef",
            "lead_hours": 1,
            "count": 4,
            "mae_w": 200.0,
            "rmse_w": 200.0,
            "bias_w": 200.0,
            "wape_pct": 20.0,
        }
    ]


def test_accuracy_metrics_wait_for_four_verified_intervals() -> None:
    snapshots = [
        {
            "source": "helios",
            "lead_hours": 6,
            "actual_w": 1000,
            "error_w": 50,
            "normalization_version": 4,
        }
        for _ in range(3)
    ]
    assert calculate_pv_forecast_metrics(snapshots) == []


def test_repeated_source_refresh_does_not_duplicate_forecast_snapshots() -> None:
    """Stable source issue times make fixed-lead forecast history idempotent."""
    history = EnergyHistory.__new__(EnergyHistory)
    history.samples = []
    history.intervals = []
    history.pv_forecasts = []
    history.load_profiles = []
    history._profile_months = set()
    history._dirty_profile_months = set()
    history._removed_profile_months = set()
    issued_at = datetime(2026, 12, 12, 7, 0, tzinfo=UTC)
    snapshots = build_pv_verification_snapshots(
        [
            {
                "datetime": (issued_at + timedelta(hours=1)).isoformat(),
                "watts": 1500,
                "model": "Helios Forecast",
            }
        ],
        issued_at=issued_at,
        source="helios_forecast",
        lead_hours=(1,),
    )
    history.record_pv_forecast_snapshots(snapshots)
    history.record_pv_forecast_snapshots(snapshots)
    assert len(history.pv_forecasts) == 1


def test_legacy_forecast_scores_are_excluded_from_current_metrics() -> None:
    legacy = [
        {
            "source": "fronius_legacy_ac",
            "lead_hours": 1,
            "actual_w": 2500,
            "error_w": 2500,
            "normalization_version": 3,
        }
        for _ in range(4)
    ]
    current = [
        {
            "source": "geosphere_claef",
            "lead_hours": 1,
            "actual_w": 1000,
            "error_w": 100,
            "normalization_version": 4,
        }
        for _ in range(4)
    ]

    metrics = calculate_pv_forecast_metrics(legacy + current)

    assert len(metrics) == 1
    assert metrics[0]["source"] == "geosphere_claef"
    assert metrics[0]["count"] == 4
