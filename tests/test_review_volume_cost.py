"""A daily volume measurement is not a midnight hourly measurement."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase

from kmd_easy_energy.statistics import build_cost_buckets


class VolumeCostTests(TestCase):
    def test_daily_m3_is_allocated_across_hours(self):
        entry = SimpleNamespace(
            data={"utility_id": "custom"},
            options={"price_dkk_per_kwh": 1.0, "price_dkk_per_m3": 4.0},
        )
        state = {
            "daily_m3_history": {"2026-11-01": 2.0},
            "daily_stat_m3": [
                {"DateFrom": "2026-11-01T00:00:00+01:00", "Value": 2.0, "IsComplete": True}
            ],
        }
        energy = [(datetime(2026, 11, 1, h, tzinfo=timezone.utc), v) for h, v in [(6, 1), (7, 3)]]
        costs = build_cost_buckets(entry, state, energy, utilities=[])
        self.assertEqual([v for _, v in costs], [3.0, 9.0])

    def test_hourly_volume_retains_precedence(self):
        entry = SimpleNamespace(data={}, options={"price_dkk_per_kwh": 1, "price_dkk_per_m3": 4})
        start = datetime(2026, 11, 1, 6, tzinfo=timezone.utc)
        state = {
            "daily_m3_history": {"2026-11-01": 2},
            "hourly_m3": [{"DateFrom": start.isoformat(), "Value": 1, "IsComplete": True}],
        }
        self.assertEqual(build_cost_buckets(entry, state, [(start, 1)], utilities=[]), [(start, 5)])
