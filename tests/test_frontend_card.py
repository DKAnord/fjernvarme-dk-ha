"""Lovelace card install and cache-busting resource URL."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import kmd_easy_energy as integration_init
from kmd_easy_energy import async_remove_entry, frontend_card
from kmd_easy_energy.const import (
    CARD_JS_FILENAME,
    CARD_RESOURCE_PATH,
    DOMAIN,
    LEGACY_CARD_RESOURCE_PATH,
)
from kmd_easy_energy.frontend_card import (
    async_ensure_lovelace_card_resource,
    async_register_frontend_card_static_path,
    async_remove_lovelace_card_resource,
    card_resource_url,
    integration_version,
    is_our_card_resource_url,
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "custom_components/kmd_easy_energy/manifest.json"


def _manifest_version() -> str:
    return str(json.loads(MANIFEST.read_text(encoding="utf-8"))["version"])


MANIFEST_VERSION = _manifest_version()


def test_integration_version_matches_manifest() -> None:
    ver = _manifest_version()
    assert integration_version() == ver
    assert card_resource_url() == f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"
    assert card_resource_url("0.3.0") == "/kmd_easy_energy/kmd-easy-energy-card.js?v=0.3.0"


@pytest.mark.parametrize(
    ("url", "ours"),
    [
        ("/kmd_easy_energy/kmd-easy-energy-card.js", True),
        (f"/kmd_easy_energy/kmd-easy-energy-card.js?v={MANIFEST_VERSION}", True),
        (
            f"http://homeassistant.local:8123/kmd_easy_energy/kmd-easy-energy-card.js?v={MANIFEST_VERSION}",
            True,
        ),
        ("/local/js/kmd-easy-energy-card.js", True),
        ("/local/js/kmd-easy-energy-card.js?v=0.2.0", True),
        ("/local/js/kmd-easy-energy-card.js?v=1.2.9", True),
        ("http://homeassistant.local:8123/local/js/kmd-easy-energy-card.js?v=1", True),
        ("/local/js/kmd-easy-energy-card.js#frag", True),
        ("/hacsfiles/kmd-fjernvarme-ha/kmd-easy-energy-card.js", True),
        ("/hacsfiles/kmd-fjernvarme-ha/kmd-easy-energy-card.js?v=1.0.0", True),
        ("/hacsfiles/other-card/other-card.js", False),
        ("/local/js/other-card.js", False),
        ("/kmd_easy_energy/other-card.js", False),
        ("", False),
    ],
)
def test_is_our_card_resource_url(url: str, ours: bool) -> None:
    assert is_our_card_resource_url(url) is ours


def test_does_not_export_install_frontend_card() -> None:
    assert not hasattr(frontend_card, "install_frontend_card")
    assert CARD_RESOURCE_PATH == f"/kmd_easy_energy/{CARD_JS_FILENAME}"
    assert LEGACY_CARD_RESOURCE_PATH == f"/local/js/{CARD_JS_FILENAME}"
    fc_src = (ROOT / "custom_components/kmd_easy_energy/frontend_card.py").read_text(encoding="utf-8")
    init_src = (ROOT / "custom_components/kmd_easy_energy/__init__.py").read_text(encoding="utf-8")
    assert "install_frontend_card" not in fc_src
    assert "install_frontend_card" not in init_src
    assert "www/js" not in init_src


class _FakeStorage:
    """Minimal ResourceStorageCollection stand-in."""

    def __init__(self, items: list[dict] | None = None) -> None:
        self.items = list(items or [])
        self.created: list[dict] = []
        self.updated: list[tuple[str, dict]] = []
        self.deleted: list[str] = []

    async def async_get_info(self) -> dict[str, int]:
        return {"resources": len(self.items)}

    def async_items(self) -> list[dict]:
        return list(self.items)

    async def async_create_item(self, data: dict) -> dict:
        item = {"id": f"id-{len(self.items) + 1}", "type": data.get("res_type"), "url": data["url"]}
        self.items.append(item)
        self.created.append(data)
        return item

    async def async_update_item(self, item_id: str, updates: dict) -> dict:
        self.updated.append((item_id, updates))
        for item in self.items:
            if item["id"] == item_id:
                if "url" in updates:
                    item["url"] = updates["url"]
                if "res_type" in updates:
                    item["type"] = updates["res_type"]
                return item
        raise KeyError(item_id)

    async def async_delete_item(self, item_id: str) -> None:
        self.deleted.append(item_id)
        self.items = [item for item in self.items if item["id"] != item_id]


async def test_ensure_resource_skips_when_lovelace_missing() -> None:
    ver = _manifest_version()
    hass = SimpleNamespace(data={})
    url = await async_ensure_lovelace_card_resource(hass, ver)
    assert url == f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"


async def test_ensure_resource_yaml_mode_warns(caplog: pytest.LogCaptureFixture) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    yaml_resources = SimpleNamespace(
        async_items=lambda: [{"url": "/local/js/kmd-easy-energy-card.js", "type": "module"}]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=yaml_resources)})
    with caplog.at_level(logging.WARNING):
        url = await async_ensure_lovelace_card_resource(hass, "0.3.2")
    assert url.endswith("?v=0.3.2")
    assert any("YAML mode" in rec.message for rec in caplog.records)


async def test_ensure_resource_yaml_mode_silent_when_current(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    target = card_resource_url("0.3.2")
    yaml_resources = SimpleNamespace(
        async_items=lambda: [{"url": target, "type": "module"}]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=yaml_resources)})
    with caplog.at_level(logging.WARNING, logger="kmd_easy_energy.frontend_card"):
        await async_ensure_lovelace_card_resource(hass, "0.3.2")
    assert not any("YAML mode" in rec.message for rec in caplog.records)


def _patch_storage_class(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make isinstance(..., ResourceStorageCollection) true for _FakeStorage.

    ``async_ensure_lovelace_card_resource`` imports the class inside the
    function, so patch it on the HA module before the call.
    """
    import homeassistant.components.lovelace.resources as res_mod

    monkeypatch.setattr(res_mod, "ResourceStorageCollection", _FakeStorage)


