"""A local day's UTC slots determine whether an hourly fetch can be skipped."""

from datetime import datetime, timedelta, timezone
from unittest import TestCase

from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator
from kmd_easy_energy.insights import DK_TZ


class CoverageTests(TestCase):
    def test_only_complete_copenhagen_days_are_cached(self):
        cached = KMDEasyEnergyCoordinator._cached_hourly_days_from_store
        for day, size in (("2026-02-01", 24), ("2026-03-29", 23), ("2026-10-25", 25)):
            with self.subTest(day=day):
                start = datetime.fromisoformat(day).replace(tzinfo=DK_TZ).astimezone(timezone.utc)
                data = {(start + timedelta(hours=i)).isoformat(): 1 for i in range(size)}
                self.assertEqual(cached({"hours": data}, "hours"), {day})
                del data[(start + timedelta(hours=2)).isoformat()]
                data[start.astimezone(DK_TZ).isoformat()] = 1
                self.assertEqual(cached({"hours": data}, "hours"), set())
