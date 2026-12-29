"""Hybrid history must only replace days with actual hourly observations."""

from unittest import TestCase

from kmd_easy_energy.statistics import build_hybrid_energy_buckets, build_hybrid_volume_buckets


class DayGapTests(TestCase):
    def test_fill_uncovered_days_without_double_counting(self):
        for kind, build in (("kwh", build_hybrid_energy_buckets), ("m3", build_hybrid_volume_buckets)):
            daily = [
                {"DateFrom": f"2026-11-{day:02d}T00:00:00+01:00", "Value": day, "IsComplete": True}
                for day in range(1, 6)
            ]
            hourly = [
                {"DateFrom": "2026-11-01T23:00:00Z", "Value": 10, "IsComplete": True},
                {"DateFrom": "2026-11-04T06:00:00Z", "Value": 20, "IsComplete": True},
            ]
            with self.subTest(kind=kind):
                buckets, flag = build({f"daily_stat_{kind}": daily, f"hourly_{kind}": hourly})
                self.assertTrue(flag)
                self.assertEqual([v for _, v in buckets], [1, 10, 3, 20, 5])
                self.assertEqual([s for s, _ in buckets], sorted({s for s, _ in buckets}))