async def test_ensure_resource_creates_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    ver = _manifest_version()
    _patch_storage_class(monkeypatch)
    store = _FakeStorage([])
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    url = await async_ensure_lovelace_card_resource(hass, ver)
    assert url == f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"
    assert store.created == [{"res_type": "module", "url": url}]
    assert store.items[0]["url"] == url
    assert store.items[0]["type"] == "module"


async def test_ensure_resource_updates_unversioned_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    _patch_storage_class(monkeypatch)
    store = _FakeStorage(
        [{"id": "abc", "type": "module", "url": "/local/js/kmd-easy-energy-card.js"}]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    url = await async_ensure_lovelace_card_resource(hass, "0.3.2")
    assert store.updated == [("abc", {"url": url})]
    assert store.items[0]["url"] == url
    assert not store.created
    assert not store.deleted


async def test_ensure_resource_updates_old_version_and_fixes_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    _patch_storage_class(monkeypatch)
    store = _FakeStorage(
        [{"id": "abc", "type": "js", "url": "/local/js/kmd-easy-energy-card.js?v=0.2.0"}]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    url = await async_ensure_lovelace_card_resource(hass, "0.3.2")
    assert store.updated == [("abc", {"url": url, "res_type": "module"})]
    assert store.items[0]["type"] == "module"


async def test_ensure_resource_noop_when_current(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    _patch_storage_class(monkeypatch)
    target = card_resource_url("0.3.2")
    store = _FakeStorage([{"id": "abc", "type": "module", "url": target}])
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    await async_ensure_lovelace_card_resource(hass, "0.3.2")
    assert store.updated == []
    assert store.created == []
    assert store.deleted == []


async def test_ensure_resource_removes_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    _patch_storage_class(monkeypatch)
    store = _FakeStorage(
        [
            {"id": "a", "type": "module", "url": "/local/js/kmd-easy-energy-card.js"},
            {"id": "b", "type": "module", "url": "/local/js/kmd-easy-energy-card.js?v=0.2.0"},
        ]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    url = await async_ensure_lovelace_card_resource(hass, "1.3.20")
    assert store.updated == [("a", {"url": url})]
    assert store.deleted == ["b"]
    assert [item["id"] for item in store.items] == ["a"]


async def test_ensure_resource_migrates_legacy_local_path_and_deduplicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    ver = _manifest_version()
    _patch_storage_class(monkeypatch)
    store = _FakeStorage(
        [
            {"id": "legacy", "type": "module", "url": "/local/js/kmd-easy-energy-card.js?v=1.2.8"},
            {"id": "newer", "type": "module", "url": "/kmd_easy_energy/kmd-easy-energy-card.js?v=1.2.9"},
        ]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    url = await async_ensure_lovelace_card_resource(hass, ver)
    assert url == f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"
    assert store.updated == [("legacy", {"url": url})]
    assert store.deleted == ["newer"]
    assert store.items == [{"id": "legacy", "type": "module", "url": url}]


def test_readme_documents_versioned_resource() -> None:
    ver = _manifest_version()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}" in readme
    assert "31 dage" in readme or "31 days" in readme
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{ver}]" in changelog
    assert CARD_RESOURCE_PATH in changelog or "kmd-easy-energy-card.js?v=" in changelog


async def test_register_frontend_card_static_path_is_idempotent() -> None:
    recorded = []

    async def fake_register(configs):
        recorded.append(list(configs))

    hass = SimpleNamespace(data={}, http=SimpleNamespace(async_register_static_paths=fake_register))
    assert await async_register_frontend_card_static_path(hass) is True
    assert await async_register_frontend_card_static_path(hass) is True
    assert len(recorded) == 1
    assert recorded[0][0].url_path == CARD_RESOURCE_PATH
    assert recorded[0][0].cache_headers is True

    hass_no_http = SimpleNamespace(data={})
    assert await async_register_frontend_card_static_path(hass_no_http) is False


async def test_remove_resource_skips_when_lovelace_missing() -> None:
    hass = SimpleNamespace(data={})
    await async_remove_lovelace_card_resource(hass)


async def test_remove_resource_deletes_ours_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    ver = _manifest_version()
    _patch_storage_class(monkeypatch)
    store = _FakeStorage(
        [
            {"id": "a", "type": "module", "url": f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"},
            {"id": "b", "type": "module", "url": "/hacsfiles/other-card/other-card.js"},
            {"id": "c", "type": "module", "url": "/local/js/kmd-easy-energy-card.js?v=0.2.0"},
        ]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    await async_remove_lovelace_card_resource(hass)
    assert store.deleted == ["a", "c"]
    assert [item["id"] for item in store.items] == ["b"]


async def test_remove_resource_yaml_mode_warns(caplog: pytest.LogCaptureFixture) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    ver = _manifest_version()

    class _Yaml:
        def async_items(self) -> list[dict]:
            return [{"url": f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"}]

    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=_Yaml())})
    with caplog.at_level(logging.WARNING):
        await async_remove_lovelace_card_resource(hass)
    assert "Remove the card resource" in caplog.text


async def test_remove_resource_yaml_mode_silent_when_no_match(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    yaml_other = SimpleNamespace(
        async_items=lambda: [{"url": "/local/js/other-card.js", "type": "module"}]
    )
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=yaml_other)})
    with caplog.at_level(logging.WARNING, logger="kmd_easy_energy.frontend_card"):
        await async_remove_lovelace_card_resource(hass)
    assert not caplog.records


async def test_remove_resource_handles_delete_error_gracefully(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    ver = _manifest_version()
    _patch_storage_class(monkeypatch)
    store = _FakeStorage(
        [
            {"id": "bad", "type": "module", "url": f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"},
            {"id": "good", "type": "module", "url": "/local/js/kmd-easy-energy-card.js?v=0.2.0"},
        ]
    )
    orig_delete = store.async_delete_item

    async def flaky_delete(item_id: str) -> None:
        if item_id == "bad":
            raise RuntimeError("boom")
        await orig_delete(item_id)

    store.async_delete_item = flaky_delete  # type: ignore[method-assign]
    hass = SimpleNamespace(data={LOVELACE_DATA: SimpleNamespace(resources=store)})
    with caplog.at_level(logging.WARNING, logger="kmd_easy_energy.frontend_card"):
        await async_remove_lovelace_card_resource(hass)
    assert store.deleted == ["good"]
    assert any("Could not remove card resource" in rec.message for rec in caplog.records)


async def test_async_remove_entry_removes_resource_only_when_last_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from homeassistant.components.lovelace import LOVELACE_DATA

    ver = _manifest_version()
    _patch_storage_class(monkeypatch)
    fake_store = SimpleNamespace(async_remove=AsyncMock())
    monkeypatch.setattr(integration_init, "store_for", lambda hass, entry_id: fake_store)
    monkeypatch.setattr(integration_init, "legacy_www_cache_paths", lambda hass, uid: [])

    async def fake_executor(func, *args):
        return func(*args)

    entry_1 = SimpleNamespace(entry_id="entry-1", data={"utility_id": "kredslob"})
    entry_2 = SimpleNamespace(entry_id="entry-2", data={"utility_id": "verdo-herning"})

    # Case 1: Another entry remains -> resource stays intact
    store = _FakeStorage(
        [{"id": "res-1", "type": "module", "url": f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"}]
    )
    hass = SimpleNamespace(
        data={LOVELACE_DATA: SimpleNamespace(resources=store)},
        async_add_executor_job=fake_executor,
        config_entries=SimpleNamespace(
            async_entries=lambda domain: [entry_1, entry_2] if domain == DOMAIN else []
        ),
    )
    await async_remove_entry(hass, entry_1)
    assert fake_store.async_remove.await_count == 1
    assert store.deleted == []
    assert len(store.items) == 1

    # Case 2: Last entry already popped by HA core (async_entries returns []) -> resource deleted
    hass.config_entries = SimpleNamespace(async_entries=lambda domain: [])
    await async_remove_entry(hass, entry_2)
    assert fake_store.async_remove.await_count == 2
    assert store.deleted == ["res-1"]
    assert store.items == []

    # Case 3: async_entries still contains only the entry being removed -> resource deleted
    store_3 = _FakeStorage(
        [{"id": "res-3", "type": "module", "url": f"/kmd_easy_energy/kmd-easy-energy-card.js?v={ver}"}]
    )
    hass.data = {LOVELACE_DATA: SimpleNamespace(resources=store_3)}
    hass.config_entries = SimpleNamespace(
        async_entries=lambda domain: [entry_2] if domain == DOMAIN else []
    )
    await async_remove_entry(hass, entry_2)
    assert fake_store.async_remove.await_count == 3
    assert store_3.deleted == ["res-3"]
    assert store_3.items == []
