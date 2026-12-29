"""Private cache migrations persist once even without a meter sync."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from kmd_easy_energy.cache_store import CacheStore
from kmd_easy_energy.const import CACHE_SCHEMA_VERSION


class StoreTests(IsolatedAsyncioTestCase):
    async def test_persist_sanitized_private_data_once(self):
        store = AsyncMock()
        store.async_load.return_value = {
            "annual": {"2026": 10},
            "meters": [{"Type": "heat", "Address": "example"}],
            "mitid_otp_code": "fixture",
        }
        cache = CacheStore(None, store, [])
        clean, changed = await cache.async_load_and_migrate_legacy()
        self.assertTrue(changed)
        self.assertEqual(clean, {
            "annual": {"2026": 10},
            "meters": [{"Type": "heat"}],
            "cache_schema_version": CACHE_SCHEMA_VERSION,
        })
        store.async_save.assert_awaited_once_with(clean)
        store.async_load.return_value = clean
        _, changed = await cache.async_load_and_migrate_legacy()
        self.assertFalse(changed)
        store.async_save.assert_awaited_once()
