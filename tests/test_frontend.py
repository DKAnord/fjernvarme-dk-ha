"""Frontend contract: no OTP attributes, robust MitID service, files in sync."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "custom_components/kmd_easy_energy/manifest.json"
CARD = ROOT / "custom_components/kmd_easy_energy/frontend/kmd-easy-energy-card.js"
DIST = ROOT / "dist/kmd-easy-energy-card.js"


def _manifest_version() -> str:
    return str(json.loads(MANIFEST.read_text(encoding="utf-8"))["version"])


def test_frontend_copies_identical() -> None:
    assert CARD.read_bytes() == DIST.read_bytes()


def test_card_uses_event_and_service() -> None:
    js = CARD.read_text()
    assert "kmd_easy_energy/mitid/subscribe" in js
    assert "subscribeMessage" in js
    # The admin-only, recorder-stored bus subscription is no longer used for OTP/QR.
    assert "subscribeEvents" not in js
    assert 'callService("kmd_easy_energy", "sync"' in js
    assert "start_mitid_sync" not in js
    assert "mitid_otp_code" not in js
    assert "mitid_qr_svg" not in js
    assert f'VER = "{_manifest_version()}"' in js
    assert "data-kmd-card-version" in js
    # Must not guess button.<utility_id>_sync as the only path
    assert "button.${activeUtilId" not in js


def test_dansk_forbrug_card_registered_and_clean() -> None:
    js = CARD.read_text()
    assert 'customElements.define("dansk-forbrug-card"' in js
    assert 'customElements.define("dansk-forbrug-card-editor"' in js
    assert "Valgfri add-on" in js
    assert "recorder/statistics_during_period" in js
    for personal in ("forbrug_overblik", "elforbrug_data", "vandpris_kr_pr_m3", "ses_ladestander", "udenfor_", "ntfy." + "sh", "192." + "168."):
        assert personal not in js.lower()


def test_card_keeps_upstream_peak_detection() -> None:
    js = CARD.read_text()
    assert "identifyPeakHours" in js
    assert "_renderHourlyAvgSvg" in js
    assert "spidstimer" in js
    assert "kWh/t" not in js


def test_card_has_notify_service_dropdown() -> None:
    js = CARD.read_text()
    assert "notifySel" in js
    assert "services?.notify" in js


def test_card_mitid_text_same_phone_only() -> None:
    js = CARD.read_text()
    assert "Kun hvis du opsætter på samme telefon som MitID-appen" in js
    assert "Tablet eller computer + MitID-app på telefonen" in js
    assert "headless browser" not in js
    assert "Vigtigt for nye brugere" not in js


def test_card_js_harnesses() -> None:
    """Run the Node harnesses (QR animation, session-based sync / reminder)."""
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    harnesses = sorted((ROOT / "tests/js").glob("*.test.js"))
    assert len(harnesses) >= 2
    for harness in harnesses:
        res = subprocess.run([node, str(harness)], capture_output=True, text=True, timeout=60)
        assert res.returncode == 0, f"{harness.name}: {res.stdout}{res.stderr}"


def test_card_session_sync_contract() -> None:
    js = CARD.read_text()
    assert "token_expired" not in js
    assert "sync_reminder" in js
    assert "last_sync" in js
    assert '"kmd_easy_energy", "refresh"' not in js


def test_card_cost_estimate_and_utilities_fallback() -> None:
    js = CARD.read_text()
    assert 'data-section="cost-estimate"' in js
    assert 'id: "aalborg-forsyning"' in js and 'status: "confirmed"' in js
    assert 'id: "frederikshavn-forsyning"' in js and 'id: "frederikshavn-forsyning", name: "Frederikshavn Forsyning", city: "Frederikshavn", url: "https://www.forsyningen.dk/selvbetjening", status: "confirmed"' in js
    assert 'id: "albertslund-forsyning", name: "Albertslund Forsyning", city: "Albertslund", url: "https://forsyning.albertslund.dk/selvbetjening", status: "confirmed"' in js
    assert 'id: "vestforsyning", name: "Vestforsyning", city: "Holstebro", url: "https://www.vestforsyning.dk/selvbetjening/", status: "confirmed"' in js
    assert 'id: "kalundborg-forsyning", name: "Kalundborg Forsyning", city: "Kalundborg", url: "https://kalfor.dk/selvbetjening/min-forsyning", status: "confirmed"' in js
    assert 'id: "soroe-fjernvarme"' in js and 'backend: "eforsyning"' in js
    assert 'id: "hadsund-fjernvarme"' in js and 'status: "confirmed"' in js
    assert 'id: "hedensted-fjernvarme"' in js and 'backend: "eforsyning"' in js
    assert 'id: "dronninglund-fjernvarme"' in js and 'backend: "eforsyning"' in js
    assert 'id: "kongerslev-fjernvarme"' in js and 'backend: "eforsyning"' in js
    assert 'id: "grenaa-varmevaerk"' in js and 'backend: "eforsyning"' in js
    assert 'id: "sonderborg-varme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "vinderup-varmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "marstal-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "silkeborg-forsyning"' in js and 'status: "confirmed"' in js
    assert 'id: "bronderslev-forsyning"' in js and 'id: "bronderslev-forsyning", name: "Brønderslev Forsyning", city: "Brønderslev", url: "https://www.bronderslevforsyning.dk/", status: "confirmed"' in js
    assert 'id: "nyborg-forsyning", name: "Nyborg Forsyning & Service", city: "Nyborg", url: "https://minforsyning-2.kmd.dk/?plant=120&utility=0&plus=True", status: "confirmed"' in js
    assert 'id: "fors-roskilde", name: "Fors A/S (Roskilde)", city: "Roskilde / Holbæk", url: "https://www.fors.dk/login/", status: "confirmed"' in js
    assert 'id: "halsnaes-forsyning", name: "Halsnæs Forsyning", city: "Frederiksværk / Halsnæs", url: "https://hnf.dk/selvbetjening/", status: "confirmed"' in js
    assert 'id: "envafors", name: "Envafors / SK Forsyning", city: "Slagelse / Korsør", url: "https://www.envafors.dk/slagelse/selvbetjening/min-side", status: "confirmed"' in js
    assert 'id: "lolland-forsyning", name: "Lolland Forsyning", city: "Nakskov / Lolland", url: "https://lollandforsyning.dk/kunde/varme/", status: "confirmed"' in js
    assert 'id: "vestforbraending"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "spjald-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "odder-forsyning"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "hammel-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "greve-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "viborg-varme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "aalestrup-norager-energi"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "aabenraa-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "fjernvarme-horsens"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "thisted-varmeforsyning"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "haslev-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "lemvig-varmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "gladsaxe-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "norfors-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "hornslet-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "holme-lundshoj-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "losning-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "hadsten-varmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "auning-varmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "haderslev-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "skanderborg-horning-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "helsinge-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "galten-varmevaerk", name: "Galten Varmeværk", city: "Galten", url: "https://minvarme.kredslob.dk/", status: "confirmed"' in js
    assert 'id: "praestoe-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "vraa-varmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "varmega"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "vildbjerg-varme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "sonfor-varme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "mosede-fjernvarmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "lokken-varmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "trustrup-lyngby-varmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "skive-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "kjellerup-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "svogerslev-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "kerteminde-forsyning"' in js and 'url: "https://www.kertemindeforsyning.dk/minforsyning-forbrugsapp", status: "confirmed"' in js
    assert 'id: "struer-energi", name: "Struer Energi", city: "Struer", url: "https://struerenergi.dk/selvbetjening/", status: "confirmed"' in js
    assert 'id: "glostrup-forsyning", name: "Glostrup Forsyning", city: "Glostrup", url: "https://glostrupforsyning.dk/selvbetjening/min-forsyning", status: "confirmed"' in js
    assert 'id: "ringsted-forsyning", name: "Ringsted Forsyning", city: "Ringsted", url: "https://ringstedforsyning.dk/min-forsyning", status: "confirmed"' in js
    assert 'id: "forsyning-helsingor-kmd", name: "Forsyning Helsingør (Mit FH)", city: "Helsingør", url: "https://www.fh.dk/selvbetjening/mit-fh", status: "confirmed"' in js
    assert 'id: "ans-kraftvarmevaerk", name: "Ans Kraftvarmeværk", city: "Ans By", url: "https://eforsyning.dk/ans/", status: "confirmed", backend: "eforsyning"' in js
    assert 'id: "ghh-fjernvarme", name: "Genner, Hellevad og Hovslund Forenede Kraftvarmeværker a.m.b.a.", city: "Hellevad / Rødekro", url: "https://eforsyning.dk/ghh/", status: "confirmed", backend: "eforsyning"' in js
    assert 'id: "stoholm-fjernvarme", name: "Stoholm Fjernvarme A.m.b.A.", city: "Stoholm", url: "https://eforsyning.dk/stoholmfjernvarme/", status: "confirmed", backend: "eforsyning"' in js
    assert 'id: "vejle-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "hinnerup-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "logten-skodstrup-fjernvarmevaerk"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "solrod-fjernvarme", name: "Solrød Fjernvarme", city: "Solrød Strand", url: "https://eforsyning.dk/sfv-amba/", status: "confirmed", backend: "eforsyning"' in js
    assert 'id: "verdo-randers"' in js and 'backend: "verdo"' in js
    assert 'id: "verdo-herning", name: "Verdo Varme (Herning)", city: "Herning", url: "https://selvbetjening.verdo.dk/", status: "confirmed", backend: "verdo"' in js
    assert 'id: "guldborgsund-forsyning", name: "Guldborgsund Forsyning", city: "Nykøbing F / Guldborgsund", url: "https://forsyningonline.dk/guldborgsund/login", status: "pending_test", backend: "forsyningonline"' in js
    assert 'data-section="beta-feedback-required"' in js
    assert 'id: "fjernvarme-fyn"' in js
    assert 'id: "hillerod-forsyning"' in js
    assert 'id: "hillerod-forsyning", name: "Hillerød Forsyning", city: "Hillerød", url: "https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme", status: "confirmed", backend: "wattson"' in js
    assert 'id: "hjorring-varmeforsyning"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "svendborg-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js
    assert 'id: "bramming-fjernvarme"' in js and 'status: "confirmed"' in js and 'backend: "eforsyning"' in js


def test_card_utilities_match_utilities_json_and_only_wattson_experimental() -> None:
    import json
    import re

    js = CARD.read_text(encoding="utf-8")
    utilities = json.loads(
        (ROOT / "custom_components/kmd_easy_energy/utilities.json").read_text(encoding="utf-8")
    )["utilities"]
    m = re.search(r"const UTILITIES = \[(.*?)\];", js, re.S)
    assert m is not None
    js_status = dict(re.findall(r'id:\s*"([^"]+)".*?status:\s*"([^"]+)"', m.group(1)))
    json_status = {u["id"]: u["status"] for u in utilities}
    assert js_status == json_status
    assert 'backend === "wattson" ? " · eksperimentel" : ""' in js
