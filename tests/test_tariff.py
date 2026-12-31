"""Published and option-overridden tariffs."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from kmd_easy_energy.tariff import (
    expected_return_from_forward_temp,
    published_tariff,
    resolve_tariff,
)


KREDSLOB = [
    {
        "id": "kredslob",
        "tariffs": [
            {
                "year": 2026,
                "price_dkk_per_kwh": 0.668,
                "motivation_dkk_per_kwh_per_k": 0.01,
                "bonus_temp": 30.0,
                "penalty_temp": 40.0,
                "source": "https://www.kredslob.dk/privat/fjernvarme/fjernvarmepriser",
            },
            {
                "year": 2027,
                "price_dkk_per_kwh": 0.7175,
                "motivation_dkk_per_kwh_per_k": 0.01075,
                "source": "https://www.kredslob.dk/privat/fjernvarme/fjernvarmepriser",
            },
        ],
    }
]


def _entry(options=None, data=None):
    return SimpleNamespace(
        options=options or {},
        data=data or {"utility_id": "kredslob"},
    )


def test_published_kredslob_2026_and_2027() -> None:
    t26 = published_tariff("kredslob", 2026, KREDSLOB)
    t27 = published_tariff("kredslob", 2027, KREDSLOB)
    assert t26["price_dkk_per_kwh"] == 0.668
    assert t27["price_dkk_per_kwh"] == 0.7175
    assert published_tariff("unknown", 2026, KREDSLOB) is None


def test_resolve_uses_published_default_for_2026() -> None:
    tariff = resolve_tariff(_entry(), today=date(2026, 11, 22), utilities=KREDSLOB)
    assert tariff.price_dkk_per_kwh == 0.668
    assert tariff.motivation_dkk_per_kwh_per_k == 0.01
    assert tariff.bonus_temp == 30.0
    assert tariff.source and "kredslob.dk" in tariff.source
    # 0 in options means "use default"
    overridden = resolve_tariff(
        _entry(options={"price_dkk_per_kwh": 0.9, "normal_hdd_year": 2800}),
        today=date(2026, 11, 22),
        utilities=KREDSLOB,
    )
    assert overridden.price_dkk_per_kwh == 0.9
    assert overridden.normal_hdd_year == 2800
    zero = resolve_tariff(
        _entry(options={"price_dkk_per_kwh": 0}),
        today=date(2026, 11, 22),
        utilities=KREDSLOB,
    )
    assert zero.price_dkk_per_kwh == 0.668


def test_unknown_utility_has_no_invented_price() -> None:
    tariff = resolve_tariff(
        _entry(data={"utility_id": "custom"}),
        today=date(2026, 11, 22),
        utilities=KREDSLOB,
    )
    assert tariff.price_dkk_per_kwh is None
    assert tariff.price_dkk_per_m3 is None


def test_bundled_utilities_json_has_kredslob_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    bundled_2026 = published_tariff("kredslob", 2026, utilities)
    assert bundled_2026 is not None
    assert bundled_2026["price_dkk_per_kwh"] == 0.668
    assert bundled_2026["fixed_fee_dkk_per_m2_year"] == 23.75
    assert bundled_2026["fixed_fee_dkk_per_year"] == 1060.0
    assert bundled_2026["source"].startswith("https://www.kredslob.dk/")
    # No guessed volume price — Kredsløb bills heat in kWh, not m³.
    assert not bundled_2026.get("price_dkk_per_m3")

    bundled_2027 = published_tariff("kredslob", 2027, utilities)
    assert bundled_2027 is not None
    assert bundled_2027["price_dkk_per_kwh"] == 0.7175
    assert bundled_2027["fixed_fee_dkk_per_m2_year"] == 26.0
    assert bundled_2027["fixed_fee_dkk_per_year"] == 1150.0

    # Without user-entered area/meter fee, fixed fees stay incomplete and surface suggested meter fee.
    resolved_incomplete = resolve_tariff(
        _entry(data={"utility_id": "kredslob"}),
        today=date(2026, 12, 17),
        utilities=utilities,
    )
    assert resolved_incomplete.fixed_fee_dkk_per_m2_year == 23.75
    assert resolved_incomplete.suggested_fixed_fee_dkk_per_year == 1060.0
    assert resolved_incomplete.annual_fixed_fee_dkk == 0.0
    assert resolved_incomplete.fixed_fees_complete is False

    # With heated area + standard meter fee entered, annual fixed fee is complete.
    resolved_complete = resolve_tariff(
        _entry(
            data={"utility_id": "kredslob"},
            options={"heated_area_m2": 160, "fixed_fee_dkk_per_year": 1060.0},
        ),
        today=date(2026, 12, 17),
        utilities=utilities,
    )
    assert resolved_complete.annual_fixed_fee_dkk == round(23.75 * 160 + 1060.0, 2)
    assert resolved_complete.fixed_fees_complete is True


def test_bundled_utilities_json_has_soroe_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    bundled = published_tariff("soroe-fjernvarme", 2026, utilities)
    assert bundled is not None
    assert bundled["price_dkk_per_kwh"] == 0.981
    assert bundled["motivation_pct_per_k"] == 1.0
    assert bundled["bonus_temp"] == 35.0
    assert bundled["penalty_temp"] == 45.0
    assert bundled["source"].startswith("https://www.affaldplus.dk/")
    assert not bundled.get("price_dkk_per_m3")

    resolved = resolve_tariff(
        _entry(data={"utility_id": "soroe-fjernvarme"}),
        today=date(2026, 11, 23),
        utilities=utilities,
    )
    assert resolved.price_dkk_per_kwh == 0.981
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_dkk_per_kwh_per_k == 0.00981
    assert resolved.bonus_temp == 35.0
    assert resolved.penalty_temp == 45.0

    overridden = resolve_tariff(
        _entry(options={"price_dkk_per_kwh": 1.2}, data={"utility_id": "soroe-fjernvarme"}),
        today=date(2026, 11, 23),
        utilities=utilities,
    )
    assert overridden.price_dkk_per_kwh == 1.2
    assert overridden.motivation_dkk_per_kwh_per_k == 0.012


def test_bundled_utilities_json_has_middelfart_2026_tariff_and_expected_return() -> None:
    from kmd_easy_energy.const import CONF_BONUS_TEMP, CONF_MOTIVATION_PCT_PER_K, CONF_PENALTY_TEMP, CONF_PRICE_DKK_PER_KWH
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    bundled = published_tariff("middelfart-fjernvarme", 2026, utilities)
    assert bundled is not None
    assert bundled["price_dkk_per_kwh"] == 0.705
    assert bundled["motivation_pct_per_k"] == 1.0
    assert bundled["motivation_max_pct"] == 20.0
    assert bundled["bonus_temp"] == 37.0 and bundled["penalty_temp"] == 37.0
    assert bundled["source"].startswith("https://middelfartfjernvarme.dk/")

    # When E|Forsyning reports Forv_Retur (e.g. 38.4 °C) and user options are 0/unset,
    # expected_return_temp overrides the static fallback (37.0 °C).
    resolved = resolve_tariff(
        _entry(options={CONF_BONUS_TEMP: 0.0, CONF_PENALTY_TEMP: 0.0}, data={"utility_id": "middelfart-fjernvarme"}),
        today=date(2026, 11, 23),
        utilities=utilities,
        expected_return_temp=38.4,
    )
    assert resolved.price_dkk_per_kwh == 0.705
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_max_pct == 20.0
    assert resolved.motivation_dkk_per_kwh_per_k == 0.00705
    assert resolved.bonus_temp == 38.4 and resolved.penalty_temp == 38.4

    # Explicit user options > 0 override E|Forsyning's Forv_Retur, and custom %/°C scales with price.
    explicit = resolve_tariff(
        _entry(
            options={
                CONF_PRICE_DKK_PER_KWH: 1.0,
                CONF_MOTIVATION_PCT_PER_K: 2.0,
                CONF_BONUS_TEMP: 35.0,
                CONF_PENALTY_TEMP: 35.0,
            },
            data={"utility_id": "middelfart-fjernvarme"},
        ),
        today=date(2026, 11, 23),
        utilities=utilities,
        expected_return_temp=38.4,
    )
    assert explicit.bonus_temp == 35.0 and explicit.penalty_temp == 35.0
    assert explicit.motivation_pct_per_k == 2.0
    assert explicit.motivation_dkk_per_kwh_per_k == 0.02


def test_bundled_utilities_json_has_hadsund_2026_tariff_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    bundled = published_tariff("hadsund-fjernvarme", 2026, utilities)
    assert bundled is not None
    assert bundled["price_dkk_per_kwh"] == 0.62938
    assert bundled["motivation_pct_per_k"] == 2.0
    assert bundled["bonus_temp"] == 30.0
    assert bundled["penalty_temp"] == 40.0
    assert bundled["source"].startswith("https://hadsundfjernvarme.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "49c73776-76be-4382-ba5c-2b4e7384cc34",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "hadsund-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/hadsundfjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "hadsund-fjernvarme"

    resolved = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "eforsyning_supplier_id": "49C73776-76BE-4382-BA5C-2B4E7384CC34",
                "portal_url": "https://eforsyning.dk/hadsundfjernvarme/",
            }
        ),
        today=date(2026, 11, 24),
        utilities=utilities,
    )
    assert resolved.utility_id == "hadsund-fjernvarme"
    assert resolved.price_dkk_per_kwh == 0.62938
    assert resolved.motivation_pct_per_k == 2.0
    assert resolved.motivation_dkk_per_kwh_per_k == round(0.62938 * 0.02, 6)
    assert resolved.bonus_temp == 30.0 and resolved.penalty_temp == 40.0


def test_bundled_utilities_json_has_fjernvarme_fyn_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    bundled = published_tariff("fjernvarme-fyn", 2026, utilities)
    assert bundled is not None
    assert bundled["price_dkk_per_kwh"] == 0.5895
    assert bundled["source"].startswith("https://www.fjernvarmefyn.dk/")

    resolved = resolve_tariff(
        _entry(data={"utility_id": "fjernvarme-fyn"}),
        today=date(2026, 11, 24),
        utilities=utilities,
    )
    assert resolved.price_dkk_per_kwh == 0.5895


def test_bundled_utilities_json_has_beof_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    assert by_id["beof"]["status"] == "confirmed"
    assert by_id["beof"]["tier"] == "confirmed"

    bundled = published_tariff("beof", 2026, utilities)
    assert bundled is not None
    assert bundled["price_dkk_per_kwh"] == 0.7275
    assert bundled["motivation_pct_per_k"] == 1.0
    assert bundled["source"] == "https://beof.dk/vores-varme/priser-og-gebyrer/"

    resolved = resolve_tariff(
        _entry(data={"utility_id": "beof"}),
        today=date(2026, 11, 24),
        utilities=utilities,
    )
    assert resolved.price_dkk_per_kwh == 0.7275
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_dkk_per_kwh_per_k == round(0.7275 * 0.01, 6)


def test_bundled_utilities_json_has_hedensted_and_hillerod_2026_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    assert by_id["hedensted-fjernvarme"]["status"] == "confirmed"
    assert by_id["hillerod-forsyning"]["status"] == "confirmed"

    hed_2026 = published_tariff("hedensted-fjernvarme", 2026, utilities)
    assert hed_2026 is not None
    assert hed_2026["price_dkk_per_kwh"] == 0.93125
    assert hed_2026["motivation_pct_per_k"] == 2.0
    assert hed_2026["bonus_temp"] == 40.0
    assert hed_2026["penalty_temp"] == 40.0
    assert hed_2026["source"].startswith("https://hedensted-fjernvarme.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "4f2200af-8833-4237-81d9-e5cef34582a2",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "hedensted-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/hedenstedfjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "hedensted-fjernvarme"

    hed_resolved = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/hedenstedfjernvarme/",
            }
        ),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert hed_resolved.utility_id == "hedensted-fjernvarme"
    assert hed_resolved.price_dkk_per_kwh == 0.93125
    assert hed_resolved.motivation_pct_per_k == 2.0
    assert hed_resolved.motivation_dkk_per_kwh_per_k == round(0.93125 * 0.02, 6)

    hil_2026 = published_tariff("hillerod-forsyning", 2026, utilities)
    assert hil_2026 is not None
    assert hil_2026["price_dkk_per_kwh"] == 0.67
    assert hil_2026["motivation_pct_per_k"] == 1.0
    assert hil_2026["motivation_bonus"] is False
    assert hil_2026["bonus_temp"] == 0.0
    assert hil_2026["penalty_temp"] == 40.0
    assert hil_2026["expected_return_by_forward_temp"] == [[58.0, 47.0], [68.0, 37.0]]
    assert hil_2026["source"].startswith("https://hfors.dk/")

    hil_resolved = resolve_tariff(
        _entry(data={"utility_id": "hillerod-forsyning"}),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert hil_resolved.price_dkk_per_kwh == 0.67
    assert hil_resolved.motivation_pct_per_k == 1.0
    assert hil_resolved.motivation_dkk_per_kwh_per_k == round(0.67 * 0.01, 6)
    assert hil_resolved.motivation_bonus is False
    assert hil_resolved.bonus_temp == 0.0
    assert hil_resolved.penalty_temp == 40.0
    assert hil_resolved.forward_temp is None
    assert hil_resolved.forward_temp_source is None


def test_bundled_utilities_json_has_frederikshavn_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    assert by_id["frederikshavn-forsyning"]["status"] == "confirmed"
    assert by_id["frederikshavn-forsyning"]["tier"] == "confirmed"

    bundled = published_tariff("frederikshavn-forsyning", 2026, utilities)
    assert bundled is not None
    assert bundled["price_dkk_per_kwh"] == 0.87375
    assert bundled["motivation_pct_per_k"] == 1.0
    assert bundled["source"] == "https://www.forsyningen.dk/varme/priser"

    resolved = resolve_tariff(
        _entry(data={"utility_id": "frederikshavn-forsyning"}),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert resolved.price_dkk_per_kwh == 0.87375
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_dkk_per_kwh_per_k == round(0.87375 * 0.01, 6)

    hil_2027 = published_tariff("hillerod-forsyning", 2027, utilities)
    assert hil_2027 is not None and hil_2027["price_dkk_per_kwh"] == 0.75


def test_hillerod_dynamic_forward_temp_curve_and_overrides() -> None:
    from kmd_easy_energy.const import CONF_BONUS_TEMP, CONF_FORWARD_TEMP
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    curve = [[58.0, 47.0], [68.0, 37.0]]
    assert expected_return_from_forward_temp(55.0, curve) == 47.0
    assert expected_return_from_forward_temp(58.0, curve) == 47.0
    assert expected_return_from_forward_temp(60.0, curve) == 45.0
    assert expected_return_from_forward_temp(65.0, curve) == 40.0
    assert expected_return_from_forward_temp(68.0, curve) == 37.0
    assert expected_return_from_forward_temp(80.0, curve) == 37.0
    assert expected_return_from_forward_temp(None, curve) is None

    # Meter forward temp 55 °C -> penalty_temp 47.0 °C, penalty-only (bonus_temp=0.0).
    meter = resolve_tariff(
        _entry(data={"utility_id": "hillerod-forsyning"}),
        today=date(2026, 11, 25),
        utilities=utilities,
        forward_temp=55.0,
    )
    assert meter.motivation_bonus is False
    assert meter.bonus_temp == 0.0
    assert meter.penalty_temp == 47.0
    assert meter.forward_temp == 55.0
    assert meter.forward_temp_source == "meter"

    # Manual forward_temp option overrides meter forward_temp.
    manual_fwd = resolve_tariff(
        _entry(
            options={CONF_FORWARD_TEMP: 80.0},
            data={"utility_id": "hillerod-forsyning"},
        ),
        today=date(2026, 11, 25),
        utilities=utilities,
        forward_temp=55.0,
    )
    assert manual_fwd.motivation_bonus is False
    assert manual_fwd.bonus_temp == 0.0
    assert manual_fwd.penalty_temp == 37.0
    assert manual_fwd.forward_temp == 80.0
    assert manual_fwd.forward_temp_source == "manual"

    # Explicit bonus_temp > 0 re-enables bonus if a user explicitly configures it.
    explicit_bonus = resolve_tariff(
        _entry(
            options={CONF_BONUS_TEMP: 32.0},
            data={"utility_id": "hillerod-forsyning"},
        ),
        today=date(2026, 11, 25),
        utilities=utilities,
        forward_temp=65.0,
    )
    assert explicit_bonus.motivation_bonus is True
    assert explicit_bonus.bonus_temp == 32.0
    assert explicit_bonus.penalty_temp == 40.0


def test_fixed_subscription_fee_area_and_flat_resolution() -> None:
    from kmd_easy_energy.const import (
        CONF_FIXED_FEE_DKK_PER_M2_YEAR,
        CONF_FIXED_FEE_DKK_PER_YEAR,
        CONF_HEATED_AREA_M2,
    )
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    hed_2026 = published_tariff("hedensted-fjernvarme", 2026, utilities)
    assert hed_2026 is not None
    assert hed_2026["fixed_fee_dkk_per_m2_year"] == 33.75

    # Without heated_area_m2, annual_fixed_fee_dkk stays 0.0 (no change for existing users).
    no_area = resolve_tariff(
        _entry(data={"utility_id": "hedensted-fjernvarme"}),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert no_area.fixed_fee_dkk_per_m2_year == 33.75
    assert no_area.heated_area_m2 is None
    assert no_area.annual_fixed_fee_dkk == 0.0

    # With heated_area_m2=162, uses Hedensted's bundled 33.75 DKK/m²/year -> 5467.50 DKK/year.
    with_area = resolve_tariff(
        _entry(
            options={CONF_HEATED_AREA_M2: 162.0},
            data={"utility_id": "hedensted-fjernvarme"},
        ),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert with_area.heated_area_m2 == 162.0
    assert with_area.annual_fixed_fee_dkk == 5467.5

    # Custom area fee override (e.g. 33.25 excl. VAT + 25% = 41.5625) + optional flat meter fee.
    custom_override = resolve_tariff(
        _entry(
            options={
                CONF_FIXED_FEE_DKK_PER_M2_YEAR: 41.5625,
                CONF_HEATED_AREA_M2: 162.0,
            },
            data={"utility_id": "hedensted-fjernvarme"},
        ),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert custom_override.annual_fixed_fee_dkk == round(41.5625 * 162.0, 2)

    with_flat = resolve_tariff(
        _entry(
            options={
                CONF_FIXED_FEE_DKK_PER_M2_YEAR: 41.5625,
                CONF_HEATED_AREA_M2: 162.0,
                CONF_FIXED_FEE_DKK_PER_YEAR: 787.5,
            },
            data={"utility_id": "hedensted-fjernvarme"},
        ),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert with_flat.fixed_fee_dkk_per_year == 787.5
    assert with_flat.annual_fixed_fee_dkk == round(41.5625 * 162.0 + 787.5, 2)


def test_bundled_utilities_json_has_dronninglund_2026_tariff_and_custom_matching() -> None:
    from kmd_easy_energy.const import CONF_HEATED_AREA_M2
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    assert by_id["dronninglund-fjernvarme"]["status"] == "confirmed"
    assert by_id["dronninglund-fjernvarme"]["tier"] == "confirmed"

    dron_2026 = published_tariff("dronninglund-fjernvarme", 2026, utilities)
    assert dron_2026 is not None
    assert dron_2026["price_dkk_per_kwh"] == 0.81875
    assert dron_2026["fixed_fee_dkk_per_m2_year"] == 25.0
    assert dron_2026["motivation_pct_per_k"] == 1.0
    assert dron_2026["bonus_temp"] == 30.0
    assert dron_2026["penalty_temp"] == 40.0
    assert dron_2026["source"].startswith("https://dronninglundfjernvarme.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "66d241dc-ae10-49f5-a176-81cc8c58bef7",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "dronninglund-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/dronninglundfjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "dronninglund-fjernvarme"

    resolved = resolve_tariff(
        _entry(
            options={CONF_HEATED_AREA_M2: 140.0},
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/dronninglundfjernvarme/",
            },
        ),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert resolved.utility_id == "dronninglund-fjernvarme"
    assert resolved.price_dkk_per_kwh == 0.81875
    assert resolved.fixed_fee_dkk_per_m2_year == 25.0
    assert resolved.annual_fixed_fee_dkk == 3500.0
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_dkk_per_kwh_per_k == round(0.81875 * 0.01, 6)


def test_bundled_utilities_2026_tariffs_and_non_heating_cleanup() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    # Non-district-heating utilities removed.
    for removed in ("lef", "provas", "skanderborg-forsyning", "samn", "go-energi"):
        assert removed not in by_id

    # Spot-check newly populated 2026/2027 tariffs and resolution.
    aalborg = resolve_tariff(
        _entry(data={"utility_id": "aalborg-forsyning"}),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert aalborg.price_dkk_per_kwh == 0.95625
    assert aalborg.fixed_fee_dkk_per_m2_year == 14.0
    assert aalborg.motivation_pct_per_k == 2.0

    egedal_2026 = resolve_tariff(
        _entry(data={"utility_id": "egedal-fjernvarme"}),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert egedal_2026.price_dkk_per_kwh == 0.54625
    assert egedal_2026.fixed_fee_dkk_per_m2_year == 26.25
    assert egedal_2026.motivation_bonus is False
    assert egedal_2026.penalty_temp == 37.0

    egedal_2027 = resolve_tariff(
        _entry(data={"utility_id": "egedal-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert egedal_2027.fixed_fee_dkk_per_m2_year == 33.125

    fredericia = resolve_tariff(
        _entry(data={"utility_id": "fredericia-fjernvarme"}),
        today=date(2026, 11, 25),
        utilities=utilities,
    )
    assert fredericia.price_dkk_per_kwh == 0.4185
    assert fredericia.price_dkk_per_m3 == 3.0
    assert fredericia.fixed_fee_dkk_per_m2_year == 34.5

    # Every published tariff entry has valid positive kWh price and official https source.
    with_tariffs = [u for u in utilities if u.get("tariffs")]
    assert len(with_tariffs) >= 35
    for u in with_tariffs:
        for t in u["tariffs"]:
            assert t["price_dkk_per_kwh"] > 0, u["id"]
            assert str(t.get("source", "")).startswith("https://"), u["id"]


def test_bundled_utilities_json_has_albertslund_confirmed_and_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    albertslund = by_id["albertslund-forsyning"]
    assert albertslund["status"] == "confirmed"
    assert albertslund["tier"] == "confirmed"

    t26 = resolve_tariff(
        _entry(data={"utility_id": "albertslund-forsyning"}),
        today=date(2026, 11, 26),
        utilities=utilities,
    )
    assert t26.price_dkk_per_kwh == 0.84048
    assert t26.motivation_pct_per_k == 1.0
    assert t26.bonus_temp == 35.0
    assert t26.penalty_temp == 40.0

    t27 = resolve_tariff(
        _entry(data={"utility_id": "albertslund-forsyning"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert t27.price_dkk_per_kwh == 0.79863


def test_bundled_utilities_json_has_kalundborg_confirmed_and_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    kalundborg = by_id["kalundborg-forsyning"]
    assert kalundborg["status"] == "confirmed"
    assert kalundborg["tier"] == "confirmed"

    t26 = resolve_tariff(
        _entry(data={"utility_id": "kalundborg-forsyning"}),
        today=date(2026, 11, 26),
        utilities=utilities,
    )
    assert t26.price_dkk_per_kwh == 0.80625
    assert t26.price_dkk_per_m3 == 0.625
    assert t26.fixed_fee_dkk_per_m2_year == 45.625
    assert t26.motivation_dkk_per_kwh_per_k == 0.00375
    assert t26.bonus_temp == 45.0
    assert t26.penalty_temp == 45.0


def test_bundled_utilities_json_has_kongerslev_2026_2027_tariff_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    kong = by_id["kongerslev-fjernvarme"]
    assert kong["status"] == "confirmed"
    assert kong["tier"] == "confirmed"
    assert kong["eforsyning_supplier_id"] == "4A530E73-227F-4ACB-9D9B-A84905470921"
    assert kong["portal_url"] == "https://eforsyning.dk/kongerslev/"

    for year in (2026, 2027):
        t = published_tariff("kongerslev-fjernvarme", year, utilities)
        assert t is not None
        assert t["price_dkk_per_kwh"] == 0.6875
        assert t["motivation_pct_per_k"] == 3.0
        assert t["bonus_temp"] == 30.0
        assert t["penalty_temp"] == 37.0
        assert t["source"].startswith("https://kongerslevfjernvarme.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "4a530e73-227f-4acb-9d9b-a84905470921",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "kongerslev-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/kongerslev",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "kongerslev-fjernvarme"

    resolved = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/kongerslev/",
            },
        ),
        today=date(2026, 11, 26),
        utilities=utilities,
    )
    assert resolved.utility_id == "kongerslev-fjernvarme"
    assert resolved.price_dkk_per_kwh == 0.6875
    assert resolved.motivation_pct_per_k == 3.0
    assert resolved.motivation_dkk_per_kwh_per_k == round(0.6875 * 0.03, 6)
    assert resolved.bonus_temp == 30.0
    assert resolved.penalty_temp == 37.0


def test_bundled_utilities_json_has_energi_ikast_2026_2027_tariffs_and_dynamic_curve() -> None:
    from kmd_easy_energy.const import CONF_FIXED_FEE_DKK_PER_YEAR, CONF_HEATED_AREA_M2
    from kmd_easy_energy.insights import estimate_variable_costs
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    ikast = by_id["energi-ikast"]
    assert ikast["status"] == "confirmed"
    assert ikast["tier"] == "confirmed"
    assert ikast["backend"] == "kmd"

    t26 = resolve_tariff(
        _entry(data={"utility_id": "energi-ikast"}),
        today=date(2026, 6, 1),
        utilities=utilities,
    )
    assert t26.price_dkk_per_kwh == 0.59625
    assert t26.fixed_fee_dkk_per_m2_year == 25.0
    assert t26.motivation_dkk_per_kwh_per_k == 0.00375
    assert t26.motivation_max_pct == 10.0
    assert t26.motivation_bonus is False
    assert t26.bonus_temp == 0.0
    assert t26.penalty_temp == 37.0
    assert t26.expected_return_by_forward_temp == [[50.0, 42.0], [70.0, 32.0]]
    assert t26.annual_fixed_fee_dkk == 0.0

    t27 = resolve_tariff(
        _entry(data={"utility_id": "energi-ikast"}),
        today=date(2027, 6, 1),
        utilities=utilities,
    )
    assert t27.price_dkk_per_kwh == 0.57375
    assert t27.fixed_fee_dkk_per_m2_year == 25.0
    assert t27.motivation_dkk_per_kwh_per_k == 0.00375
    assert t27.motivation_max_pct == 10.0
    assert t27.motivation_bonus is False
    assert t27.expected_return_by_forward_temp == [[50.0, 42.0], [70.0, 32.0]]

    # Dynamic supply-temp curve interpolation and clamping
    curve = t26.expected_return_by_forward_temp
    assert expected_return_from_forward_temp(45.0, curve) == 42.0
    assert expected_return_from_forward_temp(50.0, curve) == 42.0
    assert expected_return_from_forward_temp(60.0, curve) == 37.0
    assert expected_return_from_forward_temp(64.0, curve) == 35.0
    assert expected_return_from_forward_temp(70.0, curve) == 32.0
    assert expected_return_from_forward_temp(80.0, curve) == 32.0

    # Penalty-only + 10% max cap via estimate_variable_costs
    below_target = estimate_variable_costs(
        price_dkk_per_kwh=t26.price_dkk_per_kwh,
        bonus_temp=t26.bonus_temp,
        penalty_temp=t26.penalty_temp,
        motivation_rate=t26.motivation_dkk_per_kwh_per_k,
        current_return_temp=33.0,
        daily={"days": {"1": 50.0}, "latest_complete": True, "month": "Jun"},
        monthly_cur_year={"Jun": 50.0},
        return_temp_monthly={"Jun": 33.0},
        today=date(2026, 6, 15),
        max_pct=t26.motivation_max_pct,
        allow_bonus=t26.motivation_bonus,
        annual_fixed_fee_dkk=t26.annual_fixed_fee_dkk,
    )
    assert below_target["adjustment_pct"] == 0.0
    assert below_target["excludes_fixed_fees"] is True

    moderate_penalty = estimate_variable_costs(
        price_dkk_per_kwh=t26.price_dkk_per_kwh,
        bonus_temp=t26.bonus_temp,
        penalty_temp=t26.penalty_temp,
        motivation_rate=t26.motivation_dkk_per_kwh_per_k,
        current_return_temp=41.0,  # +4 °C * 0.00375 = +0.015 kr./kWh
        daily={"days": {"1": 50.0}, "latest_complete": True, "month": "Jun"},
        monthly_cur_year={"Jun": 50.0},
        return_temp_monthly={"Jun": 41.0},
        today=date(2026, 6, 15),
        max_pct=t26.motivation_max_pct,
        allow_bonus=t26.motivation_bonus,
    )
    assert moderate_penalty["effective_price_dkk_per_kwh"] == round(0.59625 + 4 * 0.00375, 4)
    assert moderate_penalty["adjustment_pct"] > 0.0

    capped_penalty = estimate_variable_costs(
        price_dkk_per_kwh=t26.price_dkk_per_kwh,
        bonus_temp=t26.bonus_temp,
        penalty_temp=t26.penalty_temp,
        motivation_rate=t26.motivation_dkk_per_kwh_per_k,
        current_return_temp=65.0,  # +28 °C would exceed 10 % cap
        daily={"days": {"1": 50.0}, "latest_complete": True, "month": "Jun"},
        monthly_cur_year={"Jun": 50.0},
        return_temp_monthly={"Jun": 65.0},
        today=date(2026, 6, 15),
        max_pct=t26.motivation_max_pct,
        allow_bonus=t26.motivation_bonus,
    )
    assert capped_penalty["adjustment_pct"] == 10.0

    # Opt-in heated area + meter fee resolution
    with_area = resolve_tariff(
        _entry(
            options={
                CONF_HEATED_AREA_M2: 140.0,
                CONF_FIXED_FEE_DKK_PER_YEAR: 875.0,
            },
            data={"utility_id": "energi-ikast"},
        ),
        today=date(2026, 6, 1),
        utilities=utilities,
    )
    assert with_area.annual_fixed_fee_dkk == 4375.0
    with_area_est = estimate_variable_costs(
        price_dkk_per_kwh=with_area.price_dkk_per_kwh,
        bonus_temp=with_area.bonus_temp,
        penalty_temp=with_area.penalty_temp,
        motivation_rate=with_area.motivation_dkk_per_kwh_per_k,
        current_return_temp=33.0,
        daily={"days": {"1": 50.0}, "latest_complete": True, "month": "Jun"},
        monthly_cur_year={"Jun": 50.0},
        return_temp_monthly={"Jun": 33.0},
        today=date(2026, 6, 15),
        max_pct=with_area.motivation_max_pct,
        allow_bonus=with_area.motivation_bonus,
        annual_fixed_fee_dkk=with_area.annual_fixed_fee_dkk,
    )
    assert with_area_est["excludes_fixed_fees"] is False
    assert with_area_est["annual_fixed_fee_dkk"] == 4375.0


def test_bundled_utilities_json_all_69_have_tariffs_and_spot_checks() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    assert len(utilities) == 104
    with_tariffs = [u for u in utilities if u.get("tariffs")]
    assert len(with_tariffs) == len(utilities) == 104
    assert len({u["id"] for u in utilities}) == 104

    backends = {}
    for u in utilities:
        b = u.get("backend")
        backends[b] = backends.get(b, 0) + 1
        for t in u["tariffs"]:
            assert t["price_dkk_per_kwh"] > 0, u["id"]
            assert str(t.get("source", "")).startswith("https://"), u["id"]
    assert backends == {
        "kmd": 20,
        "eforsyning": 76,
        "wattson": 4,
        "webtools": 1,
        "verdo": 2,
        "forsyningonline": 1,
    }

    by_id = {u["id"]: u for u in utilities}
    assert "hoje-taastrup-fjernvarme" not in by_id
    assert by_id["envafors"]["portal_url"] == "https://www.envafors.dk/slagelse/selvbetjening/min-side"
    assert by_id["envafors"]["status"] == "confirmed"
    assert by_id["envafors"]["tier"] == "confirmed"

    # nykobing-sj migrated from kmd candidate to verified eforsyning
    ny = by_id["nykobing-sj"]
    assert ny["backend"] == "eforsyning"
    assert ny["portal_url"] == "https://eforsyning.dk/nsfv/"
    assert ny["eforsyning_supplier_id"] == "17086977-7E29-4199-917D-1A76641671BC"

    enva = resolve_tariff(
        _entry(data={"utility_id": "envafors"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert enva.price_dkk_per_kwh == 0.67125
    assert enva.price_dkk_per_m3 == 4.0
    assert enva.fixed_fee_dkk_per_m2_year == 27.13
    assert enva.suggested_fixed_fee_dkk_per_year == 828.75

    sonfor_meta = {u["id"]: u for u in utilities}["sonfor-varme"]
    assert sonfor_meta["status"] == "confirmed"
    assert sonfor_meta["tier"] == "confirmed"
    sonfor_26 = resolve_tariff(
        _entry(data={"utility_id": "sonfor-varme"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert sonfor_26.price_dkk_per_kwh == 0.845
    assert sonfor_26.fixed_fee_dkk_per_m2_year == 55.0

    sonfor_27 = resolve_tariff(
        _entry(data={"utility_id": "sonfor-varme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert sonfor_27.price_dkk_per_kwh == 0.8875
    assert sonfor_27.fixed_fee_dkk_per_m2_year == 56.38

    koge_26 = resolve_tariff(
        _entry(data={"utility_id": "koge-fjernvarme"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    guld_26 = resolve_tariff(
        _entry(data={"utility_id": "guldborgsund-forsyning"}),
        today=date(2026, 12, 19),
        utilities=utilities,
    )
    assert guld_26.price_dkk_per_kwh == 0.562
    assert guld_26.price_dkk_per_m3 == 2.34
    assert guld_26.fixed_fee_dkk_per_m2_year == 30.27
    assert guld_26.suggested_fixed_fee_dkk_per_year == 260.67
    guld_27 = resolve_tariff(
        _entry(data={"utility_id": "guldborgsund-forsyning"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert guld_27.price_dkk_per_kwh == 0.572
    assert guld_27.price_dkk_per_m3 == 2.38
    assert guld_27.fixed_fee_dkk_per_m2_year == 22.27
    assert guld_27.suggested_fixed_fee_dkk_per_year == 267.5
    assert koge_26.price_dkk_per_kwh == 0.87417
    assert koge_26.fixed_fee_dkk_per_m2_year == 37.83

    koge_27 = resolve_tariff(
        _entry(data={"utility_id": "koge-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert koge_27.price_dkk_per_kwh == 0.95841
    assert koge_27.fixed_fee_dkk_per_m2_year == 40.45

    # 4 new 2027 additions (+ soroe 2026 fixed m2)
    beof_27 = resolve_tariff(
        _entry(data={"utility_id": "beof"}), today=date(2027, 2, 1), utilities=utilities
    )
    assert beof_27.price_dkk_per_kwh == 0.7421
    assert beof_27.fixed_fee_dkk_per_m2_year == 52.3
    assert beof_27.suggested_fixed_fee_dkk_per_year == 2897.0

    soroe_26 = resolve_tariff(
        _entry(data={"utility_id": "soroe-fjernvarme"}), today=date(2026, 11, 27), utilities=utilities
    )
    assert soroe_26.fixed_fee_dkk_per_m2_year == 35.96
    soroe_27 = resolve_tariff(
        _entry(data={"utility_id": "soroe-fjernvarme"}), today=date(2027, 2, 1), utilities=utilities
    )
    assert soroe_27.price_dkk_per_kwh == 0.94875
    assert soroe_27.fixed_fee_dkk_per_m2_year == 46.82

    frh_27 = resolve_tariff(
        _entry(data={"utility_id": "frederikshavn-forsyning"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert frh_27.price_dkk_per_kwh == 0.9625

    hadsund_27 = resolve_tariff(
        _entry(data={"utility_id": "hadsund-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert hadsund_27.price_dkk_per_kwh == 0.69

    # Spot-check all 22 newly added utilities
    expected_new_2026 = {
        "frederiksberg-forsyning": 0.62426,
        "silkeborg-forsyning": 0.855,
        "bronderslev-forsyning": 0.75825,
        "lolland-forsyning": 0.445,
        "halsnaes-forsyning": 0.83,
        "kerteminde-forsyning": 0.642,
        "viborg-varme": 0.79,
        "naestved-fjernvarme": 0.69938,
        "svendborg-fjernvarme": 0.735,
        "gentofte-fjernvarme": 0.33436,
        "gladsaxe-fjernvarme": 0.37745,
        "norfors-fjernvarme": 0.93758,
        "greve-fjernvarme": 0.3375,
        "rodovre-fjernvarme": 0.78,
        "brondby-fjernvarme": 0.488,
        "taarnby-forsyning": 0.47813,
        "skive-fjernvarme": 0.785,
        "haderslev-fjernvarme": 0.66575,
        "aabenraa-fjernvarme": 0.511,
        "skanderborg-horning-fjernvarme": 0.5825,
        "vordingborg-fjernvarme": 0.96,
        "hobro-varmevaerk": 0.79144,
    }
    for uid, exp_price in expected_new_2026.items():
        res = resolve_tariff(
            _entry(data={"utility_id": uid}),
            today=date(2026, 11, 27),
            utilities=utilities,
        )
        assert res.price_dkk_per_kwh == exp_price, uid

    # Specific rules on new utilities
    frb = resolve_tariff(
        _entry(data={"utility_id": "frederiksberg-forsyning"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert frb.motivation_bonus is False
    assert frb.penalty_temp == 50.0

    frb27 = resolve_tariff(
        _entry(data={"utility_id": "frederiksberg-forsyning"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert frb27.price_dkk_per_kwh == 0.61716
    assert frb27.fixed_fee_dkk_per_m2_year == 27.5
    assert frb27.motivation_bonus is False
    assert frb27.penalty_temp == 50.0

    hnf = resolve_tariff(
        _entry(data={"utility_id": "halsnaes-forsyning"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert hnf.motivation_bonus is False
    assert hnf.penalty_temp == 40.0
    assert hnf.expected_return_by_forward_temp and [65.0, 40.0] in hnf.expected_return_by_forward_temp

    silk_jan27 = resolve_tariff(
        _entry(data={"utility_id": "silkeborg-forsyning"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert silk_jan27.price_dkk_per_kwh == 0.855
    silk_feb27 = resolve_tariff(
        _entry(data={"utility_id": "silkeborg-forsyning"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert silk_feb27.price_dkk_per_kwh == 1.04

    ny_feb27 = resolve_tariff(
        _entry(data={"utility_id": "nykobing-sj"}),
        today=date(2027, 2, 15),
        utilities=utilities,
    )
    assert ny_feb27.price_dkk_per_kwh == 0.56
    ny_mar27 = resolve_tariff(
        _entry(data={"utility_id": "nykobing-sj"}),
        today=date(2027, 3, 1),
        utilities=utilities,
    )
    assert ny_mar27.price_dkk_per_kwh == 0.94

    vib_27 = resolve_tariff(
        _entry(data={"utility_id": "viborg-varme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert vib_27.price_dkk_per_kwh == 0.809
    assert vib_27.motivation_max_pct == 25.0


def test_asymmetric_motivation_rates_and_suggested_fixed_fee_year() -> None:
    from kmd_easy_energy.const import (
        CONF_FIXED_FEE_DKK_PER_YEAR,
        CONF_MOTIVATION_DKK_PER_KWH_PER_K,
        CONF_MOTIVATION_PCT_PER_K,
        CONF_PRICE_DKK_PER_KWH,
    )
    from kmd_easy_energy.insights import estimate_variable_costs, motivation_dkk_per_kwh
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()

    # 1. Fixed DKK/kWh/K asymmetry + 2026->2027 transition (synthetic utility)
    asym_utilities = [
        {
            "id": "synthetic-asym-varme",
            "tariffs": [
                {
                    "year": 2026,
                    "effective_from": "2026-01-01",
                    "price_dkk_per_kwh": 0.6925,
                    "fixed_fee_dkk_per_m2_year": 36.52,
                    "motivation_dkk_per_kwh_per_k": 0.01076,
                    "motivation_bonus_dkk_per_kwh_per_k": 0.00538,
                    "bonus_temp": 41.0,
                    "penalty_temp": 41.0,
                    "fixed_fee_dkk_per_year": 1567.5,
                },
                {
                    "year": 2027,
                    "effective_from": "2027-01-01",
                    "price_dkk_per_kwh": 0.71625,
                    "fixed_fee_dkk_per_m2_year": 37.71,
                    "motivation_dkk_per_kwh_per_k": 0.01113,
                    "motivation_bonus": False,
                    "bonus_temp": 0.0,
                    "penalty_temp": 41.0,
                    "fixed_fee_dkk_per_year": 1618.75,
                },
            ],
        }
    ]
    asym_26 = resolve_tariff(
        _entry(data={"utility_id": "synthetic-asym-varme"}),
        today=date(2026, 11, 27),
        utilities=asym_utilities,
    )
    assert asym_26.price_dkk_per_kwh == 0.6925
    assert asym_26.fixed_fee_dkk_per_m2_year == 36.52
    assert asym_26.motivation_dkk_per_kwh_per_k == 0.01076
    assert asym_26.motivation_bonus_dkk_per_kwh_per_k == 0.00538
    assert asym_26.motivation_penalty_dkk_per_kwh_per_k == 0.01076
    assert asym_26.bonus_temp == 41.0
    assert asym_26.penalty_temp == 41.0
    assert asym_26.motivation_bonus is True
    assert asym_26.suggested_fixed_fee_dkk_per_year == 1567.5
    assert asym_26.fixed_fee_dkk_per_year is None
    assert asym_26.annual_fixed_fee_dkk == 0.0

    asym_27 = resolve_tariff(
        _entry(data={"utility_id": "synthetic-asym-varme"}),
        today=date(2027, 2, 1),
        utilities=asym_utilities,
    )
    assert asym_27.price_dkk_per_kwh == 0.71625
    assert asym_27.fixed_fee_dkk_per_m2_year == 37.71
    assert asym_27.motivation_dkk_per_kwh_per_k == 0.01113
    assert asym_27.motivation_bonus is False
    assert asym_27.bonus_temp == 0.0
    assert asym_27.penalty_temp == 41.0

    bonus_adj = motivation_dkk_per_kwh(
        39.0,
        asym_26.bonus_temp,
        asym_26.penalty_temp,
        asym_26.motivation_dkk_per_kwh_per_k,
        bonus_rate=asym_26.motivation_bonus_dkk_per_kwh_per_k,
        penalty_rate=asym_26.motivation_penalty_dkk_per_kwh_per_k,
    )
    penalty_adj = motivation_dkk_per_kwh(
        43.0,
        asym_26.bonus_temp,
        asym_26.penalty_temp,
        asym_26.motivation_dkk_per_kwh_per_k,
        bonus_rate=asym_26.motivation_bonus_dkk_per_kwh_per_k,
        penalty_rate=asym_26.motivation_penalty_dkk_per_kwh_per_k,
    )
    assert bonus_adj == -0.01076
    assert penalty_adj == 0.02152

    # User motivation override forces symmetric rates and clears asymmetric split
    asym_ovr = resolve_tariff(
        _entry(
            data={"utility_id": "synthetic-asym-varme"},
            options={
                CONF_MOTIVATION_DKK_PER_KWH_PER_K: 0.02,
                CONF_FIXED_FEE_DKK_PER_YEAR: 1567.5,
            },
        ),
        today=date(2026, 11, 27),
        utilities=asym_utilities,
    )
    assert asym_ovr.motivation_bonus_dkk_per_kwh_per_k == 0.02
    assert asym_ovr.motivation_penalty_dkk_per_kwh_per_k == 0.02
    assert asym_ovr.annual_fixed_fee_dkk == 1567.5

    # 2. Percentage asymmetry + price scaling: Sønderborg (-1% bonus / +0.5% penalty)
    sond_scaled = resolve_tariff(
        _entry(
            data={"utility_id": "sonderborg-varme"},
            options={CONF_PRICE_DKK_PER_KWH: 1.0},
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert sond_scaled.motivation_bonus_pct_per_k == 1.0
    assert sond_scaled.motivation_penalty_pct_per_k == 0.5
    assert sond_scaled.motivation_bonus_dkk_per_kwh_per_k == 0.01
    assert sond_scaled.motivation_penalty_dkk_per_kwh_per_k == 0.005

    sond_pct_ovr = resolve_tariff(
        _entry(
            data={"utility_id": "sonderborg-varme"},
            options={CONF_PRICE_DKK_PER_KWH: 1.0, CONF_MOTIVATION_PCT_PER_K: 2.0},
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert sond_pct_ovr.motivation_bonus_pct_per_k == 2.0
    assert sond_pct_ovr.motivation_penalty_pct_per_k == 2.0
    assert sond_pct_ovr.motivation_bonus_dkk_per_kwh_per_k == 0.02
    assert sond_pct_ovr.motivation_penalty_dkk_per_kwh_per_k == 0.02

    # 3. Hvide Sande (-3% bonus / +12% penalty) in estimate_variable_costs
    hs = resolve_tariff(
        _entry(data={"utility_id": "hvide-sande-fjernvarme"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert hs.motivation_bonus_pct_per_k == 3.0
    assert hs.motivation_penalty_pct_per_k == 12.0
    est = estimate_variable_costs(
        price_dkk_per_kwh=hs.price_dkk_per_kwh,
        bonus_temp=35.0,
        penalty_temp=40.0,
        motivation_rate=hs.motivation_dkk_per_kwh_per_k,
        current_return_temp=42.0,
        daily=None,
        monthly_cur_year={"Jan": 1000.0},
        return_temp_monthly={"Jan": 42.0},
        today=date(2026, 11, 27),
        bonus_rate=hs.motivation_bonus_dkk_per_kwh_per_k,
        penalty_rate=hs.motivation_penalty_dkk_per_kwh_per_k,
    )
    # Base 0.0125 + 2 °C * (12% * 0.0125 = 0.0015) = 0.0155 DKK/kWh -> 1000 * 0.0155 = 16 kr
    assert est["effective_price_dkk_per_kwh"] == 0.0155
    assert est["monthly_dkk"]["Jan"] == 16


def test_bundled_utilities_json_has_vestforsyning_confirmed_and_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    vest = by_id["vestforsyning"]
    assert vest["status"] == "confirmed"
    assert vest["tier"] == "confirmed"

    t26 = resolve_tariff(
        _entry(data={"utility_id": "vestforsyning"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert t26.price_dkk_per_kwh == 0.67375
    assert t26.fixed_fee_dkk_per_m2_year == 20.4
    assert t26.motivation_dkk_per_kwh_per_k == 0.00375

    t27 = resolve_tariff(
        _entry(data={"utility_id": "vestforsyning"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert t27.price_dkk_per_kwh == 0.70125
    assert t27.fixed_fee_dkk_per_m2_year == 21.2125
    assert t27.motivation_dkk_per_kwh_per_k == 0.00375


def test_bundled_utilities_json_has_grenaa_2026_tariff_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    grenaa = by_id["grenaa-varmevaerk"]
    assert grenaa["status"] == "confirmed"
    assert grenaa["tier"] == "confirmed"
    assert grenaa["eforsyning_supplier_id"] == "BE112409-C45D-4E63-BFF6-1C4E8F9ED990"
    assert grenaa["portal_url"] == "https://eforsyning.dk/grenaa-varmevaerk/"

    t = published_tariff("grenaa-varmevaerk", 2026, utilities)
    assert t is not None
    assert t["price_dkk_per_kwh"] == 0.39
    assert t["fixed_fee_dkk_per_m2_year"] == 28.25
    assert t["fixed_fee_dkk_per_year"] == 975.0
    assert t["motivation_pct_per_k"] == 1.0
    assert t["bonus_temp"] == 32.0
    assert t["penalty_temp"] == 35.0
    assert t["source"].startswith("https://grenaa-varmevaerk.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "be112409-c45d-4e63-bff6-1c4e8f9ed990",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "grenaa-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/grenaa-varmevaerk",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "grenaa-varmevaerk"

    resolved = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/grenaa-varmevaerk/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved.utility_id == "grenaa-varmevaerk"
    assert resolved.price_dkk_per_kwh == 0.39
    assert resolved.fixed_fee_dkk_per_m2_year == 28.25
    assert resolved.suggested_fixed_fee_dkk_per_year == 975.0
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_dkk_per_kwh_per_k == round(0.39 * 0.01, 6)
    assert resolved.bonus_temp == 32.0
    assert resolved.penalty_temp == 35.0


def test_bundled_utilities_json_has_vinderup_2026_2027_tariffs_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    vinderup = by_id["vinderup-varmevaerk"]
    assert vinderup["status"] == "confirmed"
    assert vinderup["tier"] == "confirmed"
    assert vinderup["eforsyning_supplier_id"] == "C0584E30-4F38-4774-B32E-7F6E6AFCCA35"
    assert vinderup["portal_url"] == "https://eforsyning.dk/vinderupvarme/"

    t26 = published_tariff("vinderup-varmevaerk", 2026, utilities)
    assert t26 is not None
    assert t26["price_dkk_per_kwh"] == 0.5
    assert t26["fixed_fee_dkk_per_m2_year"] == 22.38
    assert t26["fixed_fee_dkk_per_year"] == 750.0
    assert t26["motivation_dkk_per_kwh_per_k"] == 0.00625
    assert t26["bonus_temp"] == 30.0
    assert t26["penalty_temp"] == 35.0
    assert t26["source"].startswith("https://vinderupvarme.dk/")

    t27 = published_tariff("vinderup-varmevaerk", 2027, utilities)
    assert t27 is not None
    assert t27["price_dkk_per_kwh"] == 0.575
    assert t27["fixed_fee_dkk_per_m2_year"] == 22.38
    assert t27["fixed_fee_dkk_per_year"] == 750.0
    assert t27["motivation_dkk_per_kwh_per_k"] == 0.00625
    assert t27["bonus_temp"] == 30.0
    assert t27["penalty_temp"] == 35.0
    assert t27["source"].startswith("https://vinderupvarme.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "c0584e30-4f38-4774-b32e-7f6e6afcca35",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "vinderup-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/vinderupvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "vinderup-varmevaerk"

    r26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/vinderupvarme/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r26.utility_id == "vinderup-varmevaerk"
    assert r26.price_dkk_per_kwh == 0.5
    assert r26.fixed_fee_dkk_per_m2_year == 22.38
    assert r26.suggested_fixed_fee_dkk_per_year == 750.0
    assert r26.motivation_dkk_per_kwh_per_k == 0.00625
    assert r26.bonus_temp == 30.0
    assert r26.penalty_temp == 35.0

    r27 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/vinderupvarme/",
            },
        ),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r27.utility_id == "vinderup-varmevaerk"
    assert r27.price_dkk_per_kwh == 0.575
    assert r27.fixed_fee_dkk_per_m2_year == 22.38
    assert r27.suggested_fixed_fee_dkk_per_year == 750.0
    assert r27.motivation_dkk_per_kwh_per_k == 0.00625
    assert r27.bonus_temp == 30.0
    assert r27.penalty_temp == 35.0


def test_bundled_utilities_json_has_marstal_2026_tariff_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    marstal = by_id["marstal-fjernvarme"]
    assert marstal["status"] == "confirmed"
    assert marstal["tier"] == "confirmed"
    assert marstal["eforsyning_supplier_id"] == "6BC25F8C-370A-40AB-9971-603C31AEDCA8"
    assert marstal["portal_url"] == "https://www.solarmarstal.dk/eforsyning/"

    t26 = published_tariff("marstal-fjernvarme", 2026, utilities)
    assert t26 is not None
    assert t26["price_dkk_per_kwh"] == 0.88
    assert t26["fixed_fee_dkk_per_year"] == 500.0
    assert t26.get("fixed_fee_dkk_per_m2_year") is None
    assert t26["source"].startswith("https://solarmarstal.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "6bc25f8c-370a-40ab-9971-603c31aedca8",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "marstal-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://www.solarmarstal.dk/eforsyning",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "marstal-fjernvarme"

    resolved = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://www.solarmarstal.dk/eforsyning/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved.utility_id == "marstal-fjernvarme"
    assert resolved.price_dkk_per_kwh == 0.88
    assert resolved.fixed_fee_dkk_per_m2_year is None
    assert resolved.suggested_fixed_fee_dkk_per_year == 500.0
    assert resolved.motivation_mode == "cooling"
    assert resolved.cooling_min_temp == 30.0
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_max_pct == 10.0
    assert resolved.motivation_dkk_per_kwh_per_k == 0.0088
    assert resolved.motivation_bonus is False


def test_bundled_utilities_json_has_silkeborg_confirmed_and_spjald_2026_2027_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    silkeborg = by_id["silkeborg-forsyning"]
    assert silkeborg["status"] == "confirmed"
    assert silkeborg["tier"] == "confirmed"

    spjald = by_id["spjald-fjernvarme"]
    assert spjald["status"] == "confirmed"
    assert spjald["tier"] == "confirmed"
    assert spjald["eforsyning_supplier_id"] == "B9B79876-4611-4549-933D-93A321AE1AEC"
    assert spjald["portal_url"] == "https://eforsyning.dk/spjaldvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "b9b79876-4611-4549-933d-93a321ae1aec",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "spjald-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/spjaldvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "spjald-fjernvarme"

    r_nov = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/spjaldvarme/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r_nov.utility_id == "spjald-fjernvarme"
    assert r_nov.price_dkk_per_kwh == 0.9125
    assert r_nov.fixed_fee_dkk_per_m2_year == 37.5
    assert r_nov.suggested_fixed_fee_dkk_per_year == 1875.0
    assert r_nov.motivation_dkk_per_kwh_per_k is None

    r_dec = resolve_tariff(
        _entry(data={"utility_id": "spjald-fjernvarme"}),
        today=date(2026, 12, 1),
        utilities=utilities,
    )
    assert r_dec.price_dkk_per_kwh == 1.0
    assert r_dec.fixed_fee_dkk_per_m2_year == 37.5
    assert r_dec.suggested_fixed_fee_dkk_per_year == 1875.0

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "spjald-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 1.0
    assert r_27.fixed_fee_dkk_per_m2_year == 37.5
    assert r_27.suggested_fixed_fee_dkk_per_year == 1875.0


def test_odder_forsyning_confirmed_2026_2027_and_dynamic_curve() -> None:
    from kmd_easy_energy.tariff import (
        expected_return_from_forward_temp,
        load_utilities,
        match_utility_for_entry,
    )

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    odder = by_id["odder-forsyning"]
    assert odder["status"] == "confirmed"
    assert odder["tier"] == "confirmed"
    assert odder["eforsyning_supplier_id"] == "ACD7B9D3-E7FA-41DF-A4C1-3E459AD74660"
    assert odder["portal_url"] == "https://eforsyning.dk/odderforsyningsselskab-varme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "acd7b9d3-e7fa-41df-a4c1-3e459ad74660",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "odder-forsyning"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/odderforsyningsselskab-varme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "odder-forsyning"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/odderforsyningsselskab-varme/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r_26.utility_id == "odder-forsyning"
    assert r_26.price_dkk_per_kwh == 0.8625
    assert r_26.fixed_fee_dkk_per_m2_year == 22.5
    assert r_26.suggested_fixed_fee_dkk_per_year == 1250.0
    assert r_26.motivation_pct_per_k == 3.0
    assert r_26.motivation_bonus is False
    assert r_26.bonus_temp == 0.0
    assert r_26.penalty_temp == 35.0
    assert r_26.motivation_dkk_per_kwh_per_k == round(0.8625 * 0.03, 6)

    curve = r_26.expected_return_by_forward_temp
    assert curve is not None
    assert expected_return_from_forward_temp(62.0, curve) == 35.0
    assert expected_return_from_forward_temp(58.0, curve) == 36.0
    assert expected_return_from_forward_temp(50.0, curve) == 40.0

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "odder-forsyning"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 0.9225
    assert r_27.fixed_fee_dkk_per_m2_year == 22.5
    assert r_27.suggested_fixed_fee_dkk_per_year == 1250.0
    assert r_27.motivation_pct_per_k == 3.0
    assert r_27.motivation_bonus is False


def test_hammel_fjernvarme_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    hammel = by_id["hammel-fjernvarme"]
    assert hammel["status"] == "confirmed"
    assert hammel["tier"] == "confirmed"
    assert hammel["eforsyning_supplier_id"] == "F97D7E2D-EB87-4122-A01F-44244527317A"
    assert hammel["portal_url"] == "https://eforsyning.dk/hammelfjernvarme/"

    t26 = published_tariff("hammel-fjernvarme", 2026, utilities)
    assert t26 is not None
    assert t26["price_dkk_per_kwh"] == 0.59375
    assert t26["fixed_fee_dkk_per_m2_year"] == 28.75
    assert t26["fixed_fee_dkk_per_year"] == 1375.0
    assert t26["source"].startswith("https://hammelfjernvarme.dk/")

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "f97d7e2d-eb87-4122-a01f-44244527317a",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "hammel-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/hammelfjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "hammel-fjernvarme"

    resolved = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/hammelfjernvarme/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved.utility_id == "hammel-fjernvarme"
    assert resolved.price_dkk_per_kwh == 0.59375
    assert resolved.fixed_fee_dkk_per_m2_year == 28.75
    assert resolved.suggested_fixed_fee_dkk_per_year == 1375.0
    assert resolved.motivation_mode == "cooling"
    assert resolved.cooling_min_temp == 25.0
    assert resolved.motivation_dkk_per_kwh_per_k == 0.00889
    assert resolved.motivation_bonus is False


def test_bronderslev_forsyning_confirmed_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    bronderslev = by_id["bronderslev-forsyning"]
    assert bronderslev["status"] == "confirmed"
    assert bronderslev["tier"] == "confirmed"

    resolved = resolve_tariff(
        _entry(data={"utility_id": "bronderslev-forsyning"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved.utility_id == "bronderslev-forsyning"
    assert resolved.price_dkk_per_kwh == 0.75825
    assert resolved.fixed_fee_dkk_per_m2_year == 18.35
    assert resolved.suggested_fixed_fee_dkk_per_year == 918.75
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_bonus is False
    assert resolved.bonus_temp == 0.0
    assert resolved.penalty_temp == 30.0
    assert resolved.motivation_dkk_per_kwh_per_k == round(0.75825 * 0.01, 6)


def test_greve_fjernvarme_confirmed_2026_and_2027_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    greve = by_id["greve-fjernvarme"]
    assert greve["status"] == "confirmed"
    assert greve["tier"] == "confirmed"

    resolved_2026 = resolve_tariff(
        _entry(data={"utility_id": "greve-fjernvarme"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved_2026.utility_id == "greve-fjernvarme"
    assert resolved_2026.price_dkk_per_kwh == 0.3375
    assert resolved_2026.price_dkk_per_m3 == 6.48
    assert resolved_2026.fixed_fee_dkk_per_m2_year == 35.39
    assert resolved_2026.suggested_fixed_fee_dkk_per_year == 375.0

    resolved_2027 = resolve_tariff(
        _entry(data={"utility_id": "greve-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert resolved_2027.utility_id == "greve-fjernvarme"
    assert resolved_2027.price_dkk_per_kwh == 0.3825
    assert resolved_2027.price_dkk_per_m3 == 6.85
    assert resolved_2027.fixed_fee_dkk_per_m2_year == 35.39
    assert resolved_2027.suggested_fixed_fee_dkk_per_year == 600.0


def test_viborg_varme_and_aalestrup_norager_confirmed_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    viborg = by_id["viborg-varme"]
    assert viborg["status"] == "confirmed"
    assert viborg["tier"] == "confirmed"
    assert viborg["eforsyning_supplier_id"] == "074B5C36-0756-4BFF-A6F3-E694532776BA"
    assert viborg["portal_url"] == "https://eforsyning.dk/viborg/"

    v26 = resolve_tariff(
        _entry(data={"utility_id": "viborg-varme"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert v26.utility_id == "viborg-varme"
    assert v26.price_dkk_per_kwh == 0.79
    assert v26.fixed_fee_dkk_per_m2_year == 29.75
    assert v26.suggested_fixed_fee_dkk_per_year == 665.0
    assert v26.motivation_pct_per_k == 1.0
    assert v26.motivation_max_pct == 25.0

    v27 = resolve_tariff(
        _entry(data={"utility_id": "viborg-varme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert v27.utility_id == "viborg-varme"
    assert v27.price_dkk_per_kwh == 0.809
    assert v27.fixed_fee_dkk_per_m2_year == 27.88
    assert v27.suggested_fixed_fee_dkk_per_year == 665.0
    assert v27.motivation_pct_per_k == 1.0
    assert v27.motivation_max_pct == 25.0

    aalestrup = by_id["aalestrup-norager-energi"]
    assert aalestrup["status"] == "confirmed"
    assert aalestrup["tier"] == "confirmed"
    assert aalestrup["eforsyning_supplier_id"] == "5AE1507E-D219-49F4-95FB-C87338FC67A0"
    assert aalestrup["portal_url"] == "https://eforsyning.dk/an-energi-varme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "5ae1507e-d219-49f4-95fb-c87338fc67a0",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "aalestrup-norager-energi"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/an-energi-varme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "aalestrup-norager-energi"

    a_70 = resolve_tariff(
        _entry(data={"utility_id": "aalestrup-norager-energi"}),
        today=date(2026, 11, 27),
        utilities=utilities,
        forward_temp=70.0,
    )
    assert a_70.utility_id == "aalestrup-norager-energi"
    assert a_70.price_dkk_per_kwh == 0.4775
    assert a_70.fixed_fee_dkk_per_m2_year == 20.63
    assert a_70.suggested_fixed_fee_dkk_per_year == 725.0
    assert a_70.motivation_pct_per_k == 1.0
    assert a_70.motivation_max_pct == 15.0
    assert a_70.motivation_bonus is True
    assert a_70.bonus_temp == 31.0
    assert a_70.penalty_temp == 31.0

    a_55 = resolve_tariff(
        _entry(data={"utility_id": "aalestrup-norager-energi"}),
        today=date(2026, 11, 27),
        utilities=utilities,
        forward_temp=55.0,
    )
    assert a_55.bonus_temp == 39.0
    assert a_55.penalty_temp == 39.0

    a_82 = resolve_tariff(
        _entry(data={"utility_id": "aalestrup-norager-energi"}),
        today=date(2026, 11, 27),
        utilities=utilities,
        forward_temp=82.0,
    )
    assert a_82.bonus_temp == 25.0
    assert a_82.penalty_temp == 25.0


def test_aabenraa_fjernvarme_confirmed_2026_and_2027_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    aabenraa = by_id["aabenraa-fjernvarme"]
    assert aabenraa["status"] == "confirmed"
    assert aabenraa["tier"] == "confirmed"
    assert aabenraa["eforsyning_supplier_id"] == "36793E9C-71E7-4DD5-B386-654FEEEEDB21"
    assert aabenraa["portal_url"] == "https://eforsyning.dk/aabenraa-fjernvarme/"

    for check_date in (date(2026, 11, 27), date(2027, 2, 1)):
        res = resolve_tariff(
            _entry(data={"utility_id": "aabenraa-fjernvarme"}),
            today=check_date,
            utilities=utilities,
        )
        assert res.utility_id == "aabenraa-fjernvarme"
        assert res.price_dkk_per_kwh == 0.511
        assert res.fixed_fee_dkk_per_m2_year == 12.5
        assert res.suggested_fixed_fee_dkk_per_year == 750.0
        assert res.motivation_pct_per_k == 1.0
        assert res.motivation_bonus is False
        assert res.bonus_temp == 0.0
        assert res.penalty_temp == 40.0

    for fwd, expected_ret in ((50.0, 44.0), (60.0, 40.0), (70.0, 37.0), (75.0, 36.0)):
        res = resolve_tariff(
            _entry(data={"utility_id": "aabenraa-fjernvarme"}),
            today=date(2026, 11, 27),
            utilities=utilities,
            forward_temp=fwd,
        )
        assert res.bonus_temp == 0.0
        assert res.penalty_temp == expected_ret


def test_nyborg_forsyning_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    nyborg = by_id["nyborg-forsyning"]
    assert nyborg["backend"] == "kmd"
    assert nyborg["status"] == "confirmed"
    assert nyborg["tier"] == "confirmed"
    assert nyborg["portal_url"] == "https://minforsyning-2.kmd.dk/?plant=120&utility=0&plus=True"

    resolved = resolve_tariff(
        _entry(data={"utility_id": "nyborg-forsyning"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved.utility_id == "nyborg-forsyning"
    assert resolved.price_dkk_per_kwh == 0.75
    assert resolved.fixed_fee_dkk_per_m2_year == 16.0
    assert resolved.suggested_fixed_fee_dkk_per_year == 750.0
    assert resolved.motivation_dkk_per_kwh_per_k is None


def test_fjernvarme_horsens_confirmed_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    horsens = by_id["fjernvarme-horsens"]
    assert horsens["status"] == "confirmed"
    assert horsens["tier"] == "confirmed"

    resolved = resolve_tariff(
        _entry(data={"utility_id": "fjernvarme-horsens"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved.utility_id == "fjernvarme-horsens"
    assert resolved.price_dkk_per_kwh == 0.685
    assert resolved.fixed_fee_dkk_per_m2_year == 30.625
    assert resolved.suggested_fixed_fee_dkk_per_year == 825.0
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_max_pct == 35.0
    assert resolved.motivation_bonus is True
    assert resolved.bonus_temp == 37.0
    assert resolved.penalty_temp == 37.0

    for fwd, expected_ret in ((50.0, 40.0), (60.0, 37.0), (70.0, 34.0), (75.0, 33.0)):
        res = resolve_tariff(
            _entry(data={"utility_id": "fjernvarme-horsens"}),
            today=date(2026, 11, 27),
            utilities=utilities,
            forward_temp=fwd,
        )
        assert res.bonus_temp == expected_ret
        assert res.penalty_temp == expected_ret


def test_thisted_varmeforsyning_confirmed_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    thisted = by_id["thisted-varmeforsyning"]
    assert thisted["status"] == "confirmed"
    assert thisted["tier"] == "confirmed"

    resolved = resolve_tariff(
        _entry(data={"utility_id": "thisted-varmeforsyning"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert resolved.utility_id == "thisted-varmeforsyning"
    assert resolved.price_dkk_per_kwh == 0.65625
    assert resolved.fixed_fee_dkk_per_m2_year == 20.0
    assert resolved.suggested_fixed_fee_dkk_per_year == 750.0
    assert resolved.motivation_pct_per_k == 1.0
    assert resolved.motivation_bonus is False
    assert resolved.bonus_temp == 0.0
    assert resolved.penalty_temp == 40.0

    for fwd, expected_ret in (
        (55.0, 41.0),
        (60.0, 39.0),
        (70.0, 35.0),
        (75.0, 34.0),
        (79.0, 34.0),
        (80.0, 33.0),
    ):
        res = resolve_tariff(
            _entry(data={"utility_id": "thisted-varmeforsyning"}),
            today=date(2026, 11, 27),
            utilities=utilities,
            forward_temp=fwd,
        )
        assert res.bonus_temp == 0.0
        assert res.penalty_temp == expected_ret


def test_haslev_fjernvarme_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    haslev = by_id["haslev-fjernvarme"]
    assert haslev["status"] == "confirmed"
    assert haslev["tier"] == "confirmed"
    assert haslev["eforsyning_supplier_id"] == "7FDC9D76-21E2-40C8-BD62-F932DB4812E6"
    assert haslev["portal_url"] == "https://eforsyning.dk/haslev-fjernvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "7fdc9d76-21e2-40c8-bd62-f932db4812e6",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "haslev-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/haslev-fjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "haslev-fjernvarme"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/haslev-fjernvarme/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r_26.utility_id == "haslev-fjernvarme"
    assert r_26.price_dkk_per_kwh == 0.8613
    assert r_26.fixed_fee_dkk_per_m2_year == 33.64
    assert r_26.suggested_fixed_fee_dkk_per_year == 1237.5
    assert r_26.motivation_pct_per_k is None

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "haslev-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 0.8613
    assert r_27.motivation_pct_per_k == 1.0
    assert r_27.motivation_bonus is True
    assert r_27.bonus_temp == 38.0
    assert r_27.penalty_temp == 42.0


def test_lemvig_varmevaerk_confirmed_2026_curve_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    lemvig = by_id["lemvig-varmevaerk"]
    assert lemvig["status"] == "confirmed"
    assert lemvig["tier"] == "confirmed"
    assert lemvig["eforsyning_supplier_id"] == "AC3C048A-78F6-4EEC-8B0E-34C8724F8EC9"
    assert lemvig["portal_url"] == "https://eforsyning.dk/lemvig/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "ac3c048a-78f6-4eec-8b0e-34c8724f8ec9",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "lemvig-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/lemvig",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "lemvig-varmevaerk"

    r_base = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/lemvig/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r_base.utility_id == "lemvig-varmevaerk"
    assert r_base.price_dkk_per_kwh == 0.45
    assert r_base.fixed_fee_dkk_per_m2_year == 30.0
    assert r_base.suggested_fixed_fee_dkk_per_year == 2000.0
    assert r_base.motivation_pct_per_k == 1.5
    assert r_base.motivation_max_pct == 25.0
    assert r_base.motivation_bonus is False
    assert r_base.bonus_temp == 0.0
    assert r_base.penalty_temp == 35.0

    for fwd, expected_ret in [(60.0, 40.0), (64.0, 37.0), (66.0, 35.0), (70.0, 32.0), (72.0, 30.0)]:
        res = resolve_tariff(
            _entry(data={"utility_id": "lemvig-varmevaerk"}),
            today=date(2026, 11, 27),
            utilities=utilities,
            forward_temp=fwd,
        )
        assert res.bonus_temp == 0.0
        assert res.penalty_temp == expected_ret

    r_forv = resolve_tariff(
        _entry(data={"utility_id": "lemvig-varmevaerk"}),
        today=date(2026, 11, 27),
        utilities=utilities,
        expected_return_temp=34.2,
        forward_temp=70.0,
    )
    assert r_forv.bonus_temp == 0.0
    assert r_forv.penalty_temp == 34.2


def test_hornslet_gladsaxe_and_norfors_confirmed_tariffs_and_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    hornslet = by_id["hornslet-fjernvarme"]
    assert hornslet["status"] == "confirmed"
    assert hornslet["tier"] == "confirmed"
    assert hornslet["eforsyning_supplier_id"] == "CB473D79-8603-415A-9B45-2342F9765E36"
    assert hornslet["portal_url"] == "https://eforsyning.dk/hornslet-fjernvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "cb473d79-8603-415a-9b45-2342f9765e36",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "hornslet-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/hornslet-fjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "hornslet-fjernvarme"

    r_hornslet = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/hornslet-fjernvarme/",
            },
        ),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r_hornslet.utility_id == "hornslet-fjernvarme"
    assert r_hornslet.price_dkk_per_kwh == 0.94
    assert r_hornslet.fixed_fee_dkk_per_m2_year == 4.7
    assert r_hornslet.suggested_fixed_fee_dkk_per_year == 887.5

    gladsaxe = by_id["gladsaxe-fjernvarme"]
    assert gladsaxe["status"] == "confirmed"
    assert gladsaxe["tier"] == "confirmed"
    assert gladsaxe["eforsyning_supplier_id"] == "8CBCABDB-C971-4548-8D26-F35881640DE8"
    assert gladsaxe["portal_url"] == "https://eforsyning.dk/gladsaxe/"
    r_gladsaxe = resolve_tariff(
        _entry(data={"utility_id": "gladsaxe-fjernvarme"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r_gladsaxe.price_dkk_per_kwh == 0.37745
    assert r_gladsaxe.suggested_fixed_fee_dkk_per_year == 857.26
    assert r_gladsaxe.motivation_dkk_per_kwh_per_k == 0.00403
    assert r_gladsaxe.bonus_temp == 42.0
    assert r_gladsaxe.penalty_temp == 42.0

    norfors = by_id["norfors-fjernvarme"]
    assert norfors["status"] == "confirmed"
    assert norfors["tier"] == "confirmed"
    assert norfors["eforsyning_supplier_id"] == "44D82A4B-7C43-4838-A046-CDA86D8ED1CB"
    assert norfors["portal_url"] == "https://eforsyning.dk/norfors/"
    r_norfors_26 = resolve_tariff(
        _entry(data={"utility_id": "norfors-fjernvarme"}),
        today=date(2026, 11, 27),
        utilities=utilities,
    )
    assert r_norfors_26.price_dkk_per_kwh == 0.93758
    assert r_norfors_26.fixed_fee_dkk_per_m2_year == 52.66
    assert r_norfors_26.suggested_fixed_fee_dkk_per_year == 1269.35
    assert r_norfors_26.motivation_pct_per_k == 3.0
    assert r_norfors_26.motivation_bonus is False
    assert r_norfors_26.penalty_temp == 45.0

    r_norfors_27 = resolve_tariff(
        _entry(data={"utility_id": "norfors-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r_norfors_27.price_dkk_per_kwh == 0.99384


def test_holme_lundshoj_fjernvarme_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    holme = by_id["holme-lundshoj-fjernvarme"]
    assert holme["status"] == "confirmed"
    assert holme["tier"] == "confirmed"
    assert holme["eforsyning_supplier_id"] == "A9427320-591C-4FA4-9D05-30D223C17CB5"
    assert holme["portal_url"] == "https://eforsyning.dk/hl-fjernvarme-lundshoej/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "a9427320-591c-4fa4-9d05-30d223c17cb5",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "holme-lundshoj-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/hl-fjernvarme-lundshoej",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "holme-lundshoj-fjernvarme"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/hl-fjernvarme-lundshoej/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert r_26.utility_id == "holme-lundshoj-fjernvarme"
    assert r_26.price_dkk_per_kwh == 0.91375
    assert r_26.fixed_fee_dkk_per_m2_year == 20.0
    assert r_26.suggested_fixed_fee_dkk_per_year == 200.0
    assert r_26.motivation_mode == "cooling"
    assert r_26.cooling_min_temp == 30.0
    assert r_26.motivation_dkk_per_kwh_per_k == 0.0067
    assert r_26.motivation_pct_per_k is None
    assert r_26.motivation_bonus is False

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "holme-lundshoj-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 0.96625
    assert r_27.fixed_fee_dkk_per_m2_year == 20.0
    assert r_27.suggested_fixed_fee_dkk_per_year == 200.0


def test_losning_fjernvarme_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    losning = by_id["losning-fjernvarme"]
    assert losning["status"] == "confirmed"
    assert losning["tier"] == "confirmed"
    assert losning["eforsyning_supplier_id"] == "7EA4895A-8C70-47BC-AB7D-CF432EBC8A9B"
    assert losning["portal_url"] == "https://eforsyning.dk/losningfjernvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "7ea4895a-8c70-47bc-ab7d-cf432ebc8a9b",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "losning-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/losningfjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "losning-fjernvarme"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/losningfjernvarme/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert r_26.utility_id == "losning-fjernvarme"
    assert r_26.price_dkk_per_kwh == 0.8125
    assert r_26.fixed_fee_dkk_per_m2_year == 33.75
    assert r_26.suggested_fixed_fee_dkk_per_year == 562.5
    assert r_26.motivation_mode == "cooling"
    assert r_26.cooling_min_temp == 25.0
    assert r_26.motivation_pct_per_k == 2.0
    assert r_26.motivation_dkk_per_kwh_per_k == 0.01625
    assert r_26.motivation_bonus is False


def test_hadsten_varmevaerk_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    hadsten = by_id["hadsten-varmevaerk"]
    assert hadsten["status"] == "confirmed"
    assert hadsten["tier"] == "confirmed"
    assert hadsten["eforsyning_supplier_id"] == "E75C66C7-CAEB-40E3-A0C3-AA7D5FF9940F"
    assert hadsten["portal_url"] == "https://eforsyning.dk/hadstenvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "e75c66c7-caeb-40e3-a0c3-aa7d5ff9940f",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "hadsten-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/hadstenvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "hadsten-varmevaerk"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/hadstenvarme/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert r_26.utility_id == "hadsten-varmevaerk"
    assert r_26.price_dkk_per_kwh == 0.7375
    assert r_26.fixed_fee_dkk_per_m2_year == 25.0
    assert r_26.suggested_fixed_fee_dkk_per_year == 1250.0
    assert r_26.motivation_mode == "cooling"
    assert r_26.cooling_min_temp == 26.0
    assert r_26.motivation_dkk_per_kwh_per_k == 0.00378
    assert r_26.motivation_pct_per_k is None
    assert r_26.motivation_bonus is False

    r_27 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/hadstenvarme/",
            },
        ),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert r_27.utility_id == "hadsten-varmevaerk"
    assert r_27.price_dkk_per_kwh == 0.82625
    assert r_27.fixed_fee_dkk_per_m2_year == 25.0
    assert r_27.suggested_fixed_fee_dkk_per_year == 1250.0


def test_auning_varmevaerk_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    auning = by_id["auning-varmevaerk"]
    assert auning["status"] == "confirmed"
    assert auning["tier"] == "confirmed"
    assert auning["eforsyning_supplier_id"] == "1E4C4A1C-8846-44E6-8563-9513710E9E3D"
    assert auning["portal_url"] == "https://eforsyning.dk/auningvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "1e4c4a1c-8846-44e6-8563-9513710e9e3d",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "auning-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/auningvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "auning-varmevaerk"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/auningvarme/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert r_26.utility_id == "auning-varmevaerk"
    assert r_26.price_dkk_per_kwh == 0.6
    assert r_26.fixed_fee_dkk_per_m2_year == 28.75
    assert r_26.suggested_fixed_fee_dkk_per_year == 2000.0
    assert r_26.motivation_dkk_per_kwh_per_k is None
    assert r_26.motivation_pct_per_k is None


def test_haderslev_and_skanderborg_horning_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    haderslev = by_id["haderslev-fjernvarme"]
    assert haderslev["status"] == "confirmed"
    assert haderslev["tier"] == "confirmed"
    assert haderslev["eforsyning_supplier_id"] == "C3FF9A98-84EC-42F7-A7B0-44B1B24F8ACF"
    assert haderslev["portal_url"] == "https://eforsyning.dk/haderslev-fjernvarme/"

    by_supplier_h = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "c3ff9a98-84ec-42f7-a7b0-44b1b24f8acf",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier_h is not None and by_supplier_h["id"] == "haderslev-fjernvarme"

    by_portal_h = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/haderslev-fjernvarme",
        },
        utilities,
    )
    assert by_portal_h is not None and by_portal_h["id"] == "haderslev-fjernvarme"

    h_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/haderslev-fjernvarme/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert h_26.utility_id == "haderslev-fjernvarme"
    assert h_26.price_dkk_per_kwh == 0.66575
    assert h_26.fixed_fee_dkk_per_m2_year == 16.5
    assert h_26.suggested_fixed_fee_dkk_per_year == 992.5
    assert h_26.motivation_pct_per_k == 1.0
    assert h_26.bonus_temp == 30.0
    assert h_26.penalty_temp == 35.0

    h_27 = resolve_tariff(
        _entry(data={"utility_id": "haderslev-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert h_27.price_dkk_per_kwh == 0.68
    assert h_27.fixed_fee_dkk_per_m2_year == 16.5
    assert h_27.suggested_fixed_fee_dkk_per_year == 992.5

    skanderborg = by_id["skanderborg-horning-fjernvarme"]
    assert skanderborg["status"] == "confirmed"
    assert skanderborg["tier"] == "confirmed"
    assert skanderborg["eforsyning_supplier_id"] == "FB91926E-E079-470A-B4AA-CD7A42A233D8"
    assert skanderborg["portal_url"] == "https://eforsyning.dk/skanderborghorning/"

    by_supplier_s = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "fb91926e-e079-470a-b4aa-cd7a42a233d8",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier_s is not None and by_supplier_s["id"] == "skanderborg-horning-fjernvarme"

    by_portal_s = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/skanderborghorning",
        },
        utilities,
    )
    assert by_portal_s is not None and by_portal_s["id"] == "skanderborg-horning-fjernvarme"

    s_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/skanderborghorning/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert s_26.utility_id == "skanderborg-horning-fjernvarme"
    assert s_26.price_dkk_per_kwh == 0.5825
    assert s_26.fixed_fee_dkk_per_m2_year == 15.0
    assert s_26.motivation_pct_per_k == 1.0
    assert s_26.bonus_temp == 30.0
    assert s_26.penalty_temp == 37.0

    s_27 = resolve_tariff(
        _entry(data={"utility_id": "skanderborg-horning-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert s_27.price_dkk_per_kwh == 0.597
    assert s_27.fixed_fee_dkk_per_m2_year == 15.63
    assert s_27.suggested_fixed_fee_dkk_per_year == 1000.0
    assert s_27.bonus_temp == 30.0
    assert s_27.penalty_temp == 36.0


def test_fors_roskilde_2026_tariff_curve_asymmetric_motivation_and_custom_matching() -> None:
    from kmd_easy_energy.insights import estimate_variable_costs
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    fors = by_id["fors-roskilde"]
    assert fors["status"] == "confirmed"
    assert fors["tier"] == "confirmed"
    assert fors["backend"] == "kmd"
    assert fors["portal_url"] == "https://www.fors.dk/login/"

    curve = fors["tariffs"][0]["expected_return_by_forward_temp"]
    assert expected_return_from_forward_temp(55.0, curve) == 47.5
    assert expected_return_from_forward_temp(62.0, curve) == 44.0
    assert expected_return_from_forward_temp(70.0, curve) == 40.0
    assert expected_return_from_forward_temp(78.0, curve) == 38.0
    assert expected_return_from_forward_temp(85.0, curve) == 36.2

    t26 = resolve_tariff(
        _entry(data={"utility_id": "fors-roskilde"}),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert t26.utility_id == "fors-roskilde"
    assert t26.price_dkk_per_kwh == 0.70409
    assert t26.fixed_fee_dkk_per_m2_year == 38.45
    assert t26.suggested_fixed_fee_dkk_per_year == 625.0
    assert t26.motivation_bonus is True
    assert t26.motivation_bonus_dkk_per_kwh_per_k == 0.00264
    assert t26.motivation_penalty_dkk_per_kwh_per_k == 0.00529
    assert t26.bonus_temp == 40.0
    assert t26.penalty_temp == 40.0

    t26_dyn = resolve_tariff(
        _entry(data={"utility_id": "fors-roskilde"}),
        today=date(2026, 11, 28),
        utilities=utilities,
        forward_temp=62.0,
    )
    assert t26_dyn.bonus_temp == 44.0
    assert t26_dyn.penalty_temp == 44.0

    bonus_est = estimate_variable_costs(
        price_dkk_per_kwh=t26.price_dkk_per_kwh,
        bonus_temp=t26.bonus_temp,
        penalty_temp=t26.penalty_temp,
        motivation_rate=t26.motivation_dkk_per_kwh_per_k,
        bonus_rate=t26.motivation_bonus_dkk_per_kwh_per_k,
        penalty_rate=t26.motivation_penalty_dkk_per_kwh_per_k,
        current_return_temp=38.0,  # -2 °C * 0.00264 = -0.00528 kr./kWh
        daily={"days": {"1": 50.0}, "latest_complete": True, "month": "Nov"},
        monthly_cur_year={"Nov": 50.0},
        return_temp_monthly={"Nov": 38.0},
        today=date(2026, 11, 28),
        allow_bonus=t26.motivation_bonus,
    )
    assert bonus_est["adjustment_dkk_per_kwh"] == round(-2.0 * 0.00264, 5)
    assert bonus_est["effective_price_dkk_per_kwh"] == round(0.70409 - 2.0 * 0.00264, 4)

    penalty_est = estimate_variable_costs(
        price_dkk_per_kwh=t26.price_dkk_per_kwh,
        bonus_temp=t26.bonus_temp,
        penalty_temp=t26.penalty_temp,
        motivation_rate=t26.motivation_dkk_per_kwh_per_k,
        bonus_rate=t26.motivation_bonus_dkk_per_kwh_per_k,
        penalty_rate=t26.motivation_penalty_dkk_per_kwh_per_k,
        current_return_temp=42.0,  # +2 °C * 0.00529 = +0.01058 kr./kWh
        daily={"days": {"1": 50.0}, "latest_complete": True, "month": "Nov"},
        monthly_cur_year={"Nov": 50.0},
        return_temp_monthly={"Nov": 42.0},
        today=date(2026, 11, 28),
        allow_bonus=t26.motivation_bonus,
    )
    assert penalty_est["adjustment_dkk_per_kwh"] == round(2.0 * 0.00529, 5)
    assert penalty_est["effective_price_dkk_per_kwh"] == round(0.70409 + 2.0 * 0.00529, 4)

    for url in (
        "https://www.fors.dk/login/",
        "https://fors.dk/login",
        "https://www.fors.dk/",
        "https://fors.dk/login/min-side/",
    ):
        matched = match_utility_for_entry(
            {"utility_id": "custom", "portal_url": url},
            utilities,
        )
        assert matched is not None and matched["id"] == "fors-roskilde", url


def test_helsinge_fjernvarme_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    helsinge = by_id["helsinge-fjernvarme"]
    assert helsinge["status"] == "confirmed"
    assert helsinge["tier"] == "confirmed"
    assert helsinge["eforsyning_supplier_id"] == "478043AB-B215-4E8D-B300-F2934C6E64CC"
    assert helsinge["portal_url"] == "https://eforsyning.dk/helsingefjernvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "478043ab-b215-4e8d-b300-f2934c6e64cc",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "helsinge-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/helsingefjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "helsinge-fjernvarme"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/helsingefjernvarme/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert r_26.utility_id == "helsinge-fjernvarme"
    assert r_26.price_dkk_per_kwh == 0.875
    assert r_26.fixed_fee_dkk_per_m2_year == 26.25
    assert r_26.suggested_fixed_fee_dkk_per_year == 625.0
    assert r_26.motivation_mode == "cooling"
    assert r_26.cooling_min_temp == 25.0
    assert r_26.cooling_bonus_temp == 35.0
    assert r_26.motivation_pct_per_k == 1.0
    assert r_26.motivation_dkk_per_kwh_per_k == 0.00875
    assert r_26.motivation_bonus is True


def test_praestoe_fjernvarme_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    praestoe = by_id["praestoe-fjernvarme"]
    assert praestoe["status"] == "confirmed"
    assert praestoe["tier"] == "confirmed"
    assert praestoe["eforsyning_supplier_id"] == "C874E090-2769-4C2B-A2A8-418ECCEE57CB"
    assert praestoe["portal_url"] == "https://eforsyning.dk/praestoe-fjernvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "c874e090-2769-4c2b-a2a8-418eccee57cb",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "praestoe-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/praestoe-fjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "praestoe-fjernvarme"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/praestoe-fjernvarme/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert r_26.utility_id == "praestoe-fjernvarme"
    assert r_26.price_dkk_per_kwh == 0.74625
    assert r_26.fixed_fee_dkk_per_m2_year is None
    assert r_26.suggested_fixed_fee_dkk_per_year == 1500.0
    assert r_26.bonus_temp == 33.0
    assert r_26.penalty_temp == 37.0
    assert r_26.motivation_pct_per_k == 1.0
    assert r_26.motivation_bonus is True
    assert r_26.motivation_dkk_per_kwh_per_k == 0.007462


def test_vraa_varmevaerk_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    vraa = by_id["vraa-varmevaerk"]
    assert vraa["status"] == "confirmed"
    assert vraa["tier"] == "confirmed"
    assert vraa["eforsyning_supplier_id"] == "84B22C9D-D752-48EF-B675-C6BCF6942D46"
    assert vraa["portal_url"] == "https://eforsyning.dk/vraa-varmevaerk/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "84b22c9d-d752-48ef-b675-c6bcf6942d46",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "vraa-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/vraa-varmevaerk",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "vraa-varmevaerk"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/vraa-varmevaerk/",
            },
        ),
        today=date(2026, 11, 28),
        utilities=utilities,
    )
    assert r_26.utility_id == "vraa-varmevaerk"
    assert r_26.price_dkk_per_kwh == 0.68125
    assert r_26.fixed_fee_dkk_per_m2_year == 28.75
    assert r_26.suggested_fixed_fee_dkk_per_year == 2062.5
    assert r_26.bonus_temp == 27.0
    assert r_26.penalty_temp == 35.0
    assert r_26.motivation_pct_per_k == 1.5
    assert r_26.motivation_bonus is True
    assert r_26.motivation_dkk_per_kwh_per_k == 0.010219


def test_galten_varmevaerk_confirmed_and_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    galten = by_id["galten-varmevaerk"]
    assert galten["status"] == "confirmed"
    assert galten["tier"] == "confirmed"
    assert galten["backend"] == "kmd"

    r_26 = resolve_tariff(
        _entry(data={"utility_id": "galten-varmevaerk"}),
        today=date(2026, 11, 29),
        utilities=utilities,
    )
    assert r_26.utility_id == "galten-varmevaerk"
    assert r_26.price_dkk_per_kwh == 0.45
    assert r_26.suggested_fixed_fee_dkk_per_year == 337.5

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "galten-varmevaerk"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 0.515
    assert r_27.suggested_fixed_fee_dkk_per_year == 351.25


def test_varmega_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    varmega = by_id["varmega"]
    assert varmega["status"] == "confirmed"
    assert varmega["tier"] == "confirmed"
    assert varmega["eforsyning_supplier_id"] == "70972368-A45E-4D20-B24F-06FD41B22863"
    assert varmega["portal_url"] == "https://eforsyning.dk/varmega/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "70972368-a45e-4d20-b24f-06fd41b22863",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "varmega"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/varmega",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "varmega"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/varmega/",
            },
        ),
        today=date(2026, 11, 29),
        utilities=utilities,
    )
    assert r_26.utility_id == "varmega"
    assert r_26.price_dkk_per_kwh == 0.675
    assert r_26.fixed_fee_dkk_per_m2_year == 15.0
    assert r_26.suggested_fixed_fee_dkk_per_year == 625.0
    assert r_26.bonus_temp == 30.9
    assert r_26.penalty_temp == 38.4
    assert r_26.motivation_pct_per_k == 1.5
    assert r_26.motivation_bonus is True
    assert r_26.motivation_dkk_per_kwh_per_k == 0.010125


def test_vildbjerg_varme_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    vildbjerg = by_id["vildbjerg-varme"]
    assert vildbjerg["status"] == "confirmed"
    assert vildbjerg["tier"] == "confirmed"
    assert vildbjerg["eforsyning_supplier_id"] == "A931B607-13BB-4306-AEB2-619B7DCEC992"
    assert vildbjerg["portal_url"] == "https://eforsyning.dk/vtvvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "a931b607-13bb-4306-aeb2-619b7dcec992",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "vildbjerg-varme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/vtvvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "vildbjerg-varme"

    r_jan = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/vtvvarme/",
            },
        ),
        today=date(2026, 2, 15),
        utilities=utilities,
    )
    assert r_jan.utility_id == "vildbjerg-varme"
    assert r_jan.price_dkk_per_kwh == 0.1925
    assert r_jan.price_dkk_per_m3 == 3.75
    assert r_jan.fixed_fee_dkk_per_m2_year == 15.0
    assert r_jan.suggested_fixed_fee_dkk_per_year == 1875.0

    r_nov = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/vtvvarme/",
            },
        ),
        today=date(2026, 11, 29),
        utilities=utilities,
    )
    assert r_nov.utility_id == "vildbjerg-varme"
    assert r_nov.price_dkk_per_kwh == 0.27125
    assert r_nov.price_dkk_per_m3 == 3.75
    assert r_nov.fixed_fee_dkk_per_m2_year == 15.0
    assert r_nov.suggested_fixed_fee_dkk_per_year == 1875.0


def test_mosede_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    mosede = by_id["mosede-fjernvarmevaerk"]
    assert mosede["status"] == "confirmed"
    assert mosede["tier"] == "confirmed"
    assert mosede["eforsyning_supplier_id"] == "CA63442F-C524-4FA0-A8FC-BDBC688D0E2D"
    assert mosede["portal_url"] == "https://eforsyning.dk/mosede/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "ca63442f-c524-4fa0-a8fc-bdbc688d0e2d",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "mosede-fjernvarmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/mosede",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "mosede-fjernvarmevaerk"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/mosede/",
            },
        ),
        today=date(2026, 11, 30),
        utilities=utilities,
    )
    assert r_26.utility_id == "mosede-fjernvarmevaerk"
    assert r_26.price_dkk_per_kwh == 1.02838
    assert r_26.fixed_fee_dkk_per_m2_year == 6.83
    assert r_26.suggested_fixed_fee_dkk_per_year == 2093.74


def test_lokken_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    lokken = by_id["lokken-varmevaerk"]
    assert lokken["status"] == "confirmed"
    assert lokken["tier"] == "confirmed"
    assert lokken["eforsyning_supplier_id"] == "54EA9177-8AAB-4D90-8E08-66694AD324E4"
    assert lokken["portal_url"] == "https://eforsyning.dk/lokken/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "54ea9177-8aab-4d90-8e08-66694ad324e4",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "lokken-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/lokken",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "lokken-varmevaerk"

    r_65 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/lokken/",
            },
        ),
        today=date(2026, 11, 30),
        forward_temp=65.0,
        utilities=utilities,
    )
    assert r_65.utility_id == "lokken-varmevaerk"
    assert r_65.price_dkk_per_kwh == 0.44375
    assert r_65.fixed_fee_dkk_per_m2_year == 23.65
    assert r_65.suggested_fixed_fee_dkk_per_year == 2343.75
    assert r_65.motivation_pct_per_k == 1.0
    assert r_65.motivation_bonus is True
    assert r_65.bonus_temp == 37.0
    assert r_65.penalty_temp == 37.0

    r_70 = resolve_tariff(
        _entry(data={"utility_id": "lokken-varmevaerk"}),
        today=date(2026, 11, 30),
        forward_temp=70.0,
        utilities=utilities,
    )
    assert r_70.bonus_temp == 35.0
    assert r_70.penalty_temp == 35.0


def test_trustrup_lyngby_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    tlv = by_id["trustrup-lyngby-varmevaerk"]
    assert tlv["status"] == "confirmed"
    assert tlv["tier"] == "confirmed"
    assert tlv["eforsyning_supplier_id"] == "6D41BB37-CDD5-45ED-8E49-E81C97804BE0"
    assert tlv["portal_url"] == "https://eforsyning.dk/tlv-varme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "6d41bb37-cdd5-45ed-8e49-e81c97804be0",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "trustrup-lyngby-varmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/tlv-varme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "trustrup-lyngby-varmevaerk"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/tlv-varme/",
            },
        ),
        today=date(2026, 11, 30),
        utilities=utilities,
    )
    assert r_26.utility_id == "trustrup-lyngby-varmevaerk"
    assert r_26.price_dkk_per_kwh == 0.57125
    assert r_26.fixed_fee_dkk_per_m2_year == 30.0
    assert r_26.suggested_fixed_fee_dkk_per_year == 1000.0
    assert r_26.bonus_temp == 30.0
    assert r_26.penalty_temp == 35.0
    assert r_26.motivation_bonus is True
    assert r_26.motivation_bonus_pct_per_k == 1.0
    assert r_26.motivation_penalty_pct_per_k == 2.0
    assert r_26.motivation_max_pct == 25.0

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "trustrup-lyngby-varmevaerk"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 0.61
    assert r_27.fixed_fee_dkk_per_m2_year == 31.25
    assert r_27.suggested_fixed_fee_dkk_per_year == 1050.0
    assert r_27.bonus_temp == 30.0
    assert r_27.penalty_temp == 35.0
    assert r_27.motivation_bonus_pct_per_k == 1.0
    assert r_27.motivation_penalty_pct_per_k == 2.0
    assert r_27.motivation_max_pct == 25.0


def test_bundled_verdo_randers_and_herning_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    randers = by_id["verdo-randers"]
    herning = by_id["verdo-herning"]
    assert randers["backend"] == "verdo"
    assert herning["backend"] == "verdo"
    assert herning["status"] == "confirmed"
    assert herning["tier"] == "confirmed"
    assert randers["portal_url"] == "https://selvbetjening.verdo.dk/"
    assert herning["portal_url"] == "https://selvbetjening.verdo.dk/"

    # Shared portal URL must still distinguish Randers vs Herning by utility_id / name
    matched_randers = match_utility_for_entry({"utility_id": "verdo-randers", "portal_url": "https://selvbetjening.verdo.dk/"}, utilities)
    matched_herning = match_utility_for_entry({"utility_id": "verdo-herning", "portal_url": "https://selvbetjening.verdo.dk/"}, utilities)
    assert matched_randers is not None and matched_randers["id"] == "verdo-randers"
    assert matched_herning is not None and matched_herning["id"] == "verdo-herning"

    r_26 = resolve_tariff(_entry(data={"utility_id": "verdo-randers"}), today=date(2026, 12, 1), utilities=utilities)
    assert r_26.price_dkk_per_kwh == 0.5963
    assert r_26.fixed_fee_dkk_per_m2_year == 10.0
    assert r_26.suggested_fixed_fee_dkk_per_year == 500.0

    # Randers 2027 tariff takes effect 2027-02-01, so 2027-01-15 still uses 2026 rates
    r_27_jan = resolve_tariff(_entry(data={"utility_id": "verdo-randers"}), today=date(2027, 1, 15), utilities=utilities)
    assert r_27_jan.price_dkk_per_kwh == 0.5963

    r_27 = resolve_tariff(_entry(data={"utility_id": "verdo-randers"}), today=date(2027, 2, 1), utilities=utilities)
    assert r_27.price_dkk_per_kwh == 0.6875
    assert r_27.fixed_fee_dkk_per_m2_year == 11.0
    assert r_27.suggested_fixed_fee_dkk_per_year == 600.0

    h_26 = resolve_tariff(_entry(data={"utility_id": "verdo-herning"}), today=date(2026, 12, 1), utilities=utilities)
    assert h_26.price_dkk_per_kwh == 0.42
    assert h_26.price_dkk_per_m3 == 3.125
    assert h_26.fixed_fee_dkk_per_m2_year == 15.375
    assert h_26.suggested_fixed_fee_dkk_per_year == 937.5

    h_27 = resolve_tariff(_entry(data={"utility_id": "verdo-herning"}), today=date(2027, 1, 1), utilities=utilities)
    assert h_27.price_dkk_per_kwh == 0.4612
    assert h_27.price_dkk_per_m3 == 3.125
    assert h_27.fixed_fee_dkk_per_m2_year == 15.375
    assert h_27.suggested_fixed_fee_dkk_per_year == 600.0


def test_skive_fjernvarme_confirmed_2026_and_2027_tariffs() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    skive = by_id["skive-fjernvarme"]
    assert skive["status"] == "confirmed"
    assert skive["tier"] == "confirmed"
    assert skive["portal_url"] == "https://eforsyning.dk/skivefjernvarme/"

    s_26 = resolve_tariff(_entry(data={"utility_id": "skive-fjernvarme"}), today=date(2026, 12, 1), utilities=utilities)
    assert s_26.price_dkk_per_kwh == 0.785
    assert s_26.fixed_fee_dkk_per_m2_year == 27.5
    assert s_26.suggested_fixed_fee_dkk_per_year == 625.0
    assert s_26.motivation_bonus_pct_per_k == 2.0
    assert s_26.motivation_penalty_pct_per_k == 1.0

    s_27 = resolve_tariff(_entry(data={"utility_id": "skive-fjernvarme"}), today=date(2027, 1, 1), utilities=utilities)
    assert s_27.price_dkk_per_kwh == 0.84
    assert s_27.fixed_fee_dkk_per_m2_year == 27.5
    assert s_27.suggested_fixed_fee_dkk_per_year == 625.0
    assert s_27.motivation_bonus_pct_per_k == 2.0
    assert s_27.motivation_penalty_pct_per_k == 1.0


def test_svogerslev_fjernvarme_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    svogerslev = by_id["svogerslev-fjernvarme"]
    assert svogerslev["status"] == "confirmed"
    assert svogerslev["tier"] == "confirmed"
    assert svogerslev["eforsyning_supplier_id"] == "AF8EC598-4CCC-426D-BC1E-6471908DCDB2"
    assert svogerslev["portal_url"] == "https://eforsyning.dk/svogerslevfjernvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "af8ec598-4ccc-426d-bc1e-6471908dcdb2",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "svogerslev-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/svogerslevfjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "svogerslev-fjernvarme"

    by_alias = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://www.svogerslevfjernvarme.dk/eforsyning/",
        },
        utilities,
    )
    assert by_alias is not None and by_alias["id"] == "svogerslev-fjernvarme"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://www.svogerslevfjernvarme.dk/eforsyning/",
            },
        ),
        today=date(2026, 12, 3),
        utilities=utilities,
    )
    assert r_26.utility_id == "svogerslev-fjernvarme"
    assert r_26.price_dkk_per_kwh == 0.75
    assert r_26.fixed_fee_dkk_per_m2_year is None
    assert r_26.suggested_fixed_fee_dkk_per_year == 4812.5

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "svogerslev-fjernvarme"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 0.78125
    assert r_27.fixed_fee_dkk_per_m2_year is None
    assert r_27.suggested_fixed_fee_dkk_per_year == 5125.0


def test_hinnerup_fjernvarme_confirmed_2026_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    hinnerup = by_id["hinnerup-fjernvarme"]
    assert hinnerup["status"] == "confirmed"
    assert hinnerup["tier"] == "confirmed"
    assert hinnerup["eforsyning_supplier_id"] == "10340F7C-C2B6-4009-BFFD-135C92EDC28A"
    assert hinnerup["portal_url"] == "https://eforsyning.dk/hinnerupfjernvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "10340f7c-c2b6-4009-bffd-135c92edc28a",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "hinnerup-fjernvarme"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/hinnerupfjernvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "hinnerup-fjernvarme"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/hinnerupfjernvarme/",
            },
        ),
        today=date(2026, 12, 4),
        utilities=utilities,
    )
    assert r_26.utility_id == "hinnerup-fjernvarme"
    assert r_26.price_dkk_per_kwh == 0.52875
    assert r_26.fixed_fee_dkk_per_m2_year == 26.25
    assert r_26.suggested_fixed_fee_dkk_per_year == 343.75
    assert r_26.bonus_temp == 30.0
    assert r_26.penalty_temp == 37.0
    assert r_26.motivation_pct_per_k == 2.0


def test_logten_skodstrup_fjernvarmevaerk_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    logten = by_id["logten-skodstrup-fjernvarmevaerk"]
    assert logten["status"] == "confirmed"
    assert logten["tier"] == "confirmed"
    assert logten["eforsyning_supplier_id"] == "159C8291-DC56-4400-B1C5-55E766DB05D6"
    assert logten["portal_url"] == "https://eforsyning.dk/loegtenvarme/"

    by_supplier = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "eforsyning_supplier_id": "159c8291-dc56-4400-b1c5-55e766db05d6",
            "portal_url": "https://eforsyning.dk/",
        },
        utilities,
    )
    assert by_supplier is not None and by_supplier["id"] == "logten-skodstrup-fjernvarmevaerk"

    by_portal = match_utility_for_entry(
        {
            "utility_id": "eforsyning-custom",
            "portal_url": "https://eforsyning.dk/loegtenvarme",
        },
        utilities,
    )
    assert by_portal is not None and by_portal["id"] == "logten-skodstrup-fjernvarmevaerk"

    r_26 = resolve_tariff(
        _entry(
            data={
                "utility_id": "eforsyning-custom",
                "portal_url": "https://eforsyning.dk/loegtenvarme/",
            },
        ),
        today=date(2026, 12, 4),
        utilities=utilities,
    )
    assert r_26.utility_id == "logten-skodstrup-fjernvarmevaerk"
    assert r_26.price_dkk_per_kwh == 0.7875
    assert r_26.fixed_fee_dkk_per_m2_year == 15.0
    assert r_26.suggested_fixed_fee_dkk_per_year == 893.75

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "logten-skodstrup-fjernvarmevaerk"}),
        today=date(2027, 2, 1),
        utilities=utilities,
    )
    assert r_27.price_dkk_per_kwh == 0.815
    assert r_27.fixed_fee_dkk_per_m2_year == 21.25
    assert r_27.suggested_fixed_fee_dkk_per_year == 937.5


def test_struer_energi_confirmed_and_glostrup_forsyning_2026_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    struer = by_id["struer-energi"]
    assert struer["status"] == "confirmed"
    assert struer["tier"] == "confirmed"
    s_26 = resolve_tariff(
        _entry(data={"utility_id": "struer-energi"}),
        today=date(2026, 12, 5),
        utilities=utilities,
    )
    assert s_26.utility_id == "struer-energi"
    assert s_26.price_dkk_per_kwh == 0.725
    assert s_26.fixed_fee_dkk_per_m2_year == 10.25
    assert s_26.suggested_fixed_fee_dkk_per_year == 975.0

    glostrup = by_id["glostrup-forsyning"]
    assert glostrup["status"] == "confirmed"
    assert glostrup["tier"] == "confirmed"
    assert glostrup["kmd_utility_code"] == "0364005"
    assert glostrup["portal_url"] == "https://glostrupforsyning.dk/selvbetjening/min-forsyning"

    for portal in (
        "https://glostrupforsyning.dk/selvbetjening",
        "https://minforsyning-2.kmd.dk/?plant=364&utility=5&plus=True",
        "https://easy-energy-identity.kmd.dk/Identity/Account/Sign/Login?ReturnUrl=%2Foidc%2Fauthorize%3Fclient_id%3D1DA5CFAF-F67F-4DA1-A1A6-513A7768F994%26utility%3D0364005%26login_type%3Dmf",
    ):
        matched = match_utility_for_entry(
            {"utility_id": "custom", "portal_url": portal},
            utilities,
        )
        assert matched is not None and matched["id"] == "glostrup-forsyning", portal

    g_26 = resolve_tariff(
        _entry(data={"utility_id": "glostrup-forsyning"}),
        today=date(2026, 12, 5),
        utilities=utilities,
    )
    assert g_26.utility_id == "glostrup-forsyning"
    assert g_26.price_dkk_per_kwh == 0.4338
    assert g_26.price_dkk_per_m3 is None
    assert g_26.fixed_fee_dkk_per_m2_year is None
    assert g_26.suggested_fixed_fee_dkk_per_year == 1053.5

    g_custom = resolve_tariff(
        _entry(
            data={
                "utility_id": "custom",
                "portal_url": "https://easy-energy-identity.kmd.dk/Identity/Account/Sign/Login?ReturnUrl=%2Foidc%2Fauthorize%3Fclient_id%3D1DA5CFAF-F67F-4DA1-A1A6-513A7768F994%26utility%3D0364005%26login_type%3Dmf",
            },
        ),
        today=date(2026, 12, 5),
        utilities=utilities,
    )
    assert g_custom.utility_id == "glostrup-forsyning"
    assert g_custom.price_dkk_per_kwh == 0.4338
    assert g_custom.suggested_fixed_fee_dkk_per_year == 1053.5


def test_solrod_fjernvarme_confirmed_and_2026_tariff() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}
    solrod = by_id["solrod-fjernvarme"]
    assert solrod["status"] == "confirmed"
    assert solrod["tier"] == "confirmed"
    assert solrod["backend"] == "eforsyning"
    assert solrod["portal_url"] == "https://eforsyning.dk/sfv-amba/"

    matched = match_utility_for_entry(
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/sfv-amba/"},
        utilities,
    )
    assert matched is not None and matched["id"] == "solrod-fjernvarme"

    s_26 = resolve_tariff(
        _entry(data={"utility_id": "solrod-fjernvarme"}),
        today=date(2026, 12, 6),
        utilities=utilities,
    )
    assert s_26.utility_id == "solrod-fjernvarme"
    assert s_26.price_dkk_per_kwh == 0.78641
    assert s_26.fixed_fee_dkk_per_m2_year == 41.7125
    assert s_26.suggested_fixed_fee_dkk_per_year == 229.98


def test_hillerod_energy_weighting_and_confirmed_status_for_frb_and_randers() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    h_26 = resolve_tariff(_entry(data={"utility_id": "hillerod-forsyning"}), today=date(2026, 12, 1), utilities=utilities)
    h_27 = resolve_tariff(_entry(data={"utility_id": "hillerod-forsyning"}), today=date(2027, 1, 15), utilities=utilities)
    assert h_26.temp_weighting == "energy"
    assert h_27.temp_weighting == "energy"

    for default_uid in ("aalborg-forsyning", "kredslob"):
        res = resolve_tariff(_entry(data={"utility_id": default_uid}), today=date(2026, 12, 1), utilities=utilities)
        assert res.temp_weighting == "volume"

    for uid in ("frederiksberg-forsyning", "verdo-randers"):
        assert by_id[uid]["status"] == "confirmed"
        assert by_id[uid]["tier"] == "confirmed"


def test_ans_kraftvarmevaerk_and_ringsted_forsyning_confirmed_tariffs_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    ans = by_id["ans-kraftvarmevaerk"]
    assert ans["status"] == "confirmed"
    assert ans["tier"] == "confirmed"
    assert ans["eforsyning_supplier_id"] == "8449FD1D-7122-4922-A78C-2D6FB9E39226"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "8449fd1d-7122-4922-a78c-2d6fb9e39226"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/ans/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "ans-kraftvarmevaerk", custom_entry

    a_26 = resolve_tariff(
        _entry(data={"utility_id": "ans-kraftvarmevaerk"}),
        today=date(2026, 12, 8),
        utilities=utilities,
    )
    assert a_26.utility_id == "ans-kraftvarmevaerk"
    assert a_26.price_dkk_per_kwh == 1.1935
    assert a_26.motivation_bonus is True
    assert a_26.motivation_bonus_pct_per_k == 1.0
    assert a_26.motivation_penalty_pct_per_k == 2.0
    assert a_26.motivation_max_pct == 25.0
    assert a_26.fixed_fee_dkk_per_m2_year is None

    ringsted = by_id["ringsted-forsyning"]
    assert ringsted["status"] == "confirmed"
    assert ringsted["tier"] == "confirmed"
    assert ringsted["kmd_utility_code"] == "0612000"

    for portal in (
        "https://ringstedforsyning.dk/selvbetjening",
        "https://minforsyning-2.kmd.dk/Login?plant=612&utility=0",
        "https://easy-energy-identity.kmd.dk/Identity/Account/Sign/Login?ReturnUrl=%2Foidc%2Fauthorize%3Fclient_id%3D1DA5CFAF-F67F-4DA1-A1A6-513A7768F994%26utility%3D0612000%26login_type%3Dmf",
    ):
        matched = match_utility_for_entry(
            {"utility_id": "custom", "portal_url": portal},
            utilities,
        )
        assert matched is not None and matched["id"] == "ringsted-forsyning", portal

    r_26 = resolve_tariff(
        _entry(data={"utility_id": "ringsted-forsyning"}),
        today=date(2026, 12, 8),
        utilities=utilities,
    )
    assert r_26.utility_id == "ringsted-forsyning"
    assert r_26.price_dkk_per_kwh == 0.57
    assert r_26.fixed_fee_dkk_per_m2_year == 23.75
    assert r_26.suggested_fixed_fee_dkk_per_year == 658.83

    r_27 = resolve_tariff(
        _entry(data={"utility_id": "ringsted-forsyning"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert r_27.utility_id == "ringsted-forsyning"
    assert r_27.price_dkk_per_kwh == 0.61875
    assert r_27.fixed_fee_dkk_per_m2_year == 25.0
    assert r_27.suggested_fixed_fee_dkk_per_year == 658.83


def test_ghh_fjernvarme_and_stoholm_fjernvarme_confirmed_tariffs_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    ghh = by_id["ghh-fjernvarme"]
    assert ghh["status"] == "confirmed"
    assert ghh["tier"] == "confirmed"
    assert ghh["eforsyning_supplier_id"] == "BFBF459F-C861-4535-91F2-32C0F3875928"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "bfbf459f-c861-4535-91f2-32c0f3875928"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/ghh/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "ghh-fjernvarme", custom_entry

    for check_date in (date(2026, 12, 9), date(2027, 2, 1)):
        g = resolve_tariff(
            _entry(data={"utility_id": "ghh-fjernvarme"}),
            today=check_date,
            utilities=utilities,
        )
        assert g.utility_id == "ghh-fjernvarme"
        assert g.price_dkk_per_kwh == 0.545
        assert g.fixed_fee_dkk_per_m2_year == 35.0
        assert g.suggested_fixed_fee_dkk_per_year == 2000.0
        assert g.motivation_bonus is False
        assert g.motivation_pct_per_k == 1.0
        assert g.bonus_temp == 0.0
        assert g.penalty_temp == 40.0

    for fwd, exp_pen in ((50.0, 44.0), (70.0, 37.0), (74.0, 36.0)):
        g_fwd = resolve_tariff(
            _entry(data={"utility_id": "ghh-fjernvarme"}),
            today=date(2026, 12, 9),
            utilities=utilities,
            forward_temp=fwd,
        )
        assert g_fwd.penalty_temp == exp_pen

    stoholm = by_id["stoholm-fjernvarme"]
    assert stoholm["status"] == "confirmed"
    assert stoholm["tier"] == "confirmed"
    assert stoholm["eforsyning_supplier_id"] == "841D27E7-73E6-4C14-8EB6-D7CC3B79733B"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "841d27e7-73e6-4c14-8eb6-d7cc3b79733b"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/stoholmfjernvarme/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "stoholm-fjernvarme", custom_entry

    s_26 = resolve_tariff(
        _entry(data={"utility_id": "stoholm-fjernvarme"}),
        today=date(2026, 12, 9),
        utilities=utilities,
    )
    assert s_26.utility_id == "stoholm-fjernvarme"
    assert s_26.price_dkk_per_kwh == 0.65625
    assert s_26.fixed_fee_dkk_per_m2_year == 18.75
    assert s_26.suggested_fixed_fee_dkk_per_year == 1875.0
    assert s_26.motivation_bonus is True
    assert s_26.motivation_dkk_per_kwh_per_k == 0.005
    assert s_26.bonus_temp == 33.0
    assert s_26.penalty_temp == 33.0


def test_skorping_varmevaerk_confirmed_tariff_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    skorping = by_id["skorping-varmevaerk"]
    assert skorping["status"] == "confirmed"
    assert skorping["tier"] == "confirmed"
    assert skorping["eforsyning_supplier_id"] == "D6A03A64-647E-4544-9C1E-1EAE601CDF33"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "d6a03a64-647e-4544-9c1e-1eae601cdf33"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/skoerpingvarmevaerk/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "skorping-varmevaerk", custom_entry

    sk_26 = resolve_tariff(
        _entry(data={"utility_id": "skorping-varmevaerk"}),
        today=date(2026, 12, 10),
        utilities=utilities,
    )
    assert sk_26.utility_id == "skorping-varmevaerk"
    assert sk_26.price_dkk_per_kwh == 0.75
    assert sk_26.fixed_fee_dkk_per_m2_year is None
    assert sk_26.suggested_fixed_fee_dkk_per_year == 950.0
    assert sk_26.motivation_pct_per_k is None
    assert sk_26.motivation_dkk_per_kwh_per_k is None


def test_naestved_fjernvarme_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    naestved = by_id["naestved-fjernvarme"]
    assert naestved["status"] == "confirmed"
    assert naestved["tier"] == "confirmed"
    assert naestved["eforsyning_supplier_id"] == "EB786180-789E-47E4-B19B-3281E87109F5"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "eb786180-789e-47e4-b19b-3281e87109f5"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/naestvedfjernvarme/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "naestved-fjernvarme", custom_entry

    n_26 = resolve_tariff(
        _entry(data={"utility_id": "naestved-fjernvarme"}),
        today=date(2026, 12, 11),
        utilities=utilities,
    )
    assert n_26.utility_id == "naestved-fjernvarme"
    assert n_26.price_dkk_per_kwh == 0.69938
    assert n_26.fixed_fee_dkk_per_m2_year == 27.25
    assert n_26.suggested_fixed_fee_dkk_per_year == 543.75
    assert n_26.motivation_pct_per_k == 1.0
    assert n_26.bonus_temp == 30.0
    assert n_26.penalty_temp == 45.0

    n_27 = resolve_tariff(
        _entry(data={"utility_id": "naestved-fjernvarme"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert n_27.utility_id == "naestved-fjernvarme"
    assert n_27.price_dkk_per_kwh == 0.78713
    assert n_27.fixed_fee_dkk_per_m2_year == 27.25
    assert n_27.suggested_fixed_fee_dkk_per_year == 543.75


def test_skaarup_fjernvarme_and_thorsoe_fjernvarmevaerk_confirmed_tariffs_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    skaarup = by_id["skaarup-fjernvarme"]
    assert skaarup["status"] == "confirmed"
    assert skaarup["tier"] == "confirmed"
    assert skaarup["eforsyning_supplier_id"] == "96009363-4B95-4D6A-BEB9-AF3B8C6E1C60"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "96009363-4b95-4d6a-beb9-af3b8c6e1c60"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/skaarup-fjernvarme/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "skaarup-fjernvarme", custom_entry

    sk_26 = resolve_tariff(
        _entry(data={"utility_id": "skaarup-fjernvarme"}),
        today=date(2026, 12, 13),
        utilities=utilities,
    )
    assert sk_26.utility_id == "skaarup-fjernvarme"
    assert sk_26.price_dkk_per_kwh == 0.9525
    assert sk_26.price_dkk_per_m3 is None
    assert sk_26.fixed_fee_dkk_per_m2_year == 37.5
    assert sk_26.suggested_fixed_fee_dkk_per_year == 937.5
    assert sk_26.motivation_mode == "cooling"
    assert sk_26.cooling_min_temp == 25.0
    assert sk_26.motivation_pct_per_k == 1.0
    assert sk_26.motivation_bonus is False

    thorsoe = by_id["thorsoe-fjernvarmevaerk"]
    assert thorsoe["status"] == "confirmed"
    assert thorsoe["tier"] == "confirmed"
    assert thorsoe["eforsyning_supplier_id"] == "3BD6914D-1D03-4AEF-B2F9-45EA1281A394"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "3bd6914d-1d03-4aef-b2f9-45ea1281a394"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/thorsoefjernvarme/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "thorsoe-fjernvarmevaerk", custom_entry

    th_26 = resolve_tariff(
        _entry(data={"utility_id": "thorsoe-fjernvarmevaerk"}),
        today=date(2026, 12, 13),
        utilities=utilities,
    )
    assert th_26.utility_id == "thorsoe-fjernvarmevaerk"
    assert th_26.price_dkk_per_kwh == 0.36865
    assert th_26.price_dkk_per_m3 == 2.5
    assert th_26.fixed_fee_dkk_per_m2_year == 11.75
    assert th_26.suggested_fixed_fee_dkk_per_year == 3882.5


def test_give_fjernvarme_and_billund_varmevaerk_confirmed_tariffs_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    give = by_id["give-fjernvarme"]
    assert give["status"] == "confirmed"
    assert give["tier"] == "confirmed"
    assert give["eforsyning_supplier_id"] == "001BC1AC-200B-4811-B449-A5F9D47F7030"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "001bc1ac-200b-4811-b449-a5f9d47f7030"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/give-fjernvarme/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "give-fjernvarme", custom_entry

    g_h1 = resolve_tariff(
        _entry(data={"utility_id": "give-fjernvarme"}),
        today=date(2026, 7, 15),
        utilities=utilities,
    )
    assert g_h1.utility_id == "give-fjernvarme"
    assert g_h1.price_dkk_per_kwh == 0.73
    assert g_h1.fixed_fee_dkk_per_m2_year == 48.75
    assert g_h1.suggested_fixed_fee_dkk_per_year == 1250.0
    assert g_h1.bonus_temp == 30.0
    assert g_h1.penalty_temp == 37.0
    assert g_h1.motivation_pct_per_k == 2.0

    g_h2 = resolve_tariff(
        _entry(data={"utility_id": "give-fjernvarme"}),
        today=date(2026, 12, 15),
        utilities=utilities,
    )
    assert g_h2.price_dkk_per_kwh == 0.8875
    assert g_h2.fixed_fee_dkk_per_m2_year == 53.75
    assert g_h2.suggested_fixed_fee_dkk_per_year == 1743.75

    g_27 = resolve_tariff(
        _entry(data={"utility_id": "give-fjernvarme"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert g_27.price_dkk_per_kwh == 0.8875
    assert g_27.fixed_fee_dkk_per_m2_year == 53.75
    assert g_27.suggested_fixed_fee_dkk_per_year == 1743.75

    billund = by_id["billund-varmevaerk"]
    assert billund["status"] == "confirmed"
    assert billund["tier"] == "confirmed"
    assert billund["eforsyning_supplier_id"] == "0943A6CF-D4F5-47C2-9A1F-32B6BAA3CAD7"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "0943a6cf-d4f5-47c2-9a1f-32b6baa3cad7"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/billundvarmevaerk/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "billund-varmevaerk", custom_entry

    b_26 = resolve_tariff(
        _entry(data={"utility_id": "billund-varmevaerk"}),
        today=date(2026, 12, 15),
        utilities=utilities,
    )
    assert b_26.utility_id == "billund-varmevaerk"
    assert b_26.price_dkk_per_kwh == 0.525
    assert b_26.fixed_fee_dkk_per_m2_year == 20.0
    assert b_26.suggested_fixed_fee_dkk_per_year == 500.0
    assert b_26.bonus_temp == 36.0
    assert b_26.penalty_temp == 38.0
    assert b_26.motivation_pct_per_k == 2.0

    b_27 = resolve_tariff(
        _entry(data={"utility_id": "billund-varmevaerk"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert b_27.price_dkk_per_kwh == 0.525
    assert b_27.fixed_fee_dkk_per_m2_year == 27.5
    assert b_27.suggested_fixed_fee_dkk_per_year == 500.0
    assert b_27.bonus_temp == 36.0
    assert b_27.penalty_temp == 38.0
    assert b_27.motivation_pct_per_k == 2.0


def test_major_utilities_official_fixed_fees_and_portal_auto_fallback() -> None:
    from kmd_easy_energy.const import (
        CONF_FIXED_FEE_DKK_PER_M2_YEAR,
        CONF_FIXED_FEE_DKK_PER_YEAR,
        CONF_HEATED_AREA_M2,
    )
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()

    # Major confirmed utilities carry verified official 2026/2027 fixed fees
    fyn_26 = resolve_tariff(_entry(data={"utility_id": "fjernvarme-fyn"}), today=date(2026, 12, 17), utilities=utilities)
    assert fyn_26.fixed_fee_dkk_per_m2_year == 12.5
    assert fyn_26.suggested_fixed_fee_dkk_per_year == 600.0

    fyn_27 = resolve_tariff(_entry(data={"utility_id": "fjernvarme-fyn"}), today=date(2027, 4, 15), utilities=utilities)
    assert fyn_27.price_dkk_per_kwh == 0.73575
    assert fyn_27.fixed_fee_dkk_per_m2_year == 12.5
    assert fyn_27.suggested_fixed_fee_dkk_per_year == 618.13

    mid_26 = resolve_tariff(_entry(data={"utility_id": "middelfart-fjernvarme"}), today=date(2026, 12, 17), utilities=utilities)
    assert mid_26.fixed_fee_dkk_per_m2_year == 20.0
    assert mid_26.suggested_fixed_fee_dkk_per_year == 500.0

    frh_26 = resolve_tariff(_entry(data={"utility_id": "frederikshavn-forsyning"}), today=date(2026, 12, 17), utilities=utilities)
    assert frh_26.fixed_fee_dkk_per_m2_year == 23.75
    assert frh_26.suggested_fixed_fee_dkk_per_year == 875.0

    beof_26 = resolve_tariff(_entry(data={"utility_id": "beof"}), today=date(2026, 12, 17), utilities=utilities)
    assert beof_26.fixed_fee_dkk_per_m2_year == 51.25
    assert beof_26.suggested_fixed_fee_dkk_per_year == 2838.75

    sk_26 = resolve_tariff(_entry(data={"utility_id": "skanderborg-horning-fjernvarme"}), today=date(2026, 12, 17), utilities=utilities)
    assert sk_26.fixed_fee_dkk_per_m2_year == 15.0
    assert sk_26.suggested_fixed_fee_dkk_per_year == 1000.0

    had_26 = resolve_tariff(_entry(data={"utility_id": "hadsund-fjernvarme"}), today=date(2026, 12, 17), utilities=utilities)
    assert had_26.suggested_fixed_fee_dkk_per_year == 4250.0

    # Portal fixed fee + BBR area auto-populate ONLY when user has NOT entered manual values
    auto_portal = resolve_tariff(
        _entry(data={"utility_id": "middelfart-fjernvarme"}),
        today=date(2026, 12, 17),
        utilities=utilities,
        portal_area_m2=148.0,
        portal_annual_fixed_fee_dkk=3460.0,
    )
    assert auto_portal.heated_area_m2 == 148.0
    assert auto_portal.heated_area_source == "portal"
    assert auto_portal.annual_fixed_fee_dkk == 3460.0
    assert auto_portal.fixed_fees_complete is True
    assert auto_portal.fixed_fee_source == "portal"

    # Portal BBR area alone (without billing_summary fixed fee) computes area fee automatically
    auto_area_only = resolve_tariff(
        _entry(data={"utility_id": "middelfart-fjernvarme"}),
        today=date(2026, 12, 17),
        utilities=utilities,
        portal_area_m2=148.0,
    )
    assert auto_area_only.heated_area_m2 == 148.0
    assert auto_area_only.heated_area_source == "portal"
    assert auto_area_only.annual_fixed_fee_dkk == round(20.0 * 148.0, 2)
    assert auto_area_only.fixed_fee_source == "portal"

    # Manual entry ALWAYS wins over portal automatic values
    manual_wins = resolve_tariff(
        _entry(
            data={"utility_id": "middelfart-fjernvarme"},
            options={
                CONF_HEATED_AREA_M2: 180.0,
                CONF_FIXED_FEE_DKK_PER_M2_YEAR: 30.0,
                CONF_FIXED_FEE_DKK_PER_YEAR: 500.0,
            },
        ),
        today=date(2026, 12, 17),
        utilities=utilities,
        portal_area_m2=148.0,
        portal_annual_fixed_fee_dkk=3460.0,
    )
    assert manual_wins.heated_area_m2 == 180.0
    assert manual_wins.heated_area_source == "manual"
    assert manual_wins.annual_fixed_fee_dkk == round(30.0 * 180.0 + 500.0, 2)
    assert manual_wins.fixed_fees_complete is True
    assert manual_wins.fixed_fee_source == "manual"


def test_tariff_no_fabricated_thresholds_midyear_no_future_jump_monthly_prices_and_cooling() -> None:
    from kmd_easy_energy.const import (
        CONF_ACONTO_DKK_PER_YEAR,
        CONF_FIXED_FEE_DKK_PER_YEAR,
        CONF_HEATED_AREA_M2,
        CONF_PRICE_DKK_PER_KWH,
    )
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()

    # 1. Unmotivated utilities must NOT fabricate Kredsløb 30/40 °C thresholds
    enva = resolve_tariff(_entry(data={"utility_id": "envafors"}), today=date(2026, 11, 20), utilities=utilities)
    assert enva.bonus_temp is None
    assert enva.penalty_temp is None
    assert enva.motivation_mode is None

    custom = resolve_tariff(_entry(data={"utility_id": "custom"}), today=date(2026, 11, 20), utilities=utilities)
    assert custom.bonus_temp is None
    assert custom.penalty_temp is None
    assert custom.motivation_mode is None

    # 2. Mid-year effective_from must NOT retroactively jump forward before effective_from
    midyear_utils = [
        {
            "id": "midyear-test",
            "tariffs": [
                {"year": 2025, "effective_from": "2025-01-01", "price_dkk_per_kwh": 0.60},
                {"year": 2026, "effective_from": "2026-07-01", "price_dkk_per_kwh": 0.80},
            ],
        },
        {
            "id": "future-only-test",
            "tariffs": [
                {"year": 2026, "effective_from": "2026-11-01", "price_dkk_per_kwh": 0.85},
            ],
        },
    ]
    mar_2026 = published_tariff("midyear-test", 2026, midyear_utils, on_date=date(2026, 3, 15))
    assert mar_2026 is not None and mar_2026["price_dkk_per_kwh"] == 0.60
    aug_2026 = published_tariff("midyear-test", 2026, midyear_utils, on_date=date(2026, 8, 1))
    assert aug_2026 is not None and aug_2026["price_dkk_per_kwh"] == 0.80
    # Future-only tariff returns None before its effective_from (no retroactive jump)
    assert published_tariff("future-only-test", 2026, midyear_utils, on_date=date(2026, 3, 15)) is None

    # 3. Fixed-fee option semantics: OptionsFlow submitting fixed_fee_dkk_per_year=0 with area/aconto
    # uses utility's suggested_fixed_fee_year so settlement isn't silently blocked.
    with_zero_opt = resolve_tariff(
        _entry(
            data={"utility_id": "kredslob"},
            options={CONF_HEATED_AREA_M2: 150.0, CONF_FIXED_FEE_DKK_PER_YEAR: 0.0},
        ),
        today=date(2026, 11, 20),
        utilities=utilities,
    )
    assert with_zero_opt.fixed_fee_dkk_per_year == 1060.0
    assert with_zero_opt.annual_fixed_fee_dkk == round(23.75 * 150.0 + 1060.0, 2)
    assert with_zero_opt.fixed_fees_complete is True

    # Flat-fee-only utility with aconto set automatically uses suggested_fixed_fee_year
    glostrup_aconto = resolve_tariff(
        _entry(
            data={"utility_id": "glostrup-forsyning"},
            options={CONF_ACONTO_DKK_PER_YEAR: 12000.0},
        ),
        today=date(2026, 11, 20),
        utilities=utilities,
    )
    assert glostrup_aconto.fixed_fee_dkk_per_year == 1053.5
    assert glostrup_aconto.fixed_fees_complete is True

    # 4. Optional monthly_prices_dkk_per_kwh (seasonal tariffs) + user override
    seasonal_utils = [
        {
            "id": "seasonal-varme",
            "tariffs": [
                {
                    "year": 2026,
                    "price_dkk_per_kwh": 0.80,
                    "monthly_prices_dkk_per_kwh": {
                        "Jan": 1.01,
                        "Jul": 0.71,
                    },
                    "motivation_pct_per_k": 1.0,
                    "bonus_temp": 35.0,
                    "penalty_temp": 40.0,
                }
            ],
        }
    ]
    jan_t = resolve_tariff(_entry(data={"utility_id": "seasonal-varme"}), today=date(2026, 1, 15), utilities=seasonal_utils)
    jul_t = resolve_tariff(_entry(data={"utility_id": "seasonal-varme"}), today=date(2026, 7, 15), utilities=seasonal_utils)
    mar_t = resolve_tariff(_entry(data={"utility_id": "seasonal-varme"}), today=date(2026, 3, 15), utilities=seasonal_utils)
    ovr_t = resolve_tariff(
        _entry(data={"utility_id": "seasonal-varme"}, options={CONF_PRICE_DKK_PER_KWH: 0.90}),
        today=date(2026, 1, 15),
        utilities=seasonal_utils,
    )
    assert jan_t.price_dkk_per_kwh == 1.01
    assert jul_t.price_dkk_per_kwh == 0.71
    assert mar_t.price_dkk_per_kwh == 0.80  # falls back to annual default
    assert ovr_t.price_dkk_per_kwh == 0.90  # manual override wins

    # 5. Dynamic curve with neutral deadband & ΔT cooling tariff resolution
    adv_utils = [
        {
            "id": "deadband-varme",
            "tariffs": [
                {
                    "year": 2026,
                    "price_dkk_per_kwh": 0.70,
                    "motivation_pct_per_k": 1.0,
                    "expected_return_by_forward_temp": [[60.0, 35.0], [80.0, 30.0]],
                    "neutral_band_above_k": 4.0,
                    "neutral_band_below_k": 1.0,
                }
            ],
        },
        {
            "id": "cooling-varme",
            "tariffs": [
                {
                    "year": 2026,
                    "price_dkk_per_kwh": 0.50,
                    "motivation_mode": "cooling",
                    "cooling_min_temp": 25.0,
                    "cooling_tiers": [{"below_c": 20.0, "dkk_per_kwh": 0.05}, {"below_c": 30.0, "dkk_per_kwh": 0.025}],
                }
            ],
        },
    ]
    db = resolve_tariff(_entry(data={"utility_id": "deadband-varme"}), today=date(2026, 11, 20), utilities=adv_utils, forward_temp=60.0)
    assert db.bonus_temp == 34.0  # 35.0 - 1.0 deadband
    assert db.penalty_temp == 39.0  # 35.0 + 4.0 deadband

    cl = resolve_tariff(_entry(data={"utility_id": "cooling-varme"}), today=date(2026, 11, 20), utilities=adv_utils)
    assert cl.motivation_mode == "cooling"
    assert cl.bonus_temp is None and cl.penalty_temp is None
    assert cl.cooling_min_temp == 25.0
    assert cl.cooling_tiers == [{"below_c": 20.0, "dkk_per_kwh": 0.05}, {"below_c": 30.0, "dkk_per_kwh": 0.025}]


def test_hjorring_varmeforsyning_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    hj = by_id["hjorring-varmeforsyning"]
    assert hj["status"] == "confirmed"
    assert hj["tier"] == "confirmed"
    assert hj["eforsyning_supplier_id"] == "B30A6948-2461-4827-B8EB-5D93169CCB8B"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "b30a6948-2461-4827-b8eb-5d93169ccb8b"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/hjvarme/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "hjorring-varmeforsyning", custom_entry

    hj_26 = resolve_tariff(
        _entry(data={"utility_id": "hjorring-varmeforsyning"}),
        today=date(2026, 12, 17),
        utilities=utilities,
    )
    assert hj_26.utility_id == "hjorring-varmeforsyning"
    assert hj_26.price_dkk_per_kwh == 0.50625

    hj_27 = resolve_tariff(
        _entry(data={"utility_id": "hjorring-varmeforsyning"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert hj_27.utility_id == "hjorring-varmeforsyning"
    assert hj_27.price_dkk_per_kwh == 0.5275


def test_svendborg_and_bramming_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    sv = by_id["svendborg-fjernvarme"]
    assert sv["status"] == "confirmed"
    assert sv["tier"] == "confirmed"
    assert sv["eforsyning_supplier_id"] == "2DA3A257-1F7E-437D-9826-10AF986F40DD"

    sv_26 = resolve_tariff(
        _entry(data={"utility_id": "svendborg-fjernvarme"}),
        today=date(2026, 12, 24),
        utilities=utilities,
    )
    assert sv_26.utility_id == "svendborg-fjernvarme"
    assert sv_26.price_dkk_per_kwh == 0.735
    assert sv_26.fixed_fee_dkk_per_m2_year == 22.51
    assert sv_26.suggested_fixed_fee_dkk_per_year == 257.5

    sv_27 = resolve_tariff(
        _entry(data={"utility_id": "svendborg-fjernvarme"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert sv_27.utility_id == "svendborg-fjernvarme"
    assert sv_27.price_dkk_per_kwh == 0.868
    assert sv_27.fixed_fee_dkk_per_m2_year == 26.55
    assert sv_27.suggested_fixed_fee_dkk_per_year == 303.75
    assert sv_27.motivation_pct_per_k == 2.0
    assert sv_27.motivation_max_pct == 20.0
    assert sv_27.bonus_temp == 30.0
    assert sv_27.penalty_temp == 40.0

    br = by_id["bramming-fjernvarme"]
    assert br["status"] == "confirmed"
    assert br["tier"] == "confirmed"
    assert br["eforsyning_supplier_id"] == "742EE886-1D9B-4446-B0B4-580783EF68C6"

    for custom_entry in (
        {"utility_id": "eforsyning-custom", "eforsyning_supplier_id": "742ee886-1d9b-4446-b0b4-580783ef68c6"},
        {"utility_id": "eforsyning-custom", "portal_url": "https://eforsyning.dk/brammingfjernvarme/"},
    ):
        matched = match_utility_for_entry(custom_entry, utilities)
        assert matched is not None and matched["id"] == "bramming-fjernvarme", custom_entry

    br_26 = resolve_tariff(
        _entry(data={"utility_id": "bramming-fjernvarme"}),
        today=date(2026, 12, 24),
        utilities=utilities,
    )
    assert br_26.utility_id == "bramming-fjernvarme"
    assert br_26.price_dkk_per_kwh == 0.6625
    assert br_26.fixed_fee_dkk_per_m2_year == 32.625
    assert br_26.bonus_temp == 30.0
    assert br_26.penalty_temp == 30.0
    assert br_26.motivation_pct_per_k == 1.0

    br_27 = resolve_tariff(
        _entry(data={"utility_id": "bramming-fjernvarme"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert br_27.utility_id == "bramming-fjernvarme"
    assert br_27.price_dkk_per_kwh == 0.6875
    assert br_27.fixed_fee_dkk_per_m2_year == 32.625
    assert br_27.bonus_temp == 30.0
    assert br_27.penalty_temp == 30.0
    assert br_27.motivation_pct_per_k == 1.0


def test_structured_cooling_tariffs_across_utilities_and_unmotivated_guards() -> None:
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()

    # Verified ΔT cooling tariffs grounded in official source_note specifications
    cases = [
        ("galten-varmevaerk", date(2026, 11, 1), 30.0, None, 0.0075, False),
        ("galten-varmevaerk", date(2027, 2, 1), 30.0, None, 0.0075, False),
        ("glostrup-forsyning", date(2026, 11, 1), 26.0, 32.0, 0.004, True),
        ("hjorring-varmeforsyning", date(2026, 11, 1), 25.0, None, round(0.50625 * 0.015, 6), False),
        ("hjorring-varmeforsyning", date(2027, 2, 1), 25.0, None, round(0.5275 * 0.015, 6), False),
        ("marstal-fjernvarme", date(2026, 11, 1), 30.0, None, 0.0088, False),
        ("hammel-fjernvarme", date(2026, 11, 1), 25.0, None, 0.00889, False),
        ("holme-lundshoj-fjernvarme", date(2026, 11, 1), 30.0, None, 0.0067, False),
        ("holme-lundshoj-fjernvarme", date(2027, 2, 1), 30.0, None, 0.0067, False),
        ("losning-fjernvarme", date(2026, 11, 1), 25.0, None, 0.01625, False),
        ("hadsten-varmevaerk", date(2026, 11, 1), 26.0, None, 0.00378, False),
        ("helsinge-fjernvarme", date(2026, 11, 1), 25.0, 35.0, 0.00875, True),
        ("svogerslev-fjernvarme", date(2026, 11, 1), 40.0, 40.0, 0.0075, True),
        ("svogerslev-fjernvarme", date(2027, 2, 1), 40.0, 40.0, round(0.78125 * 0.01, 6), True),
        ("logten-skodstrup-fjernvarmevaerk", date(2026, 11, 1), 30.0, None, 0.007875, False),
        ("logten-skodstrup-fjernvarmevaerk", date(2027, 2, 1), 30.0, None, 0.00815, False),
        ("skaarup-fjernvarme", date(2026, 11, 1), 25.0, None, 0.009525, False),
        ("solrod-fjernvarme", date(2026, 11, 1), 20.0, None, 0.00835, False),
        ("ansager-varmevaerk", date(2026, 11, 1), 25.0, None, 0.0075, False),
        ("verdo-randers", date(2026, 11, 1), 25.0, None, 0.005963, False),
        ("verdo-randers", date(2027, 3, 1), 25.0, None, 0.006875, False),
        ("verdo-herning", date(2026, 11, 1), 25.0, None, None, False),
        ("verdo-herning", date(2027, 2, 1), 25.0, None, None, False),
    ]
    for uid, on_date, min_c, bonus_c, exp_rate, exp_bonus in cases:
        res = resolve_tariff(_entry(data={"utility_id": uid}), today=on_date, utilities=utilities)
        assert res.motivation_mode == "cooling", (uid, on_date)
        assert res.bonus_temp is None and res.penalty_temp is None, (uid, on_date)
        assert res.cooling_min_temp == min_c, (uid, on_date)
        assert res.cooling_bonus_temp == bonus_c, (uid, on_date)
        assert res.motivation_dkk_per_kwh_per_k == exp_rate, (uid, on_date)
        assert res.motivation_bonus is exp_bonus, (uid, on_date)

    # Utilities whose source_note explicitly states no cooling tariff must remain unmotivated
    for uid, on_date in (
        ("vestforbraending", date(2026, 11, 1)),
        ("koge-fjernvarme", date(2026, 11, 1)),
        ("koge-fjernvarme", date(2027, 2, 1)),
        ("nyborg-forsyning", date(2026, 11, 1)),
        ("haslev-fjernvarme", date(2026, 11, 1)),
    ):
        unmot = resolve_tariff(_entry(data={"utility_id": uid}), today=on_date, utilities=utilities)
        assert unmot.motivation_mode is None, (uid, on_date)
        assert unmot.bonus_temp is None and unmot.penalty_temp is None, (uid, on_date)


def test_forsyning_helsingor_kmd_confirmed_2026_2027_and_custom_matching() -> None:
    from kmd_easy_energy.tariff import load_utilities, match_utility_for_entry

    utilities = load_utilities()
    by_id = {u["id"]: u for u in utilities}

    fh = by_id["forsyning-helsingor-kmd"]
    assert fh["status"] == "confirmed"
    assert fh["tier"] == "confirmed"
    assert fh["backend"] == "kmd"
    assert fh["kmd_utility_code"] == "0156001"
    assert fh["kmd_login_type"] == "mf"

    for portal in (
        "https://minforsyning-2.kmd.dk/login?plant=156&utility=1",
        "https://minforsyning-2.kmd.dk/Login?plant=156&utility=1&plus=True",
        "https://www.fh.dk/selvbetjening/mit-fh",
    ):
        matched = match_utility_for_entry(
            {"utility_id": "custom", "portal_url": portal},
            utilities,
        )
        assert matched is not None and matched["id"] == "forsyning-helsingor-kmd", portal

    fh_26 = resolve_tariff(
        _entry(data={"utility_id": "forsyning-helsingor-kmd"}),
        today=date(2026, 12, 27),
        utilities=utilities,
    )
    assert fh_26.utility_id == "forsyning-helsingor-kmd"
    assert fh_26.price_dkk_per_kwh == 0.56739
    assert fh_26.price_dkk_per_m3 == 4.39
    assert fh_26.fixed_fee_dkk_per_m2_year == 27.88
    assert fh_26.suggested_fixed_fee_dkk_per_year == 1203.75

    fh_27 = resolve_tariff(
        _entry(data={"utility_id": "forsyning-helsingor-kmd"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert fh_27.utility_id == "forsyning-helsingor-kmd"
    assert fh_27.price_dkk_per_kwh == 0.57874
    assert fh_27.price_dkk_per_m3 == 4.48
    assert fh_27.fixed_fee_dkk_per_m2_year == 28.43
    assert fh_27.suggested_fixed_fee_dkk_per_year == 1227.5

    fh_wattson_27 = resolve_tariff(
        _entry(data={"utility_id": "forsyning-helsingor"}),
        today=date(2027, 1, 15),
        utilities=utilities,
    )
    assert fh_wattson_27.utility_id == "forsyning-helsingor"
    assert fh_wattson_27.price_dkk_per_kwh == 0.57874
    assert fh_wattson_27.price_dkk_per_m3 == 4.48
    assert fh_wattson_27.fixed_fee_dkk_per_m2_year == 28.43
    assert fh_wattson_27.suggested_fixed_fee_dkk_per_year == 1227.5


def test_disable_motivation_egedal_model_a_cooling_and_clamps() -> None:
    from kmd_easy_energy.const import CONF_BONUS_TEMP, CONF_DISABLE_MOTIVATION, CONF_PENALTY_TEMP
    from kmd_easy_energy.insights import motivation_dkk_per_kwh, motivation_status
    from kmd_easy_energy.tariff import load_utilities

    utilities = load_utilities()

    # Model A (egedal-fjernvarme) with disable_motivation=True clears all motivation fields
    # while keeping base price and fixed fees intact.
    egedal_a = resolve_tariff(
        _entry(
            data={"utility_id": "egedal-fjernvarme"},
            options={
                CONF_DISABLE_MOTIVATION: True,
                CONF_BONUS_TEMP: 50.0,
                CONF_PENALTY_TEMP: 37.0,
            },
        ),
        today=date(2026, 12, 30),
        utilities=utilities,
    )
    assert egedal_a.disable_motivation is True
    assert egedal_a.motivation_mode is None
    assert egedal_a.motivation_bonus is False
    assert egedal_a.bonus_temp is None
    assert egedal_a.penalty_temp is None
    assert egedal_a.motivation_dkk_per_kwh_per_k is None
    assert egedal_a.motivation_bonus_dkk_per_kwh_per_k is None
    assert egedal_a.motivation_penalty_dkk_per_kwh_per_k is None
    assert egedal_a.motivation_pct_per_k is None
    assert egedal_a.motivation_max_pct is None
    assert egedal_a.expected_return_by_forward_temp is None
    assert egedal_a.price_dkk_per_kwh == 0.54625
    assert egedal_a.fixed_fee_dkk_per_m2_year == 26.25
    assert egedal_a.suggested_fixed_fee_dkk_per_year == 625.0

    # Cooling-mode utility with disable_motivation=True clears cooling limits/tiers too.
    cool_disabled = resolve_tariff(
        _entry(
            data={"utility_id": "frederiksberg-forsyning"},
            options={CONF_DISABLE_MOTIVATION: True},
        ),
        today=date(2026, 12, 30),
        utilities=utilities,
    )
    assert cool_disabled.disable_motivation is True
    assert cool_disabled.motivation_mode is None
    assert cool_disabled.motivation_bonus is False
    assert cool_disabled.cooling_min_temp is None
    assert cool_disabled.cooling_bonus_temp is None
    assert cool_disabled.cooling_tiers is None

    # Inverted threshold guard when bonus_temp > penalty_temp (disable_motivation=False)
    egedal_inv = resolve_tariff(
        _entry(
            data={"utility_id": "egedal-fjernvarme"},
            options={CONF_BONUS_TEMP: 50.0},
        ),
        today=date(2026, 12, 30),
        utilities=utilities,
    )
    assert egedal_inv.motivation_bonus is True
    assert egedal_inv.bonus_temp == 50.0
    assert egedal_inv.penalty_temp == 50.0

    # Interim v1.9.6/v1.9.7 workaround check: bonus_temp=0 + penalty_temp=99 stays neutral at 50 °C
    egedal_workaround = resolve_tariff(
        _entry(
            data={"utility_id": "egedal-fjernvarme"},
            options={CONF_BONUS_TEMP: 0.0, CONF_PENALTY_TEMP: 99.0},
        ),
        today=date(2026, 12, 30),
        utilities=utilities,
    )
    assert egedal_workaround.motivation_bonus is False
    assert egedal_workaround.bonus_temp == 0.0
    assert egedal_workaround.penalty_temp == 99.0
    assert (
        motivation_status(
            50.0,
            egedal_workaround.bonus_temp,
            egedal_workaround.penalty_temp,
            allow_bonus=egedal_workaround.motivation_bonus,
        )
        == "neutral"
    )
    assert (
        motivation_dkk_per_kwh(
            50.0,
            egedal_workaround.bonus_temp,
            egedal_workaround.penalty_temp,
            egedal_workaround.motivation_dkk_per_kwh_per_k,
            allow_bonus=egedal_workaround.motivation_bonus,
        )
        == 0.0
    )
