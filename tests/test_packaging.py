"""Repo hygiene: vendored license, manifest, hacs, workflows, version parity."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "custom_components" / "kmd_easy_energy"


def _manifest() -> dict:
    return json.loads((CC / "manifest.json").read_text(encoding="utf-8"))


def test_helpers_and_aula_removed() -> None:
    assert not (CC / "mitid_browserclient" / "Helpers.py").exists()
    assert not (CC / "mitid_browserclient" / "login_flows").exists()
    init = (CC / "mitid_browserclient" / "__init__.py").read_text(encoding="utf-8")
    assert "Helpers" not in init
    assert "from .BrowserClient import BrowserClient" in init


def test_vendored_mitid_license_and_notice() -> None:
    license_text = (CC / "mitid_browserclient" / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "Hundter" in license_text
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "Hundter/MitID-BrowserClient" in notice
    assert "MIT" in notice


def test_manifest_loggers_and_integration_type() -> None:
    manifest = _manifest()
    assert manifest["integration_type"] == "service"
    assert "custom_components.kmd_easy_energy" in manifest["loggers"]
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", str(manifest["version"]))
    assert "http" in manifest.get("after_dependencies", [])
    assert "recorder" in manifest.get("after_dependencies", [])
    assert not any(str(r).startswith("requests") for r in manifest["requirements"])


def test_version_parity_across_manifest_card_changelog_and_readme() -> None:
    version = str(_manifest()["version"])
    card_js = (CC / "frontend" / "kmd-easy-energy-card.js").read_text(encoding="utf-8")
    dist_js = (ROOT / "dist" / "kmd-easy-energy-card.js").read_text(encoding="utf-8")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert f'VER = "{version}"' in card_js
    assert f'VER = "{version}"' in dist_js
    assert re.search(rf"^## \[{re.escape(version)}\]", changelog, re.M)
    assert f"/kmd_easy_energy/kmd-easy-energy-card.js?v={version}" in readme


def test_hacs_json_min_version_and_render_readme() -> None:
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["render_readme"] is True
    # Reauth helpers (_get_reauth_entry, async_update_reload_and_abort)
    # require HA 2024.11+; 2024.12.0 is the conservative documented floor.
    parts = [int(p) for p in hacs["homeassistant"].split(".")]
    assert parts >= [2024, 12, 0]


def test_hassfest_action_is_pinned() -> None:
    wf = (ROOT / ".github" / "workflows" / "validate.yml").read_text(encoding="utf-8")
    assert "home-assistant/actions/hassfest@master" not in wf
    assert re.search(r"home-assistant/actions/hassfest@[0-9a-f]{40}\b", wf)


def test_workflow_actions_are_sha_pinned_and_scoped() -> None:
    sha_ref = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
    for wf_name in ("validate.yml", "release.yml"):
        wf_path = ROOT / ".github" / "workflows" / wf_name
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        assert data.get("permissions") == {"contents": "read"}, wf_name
        for job_name, job in data["jobs"].items():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses:
                    assert sha_ref.fullmatch(uses), f"{wf_name}:{job_name} unpinned uses={uses!r}"

    release = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    )
    assert "verify" in release["jobs"]
    attach = release["jobs"]["attach-card"]
    assert attach.get("needs") == "verify" or "verify" in (attach.get("needs") or [])
    assert attach.get("permissions") == {"contents": "write"}

    assert (ROOT / ".github" / "dependabot.yml").is_file()
    assert (ROOT / "requirements-test.txt").is_file()


def test_brands_pr_kit_present() -> None:
    base = ROOT / "docs" / "home-assistant-brands" / "custom_integrations" / "kmd_easy_energy"
    assert (base / "icon.png").is_file()
    assert (base / "icon@2x.png").is_file()
    readme = (ROOT / "docs" / "home-assistant-brands" / "README.md").read_text(encoding="utf-8")
    assert "home-assistant/brands" in readme
    assert "DKAnord" in readme
