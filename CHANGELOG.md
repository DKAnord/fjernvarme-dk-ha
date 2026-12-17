# Changelog

Alle væsentlige ændringer i **Dansk Fjernvarme** (tidligere *Fjernvarme (KMD Easy Energy)*) dokumenteres her.

## [1.8.11] - 2026-12-17

### Forbedret & Rettet
- **Faste omkostninger (automatisk hentning uden at overskrive manuelle indtastninger), officielle faste takster & regnings-sanity-check:**
  - **Automatisk hentning fra E|Forsyning (kun når brugeren ikke har tastet manuelt):** Integrationen udnytter nu automatisk værkets egne faste årsbidrag (`billing_summary.fixed_ex_vat_dkk` inkl. moms ved fuldt varmeår) samt BBR-boligareal (`benchmark.area_m2`) som fallback, så samlet årsudgift beregnes uden manuel indtastning — og viger straks for brugerens egne manuelle værdier, hvis der er tastet noget i `⚙️`. Kortet viser tydeligt `fra værket` og forudfylder aldrig portal-arealet som manuel overstyring.
  - **Officielle 2026/2027 faste takster tilføjet i `utilities.json`:** Tilføjet dokumenterede faste effekt-/arealbidrag og standard målerabonnementer (inkl. moms) for **Kredsløb** (2026/2027), **Fjernvarme Fyn** (2026 + 2027 pr. 1. april), **Middelfart Fjernvarme** (2026), **Frederikshavn Forsyning** (2026/2027), **BEOF** (2026, matcher eksisterende 2027), **Skanderborg-Hørning Fjernvarme** (2026) og **Hadsund Fjernvarme** (2026) — nu **77/82** bekræftede værker med faste takster (og de sidste E|Forsyning-værker med trappe-/prognosemodel dækkes automatisk af portalens egne regningslinjer).
  - **Tydeligere årsprognose-label & regnings-sanity-check:** KPI'en skifter nu automatisk label til **Forventet varmeudgift (ekskl. faste)** (eller **Forventet årsudgift (delvise faste)**) når faste bidrag mangler, og viser et tydeligt `fixed_fee_bills`-tip + inline-advarsel hvis årets regninger (`billing.total_<år>_kr`) allerede overstiger den variable prognose.
- **E|Forsyning: automatisk retry ved midlertidig HTTP 500-overbelastning & spredning af auto-sync ([issue #156](https://github.com/DKAnord/fjernvarme-dk-ha/issues/156), tak til `@steen1119`):** `EforsyningClient._request()` genforsøger nu midlertidige `429`/`500`/`502`/`503`/`504`-svar (fx `Maximum number of concurrent connections exceeded` på `getsecuritytoken`) op til 3 gange med jitteret backoff og giver en klar dansk overbelastningsbesked hvis alle forsøg fejler, mens E|Forsynings daglige auto-sync nu spredes deterministisk ud over timen (`:02`–`:57`) pr. opsætning i stedet for at ramme `apiapp.dff-edb.dk` samtidigt kl. `:17:00`.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.11`.

### Bekræftet live
- **Hjørring Varmeforsyning bekræftet live ([issue #157](https://github.com/DKAnord/fjernvarme-dk-ha/issues/157), tak til `@kogfjn`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** E|Forsyning-værk (`hjorring-varmeforsyning`, `forsyningId: B30A6948-2461-4827-B8EB-5D93169CCB8B`, `https://eforsyning.dk/hjvarme/`, verificeret live på `v1.8.10` med `kWh`, `m³` og `°C` — nu **82** live-bekræftede værker og **101/101** forudfyldte værker med officielle 2026/2027-takster). Officielle 2026/2027-takster inkl. moms er allerede indbygget (`0,50625 kr./kWh` i 2026 / `0,5275 kr./kWh` i 2027; fast effektbidrag pr. Mcal/h hentes automatisk fra E|Forsyning-portalen).

## [1.8.10] - 2026-12-15

### Forbedret & Rettet
- **KMD: brug graddage-årsprognose (`forecast_annual_kwh`) på kalenderårs-Prognose-flisen ([issue #153](https://github.com/DKAnord/fjernvarme-dk-ha/issues/153), tak til `@julianpedersen144-jpg`):** Når KMD's afregningsperiode dækker det aktuelle kalenderår (`01.01.ÅÅÅÅ - 31.12.ÅÅÅÅ`), bruger `forecast.expected_kwh` og kortets **Prognose**-flise nu integrationens graddage-baserede årsprognose (med `· graddage`-markering) i stedet for KMD's flade/ikke-vejrkorrigerede `overview["Actual"]["Value"]` (som fortsat bevares som `forecast.kmd_actual_kwh` og bruges ved kortere/skæve afregningsperioder eller manglende graddagedata).
- **KMD: ret cachede 0-timer i Energi-statistikken ([PR #151](https://github.com/DKAnord/fjernvarme-dk-ha/pull/151), tak til `@julianpedersen144-jpg`):** `merge_hourly_points()` lader nu en senere komplet, positiv timeværdi erstatte et cachet komplet `0`. Før blev et nul fra KMD aldrig rettet, så døgnsummen af timestatistikken lå under KMD's eget døgntal. Nuller i den aktuelle måned rettes ved næste synkronisering; tidligere måneder hentes ikke igen.
- **Kort: vis sidste års udetemperatur som stiplet linje i månedsgrafen ([PR #152](https://github.com/DKAnord/fjernvarme-dk-ha/pull/152), tak til `@julianpedersen144-jpg`):** *Månedligt forbrug* tegner nu forrige års månedstemperatur som en stiplet linje ved siden af årets, og begge temperaturer vises i tooltips (inkl. tema-tilpasset kontrast i lyst/mørkt tema). Data findes allerede i `weather.monthly_temp`, så der hentes intet nyt.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.10`.

## [1.8.9] - 2026-12-15

### Forbedret & Rettet
- **Watts On: Firefox `Copy value`-vejledning & afkortningsdetektion for `...` ([PR #5](https://github.com/DKAnord/fjernvarme-dk-ha/pull/5#issuecomment-7738422920), tak til `@ZenithDK`):**
  - Tilføjet konkrete Firefox-trin i `README.md` samt `da.json`/`en.json`/`strings.json` (`GET … NS_ERROR_UNKNOWN` under **Netværk** → **Headers** → `location` → **højreklik → Copy value / Kopiér værdi**, brug **ikke** `Ctrl+C`/`Cmd+C`, som indsætter `...` midt i koden), plus Chrome/Edge `Copy value`-tip og kort Safari-vejledning.
  - `parse_redirect()` detekterer nu også ASCII `...` (ikke kun Unicode `…`), håndterer usynlige copy-paste-tegn, case-uafhængig `msauth://`, percent-kodet `msauth%3A%2F%2F` og afsluttende konsol-tegnsætning, så afkortede kopier straks giver `wattson_no_code` med klar vejledning i stedet for misvisende `wattson_code_rejected`/`wattson_state_mismatch`. Indsættes en `msauth://`-adresse ved en fejl i *refresh token*-feltet, håndteres den nu automatisk som redirect-URL.
- **Proaktiv UX-, input- & dokumentationsoprydning på tværs af alle backends:**
  - **Copy-paste-hærdning:** Strippet usynlige tegn (`ZWSP`/`BOM`/`NBSP`) på tværs af alle login-felter i `config_flow.py`; rene cifre i E|Forsyning-forbrugernummer kopieret fra PDF med mellemrum (`"123 456"`) normaliseres nu automatisk; E|Forsyning UUID'er i anførselstegn/tuborgklammer og skemaløse brugerdefinerede portal-URL'er (`vejlefjernvarme.dk/eforsyning`) samt KMD-portal-URL'er uden `https://` accepteres nu gnidningsfrit.
  - **Opdateret tekst & paritet:** Rettet forældet Watts On-synkroniseringsfrekvens i `README.md` (`dagligt kl. ca. 06:17` → `hver time` som standard), fjernet forældet `· eksperimentel`-mærkat for bekræftede ikke-Watts On-backends (E|Forsyning, Verdo, Webtools) på dashboard-kortet og i E|Forsyning-dialogen, tilføjet manglende `data_description` på alle 4 `reconfigure_*`-trin, rettet engelsk `reconfigure_successful` (`Dansk Fjernvarme`), og synkroniseret alle 21 manglende værker i kortets `UTILITIES`-liste (`99/99` paritet med `utilities.json`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.9`.

### Tilføjet & Bekræftet
- **Give Fjernvarme A.m.b.a. tilføjet og bekræftet live + 2026/2027-takster ([issue #146](https://github.com/DKAnord/fjernvarme-dk-ha/issues/146), tak til `@cjojohnsen`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`give-fjernvarme`, `forsyningId: 001BC1AC-200B-4811-B449-A5F9D47F7030`, `https://eforsyning.dk/give-fjernvarme/`, automatisk opgradering fra `eforsyning-custom`) med officielle 2026/2027-takster inkl. moms (`0,73 kr./kWh` i jan–jul 2026, `0,8875 kr./kWh` / `887,50 kr./MWh` fra `2026-08-01` og uændret i `2027`, BBR-effektbidrag `48,75` → `53,75 kr./m²/år`, abonnement `1.250,00` → `1.743,75 kr./år` for `1,5 m³`-måler og motivationstarif `±2 %/°C` under `30 °C` / over `37 °C` ved fremløb `≥ 65 °C`).
- **Billund Varmeværk a.m.b.a. tilføjet og bekræftet live + 2026/2027-takster ([issue #149](https://github.com/DKAnord/fjernvarme-dk-ha/issues/149), tak til `@Kims2009`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`billund-varmevaerk`, `forsyningId: 0943A6CF-D4F5-47C2-9A1F-32B6BAA3CAD7`, `https://eforsyning.dk/billundvarmevaerk/`, automatisk opgradering fra `eforsyning-custom` — nu **81** live-bekræftede værker og **101/101** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026/2027-takster inkl. moms (`0,525 kr./kWh` / `525,00 kr./MWh` uændret i 2026 og 2027, BBR-effektbidrag `20,00 kr./m²/år` i 2026 / `27,50 kr./m²/år` i 2027, årligt målerbidrag `500,00 kr./år` og motivationstarif `±2 %/°C` under forventet retur / over `+2 °C` neutralzone).

## [1.8.8] - 2026-12-14

### Rettet
- **E|Forsyning: migrér værksopslag, værksliste & normtal til Umbraco 18 API ([issue #143](https://github.com/DKAnord/fjernvarme-dk-ha/issues/143), [issue #144](https://github.com/DKAnord/fjernvarme-dk-ha/issues/144), tak til `@JanSkinnerup` & `@henningpetersen`):** Efter E|Forsynings overgang til Umbraco 18 (`umbraco.eforsyning.dk`) den 14. december 2026 returnerede det hidtidige `GetVaerkSettings`-endpoint HTTP 404 for alle E|Forsyning-værker. Klienten henter nu værksmetadata, live-værksliste og URL/slug-opslag via `GetVaerkerMedEforsyningerForTekniker` samt *Sammenlign forbrug* (`fofScript`) via Umbraco Delivery API v2 (`sammenlignForbrug`), med automatisk fallback til legacy-endpoints.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.8`.

## [1.8.7] - 2026-12-13

### Tilføjet & Rettet
- **Watts On / Aalborg Forsyning: timelig auto-sync, `/utilisations`-temperaturer, dagsaktuelt forbrug & Bilag 2-takstkurve ([PR #142](https://github.com/DKAnord/fjernvarme-dk-ha/pull/142), tak til `@WantedLange`):**
  - **Autoritative `/utilisations`-temperaturer:** Henter nu `HeatingUtilisationService` (`AIT`/`AOT`/`AEOT`) for alle Watts On-varmemålere (også målere med top-of-hour `:00` spot-`TI`/`TO` som Aalborgs Kamstrup Multical 403), cacher resultaterne i `wattson_utilisations`, og skipper redundante kald på baggrundssyncs når gårsdagens døgn er hentet. Indeholder `±5 °C` ΔT-guard på `V` (`utilisationValue`) samt fallback til `AIT − AOT`, og lader `KMDReturnTempSensor` på Watts On vise den vægtede `/utilisations`-returtemperatur (mens seneste spot-måling stadig eksponeres som `latest_hourly_temp` / `latest_hourly_at`).
  - **Konfigurerbart auto-sync-interval (`1/2/3/6/12/24` t):** Ny indstilling `auto_sync_interval_hours` (standard `1 t` på Watts On, `24 t` på øvrige auto-sync-backends) med fuld dansk/engelsk oversættelse, kort-visning og interval-tilpasset opstarts-indhentning.
  - **Dagsaktuelt forbrug (intraday) & aktuel måned på `KMDVolumeSensor`:** Inkluderer igangværende delvise døgn (i dag samt evt. ufuldstændig i går lige efter midnat) i MTD/ÅTD-totaler på Watts On uden at forurene fulddags-gennemsnit eller `latest_reading`, og lader `KMDVolumeSensor` følge aktuel måned (`daily_m3["total"]`).
  - **Aalborg Forsyning 2026/2027-takster & Bilag 2-kurve:** Tilføjet officiel fremløbsafhængig forventet returtemperatur-kurve (`53–84 °C → 39–30 °C`, `±2 %/°C` bonus/tillæg) for 2026 samt 2027-takst (uændret pris).
  - **Opfølgende hærdning (KMD & Hillerød):** Opdaterer nu `daily_m3` friskt ved hver `_enrich_derived()`-kørsel på KMD-målere med timemålt `m³` og forhindrer falsk 400-dages m³-spike ved månedsskift (`total: None`), samt sikrer én fuld 365-dages `/utilisations`-backfill ved opgradering af eksisterende Watts On-opsætninger uden `wattson_utilisations` (fx Hillerød).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.7`.

### Tilføjet & Bekræftet
- **Skårup Fjernvarme tilføjet og bekræftet live + 2026/2027-takster ([issue #140](https://github.com/DKAnord/fjernvarme-dk-ha/issues/140), tak til `@Dude-666`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`skaarup-fjernvarme`, `forsyningId: 96009363-4B95-4D6A-BEB9-AF3B8C6E1C60`, `https://eforsyning.dk/skaarup-fjernvarme/`, automatisk opgradering fra `eforsyning-custom`) med officielle takster for `01.04.2026–31.03.2027` inkl. moms (`0,9525 kr./kWh` / `952,50 kr./MWh`, fast BBR-bidrag `37,50 kr./m²/år`, abonnement `937,50 kr./år` og afkølingsafgift `+1 %/°C` under `25 °C` `ΔT`).
- **Thorsø Fjernvarmeværk a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #141](https://github.com/DKAnord/fjernvarme-dk-ha/issues/141), tak til `@JanSkinnerup`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`thorsoe-fjernvarmevaerk`, `forsyningId: 3BD6914D-1D03-4AEF-B2F9-45EA1281A394`, `https://eforsyning.dk/thorsoefjernvarme/`, automatisk opgradering fra `eforsyning-custom` — nu **79** live-bekræftede værker og **99/99** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026-takster inkl. moms (`0,36865 kr./kWh` / `368,65 kr./MWh`, vandforbrug `2,50 kr./m³`, BBR-effektbidrag `11,75 kr./m²/år`, abonnement `3.882,50 kr./år`).

## [1.8.6] - 2026-12-12

### Rettet
- **Fjern Lovelace-kortressource ved afinstallation ([issue #137](https://github.com/DKAnord/fjernvarme-dk-ha/issues/137), [PR #138](https://github.com/DKAnord/fjernvarme-dk-ha/pull/138), tak til `@mm98`):** Når den sidste config entry for integrationen slettes, fjerner `async_remove_entry` nu automatisk integrationens storage-mode Lovelace-ressource (`/kmd_easy_energy/kmd-easy-energy-card.js` og evt. ældre `/local/js/`-opslag), så dashboards ikke efterlades med 404-kald; i YAML-tilstand logges en advarsel om manuel fjernelse.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.6`.

### Genbekræftet live
- **Varmega a.m.b.a. genbekræftet på `v1.8.5` ([issue #136](https://github.com/DKAnord/fjernvarme-dk-ha/issues/136), tak til `@mm98`):** Allerede aktiv og live-bekræftet som E|Forsyning-værk (`varmega`, `https://eforsyning.dk/varmega/`, `kWh`/`m³`/`°C`) med officielle 2026-takster (`0,675 kr./kWh`, `15,00 kr./m²/år`, `625,00 kr./år`).
- **Struer Energi genbekræftet på `v1.8.5` ([issue #139](https://github.com/DKAnord/fjernvarme-dk-ha/issues/139), tak til `@Frozengato`):** Allerede aktiv og live-bekræftet som KMD Min Forsyning 2-værk (`struer-energi`, `https://struerenergi.dk/selvbetjening/`, lokalt MitID) med officielle 2026-takster (`0,725 kr./kWh`, `10,25 kr./m²/år`, `975,00 kr./år`).

## [1.8.5] - 2026-12-11

### Bekræftet live
- **Næstved Fjernvarme bekræftet live ([issue #135](https://github.com/DKAnord/fjernvarme-dk-ha/issues/135), tak til `@KristofferEriksenPrivate`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** E|Forsyning-værk (`naestved-fjernvarme`, `forsyningId: EB786180-789E-47E4-B19B-3281E87109F5`, `https://eforsyning.dk/naestvedfjernvarme/`, verificeret live på `v1.8.4` med `kWh`, `m³` og `°C` — nu **77** live-bekræftede værker og **97/97** forudfyldte værker med officielle 2026/2027-takster). Officielle 2026/2027-takster inkl. moms er allerede indbygget (`0,69938 kr./kWh` i 2026 / `0,78713 kr./kWh` fra `2027-01-01`, fast bidrag `27,25 kr./m²/år`, abonnement `543,75 kr./år`, motivationstarif `±1,0 %/°C` under `30 °C` / over `45 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.5`.

## [1.8.4] - 2026-12-10

### Tilføjet & Bekræftet
- **Skørping Varmeværk a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #134](https://github.com/DKAnord/fjernvarme-dk-ha/issues/134), tak til `@bk147`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`skorping-varmevaerk`, `forsyningId: D6A03A64-647E-4544-9C1E-1EAE601CDF33`, `https://eforsyning.dk/skoerpingvarmevaerk/`, automatisk opgradering fra `eforsyning-custom` — nu **76** live-bekræftede værker og **97/97** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026-takster inkl. moms (`0,75 kr./kWh` / `750,00 kr./MWh`, målerabonnement `950,00 kr./år` for 1,5–2,5 m³/h, trindelt BBR-arealbidrag `30/25/20/15 kr./m²/år` dokumenteret til valgfrit fast bidrag i ⚙️; 2026 er øveår uden motivationstarif før 2027-ordningen).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.4`.

## [1.8.3] - 2026-12-09

### Tilføjet & Bekræftet
- **Genner, Hellevad og Hovslund Forenede Kraftvarmeværker a.m.b.a. (GHH Fjernvarme) tilføjet og bekræftet live + 2026/2027-takster ([issue #132](https://github.com/DKAnord/fjernvarme-dk-ha/issues/132), tak til `@praun`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`ghh-fjernvarme`, `forsyningId: BFBF459F-C861-4535-91F2-32C0F3875928`, `https://eforsyning.dk/ghh/`, automatisk opgradering fra `eforsyning-custom`) med officielle 2026/27-takster inkl. moms (`0,545 kr./kWh` / `545,00 kr./MWh`, BBR-effektbidrag `35,00 kr./m²/år`, abonnement `2.000,00 kr./år` og motivationstarif `+1 %/°C` kun tillæg over fremløbsafhængigt returtemperatur-loft `50–74 °C → 44–36 °C`).
- **Stoholm Fjernvarme A.m.b.A. tilføjet og bekræftet live + 2026-takster ([issue #133](https://github.com/DKAnord/fjernvarme-dk-ha/issues/133), tak til `@silasolausenolausen`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`stoholm-fjernvarme`, `forsyningId: 841D27E7-73E6-4C14-8EB6-D7CC3B79733B`, `https://eforsyning.dk/stoholmfjernvarme/`, automatisk opgradering fra `eforsyning-custom` — nu **75** live-bekræftede værker og **96/96** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026-takster inkl. moms (`0,65625 kr./kWh` / `656,25 kr./MWh`, fast afgift `18,75 kr./m²/år`, abonnement `1.875,00 kr./år` og motivationstarif `±5,00 kr./MWh/°C` = `±0,005 kr./kWh/°C` ift. `33 °C` årsgennemsnitlig returtemperatur).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.3`.

## [1.8.2] - 2026-12-08

### Tilføjet & Bekræftet
- **Ans Kraftvarmeværk tilføjet og bekræftet live + 2026/2027-takster ([issue #129](https://github.com/DKAnord/fjernvarme-dk-ha/issues/129), tak til `@kbubandt`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`ans-kraftvarmevaerk`, `forsyningId: 8449FD1D-7122-4922-A78C-2D6FB9E39226`, `https://eforsyning.dk/ans/`, automatisk opgradering fra `eforsyning-custom`) med officielle 2026/27-takster inkl. moms (`1,1935 kr./kWh` / `1.193,50 kr./MWh`, trappeinddelt BBR-arealbidrag dokumenteret til indtastning i ⚙️ samt incitamentstarif efter Viborg-modellen `-1 %/°C` bonus / `+2 %/°C` tillæg via `Forv_Retur`).
- **Ringsted Forsyning tilføjet og bekræftet live + 2026/2027-takster ([issue #131](https://github.com/DKAnord/fjernvarme-dk-ha/issues/131), tak til `@Jensen40`):** Tilføjet som dedikeret ✅ **Bekræftet** KMD Min Forsyning 2-værk (`ringsted-forsyning`, `plant=612&utility=0` / `utility 0612000`, `https://ringstedforsyning.dk/min-forsyning`, automatisk opgradering fra `custom` via både portal-URL og KMD `utility`-kode — nu **73** live-bekræftede værker og **94/94** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026- og 2027-takster inkl. moms (`0,57 kr./kWh` / `23,75 kr./m²/år` i 2026; `0,61875 kr./kWh` / `25,00 kr./m²/år` fra `2027-01-01`; årligt målerbidrag `658,83 kr./år`).
- **Hornslet Fjernvarme A.m.b.a. genbekræftet på `v1.8.1` ([issue #130](https://github.com/DKAnord/fjernvarme-dk-ha/issues/130), tak til `@simonruds-sandcraft`):** Allerede aktiv og live-bekræftet som `hornslet-fjernvarme` med officielle 2026-takster (`0,94 kr./kWh`, `4,70 kr./m²/år`, `887,50 kr./år`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.2`.

## [1.8.1] - 2026-12-07

### Tilføjet & Rettet
- **Hillerød Forsyning / Watts On (`HeatingUtilisationService` + energivægtede temperaturer — [issue #36](https://github.com/DKAnord/fjernvarme-dk-ha/issues/36), tak til `@MichaelDepner`):**
  - Når `consumption/recent` mangler målte temperaturer (`TI`/`TO`), henter `WattsOnClient` nu automatisk daglige poster fra `heating/api/v1/devices/{device_id}/utilisations` (`AIT`, `AOT`, `AEOT`, `V`) med blød fejlhåndtering, så frem-/returtemperatur, afkøling (`ΔT`) og værkets dynamiske forventede returtemperatur vises automatisk.
  - Tilføjet tilvalgsbaseret `"temp_weighting": "energy"` i takstlaget (`tariff.py` / `utilities.json` / `eforsyning_mapping.py` / `wattson_mapping.py` / `coordinator.py`), aktiveret for **Hillerød Forsyning**, så temperatur- og forventningsgennemsnit energivægtes efter `kWh` i stedet for `m³` i overensstemmelse med takstbladet (øvrige værker bevarer uændret `m³`-vægtning).
- **Bevar beregnede bonus-/strafgrænser efter synkronisering (`coordinator.py`):** Rettelse i `async_sync_kmd` og `_async_finish_backend_sync`, så `_base_meta()` ikke overskriver `_enrich_derived()`'s dynamiske/værkspecifikke `bonus_temp` og `penalty_temp` med standardværdierne `30.0` / `40.0` lige efter synkronisering.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.1`.

### Bekræftet live
- **Frederiksberg Forsyning bekræftet live ([issue #96](https://github.com/DKAnord/fjernvarme-dk-ha/issues/96), tak til `@dabstar`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** (`frederiksberg-forsyning`, Webtools 3, verificeret live på `v1.6.0`).
- **Verdo Varme (Randers) bekræftet live ([issue #127](https://github.com/DKAnord/fjernvarme-dk-ha/issues/127) & [issue #67](https://github.com/DKAnord/fjernvarme-dk-ha/issues/67), tak til `@kim-nielsen`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** (`verdo-randers`, Verdo Selvbetjening med både MitID og e-mail/adgangskode på `v1.8.0` — nu **71** live-bekræftede værker ud af **92** forudfyldte værker).

## [1.8.0] - 2026-12-06

### Tilføjet (E|Forsyning, nye daglige sensorer, kort-grafer & udetemp-korrelation — [issue #124](https://github.com/DKAnord/fjernvarme-dk-ha/issues/124))
- **Nye daglige sensorer med langtidsstatistik (`state_class: measurement`):**
  - **`sensor.<værk>_forward_temperature` (`Fremløbstemperatur`, `°C`):** Viser seneste målte fremløbstemperatur på tværs af backends (`E|Forsyning Tempfrem`, `KMD CoolingData`, `Watts On`) med automatisk capability-detektion (`CAP_FORWARD_TEMP`).
  - **`sensor.<værk>_expected_return_temperature` (`Forventet returtemperatur`, `°C`):** Eksponerer værkets forventede returtemperatur (`E|Forsyning Forv_Retur`) eller automatisk fremløbskurve (`CAP_EXPECTED_RETURN`).
  - **`sensor.<værk>_cooling` (`Afkøling ΔT`, `°C`):** Aktiveret for både `E|Forsyning` (`Afkoling` med `fremløb − retur`-fallback) og `KMD`/`Watts On` med fremløb+retur samt automatisk bagudrettet udfyldning fra eksisterende cache.
  - **`sensor.<værk>_latest_day_energy` (`Energi (seneste døgn)`, `kWh`)** og **`sensor.<værk>_latest_day_volume` (`Volumen (seneste døgn)`, `m³`):** Eksponerer seneste komplette døgns energi (inkl. udetemp/HDD-attributter) og vandvolumen med `measurement`-langtidsstatistik på tværs af backends.
  - **`sensor.<værk>_latest_day_expected_energy` (`Forventet energi (seneste døgn)`, `kWh`)** og **`sensor.<værk>_latest_day_expected_volume` (`Forventet volumen (seneste døgn)`, `m³`):** Parser `ForventetForbrugENG1` / `ForventetForbrugM3` fra `E|Forsyning` og opretter kun entiteterne, når værket faktisk leverer positive forventede tal (`CAP_EXPECTED_ENERGY` / `CAP_EXPECTED_VOLUME`).
- **Selvskjulende visualiseringer på dashboard-kortet:**
  - Ny graf **🔥 Fremløb vs. Retur & Afkøling (`ΔT`)** med skraveret `ΔT`-bånd og valgfri forventet returkurve (falder blødt tilbage til dagsdata ved <2 måneder; skjules helt uden fremløbsdata).
  - Ny graf **💧 Daglig volumen (`m³`)** med valgfri forventet `m³`-kurve og `ΔT °C`-linje samt `m³` + forventet `kWh` på seneste døgns energigraf og udgiftstile (skjules helt uden daglig volumen).
  - **❄️ Afkøling-KPI** vises nu også ved siden af returtemperatur med `Fremløb − Retur`, når begge måles.
- **Daglig udetemperatur-korrelation & varmesignatur-graf:**
  - `insights.py` beregner nu daglig lineær varmesignatur (`kWh` vs. døgnmiddel-udetemperatur over seneste 120 komplette dage, inkl. stykvis baseload-knæk ved varme dage `>17 °C`, `kWh/°C`-hældning, `kr./°C`, `R²` og seneste døgn mod temperaturforventning).
  - Vises i den nye scatter-graf **🌡️ Forbrug vs. Udetemperatur** med trendlinje samt i det opgraderede **Indsigter**-kort (skjules helt ved `<10` parrede dage eller `<3 °C` temperaturspænd).

### Bekræftet live
- **Verdo Varme (Herning) bekræftet live ([issue #123](https://github.com/DKAnord/fjernvarme-dk-ha/issues/123) `@fiing` & [issue #126](https://github.com/DKAnord/fjernvarme-dk-ha/issues/126) `@pcv14`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** (`verdo-herning`, `https://selvbetjening.verdo.dk/`, verificeret live med både **e-mail + adgangskode** og **MitID**, `kWh`/`m³`/`°C` samt officielle 2026/2027-takster).
- **Solrød Fjernvarme bekræftet live ([issue #125](https://github.com/DKAnord/fjernvarme-dk-ha/issues/125), tak til `@MerlinSmiles`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** E|Forsyning-værk (`solrod-fjernvarme`, `https://eforsyning.dk/sfv-amba/`, verificeret live med `kWh`/`m³`/`°C` og officielle 2026-takster — nu **69** live-bekræftede værker ud af **92** forudfyldte værker).

### Rettet (Verdo Selvbetjening — [issue #127](https://github.com/DKAnord/fjernvarme-dk-ha/issues/127), tak til `@kim-nielsen`)
- **Bevarelse af foregående års (`2025`) månedsgrafer på tværs af synkroniseringer:** `apply_verdo_data()` bevarer nu cached `monthly_2025` (forbrug og afkøling) samt `annual["2025"]` ved efterfølgende inkrementelle synkroniseringer (`first_sync=False`), i stedet for at `apply_daily_readings()` overskrev dem til tomt, fordi foregående år ligger uden for det rullende døgnvindue.
- **Manglende 2026-månedsbjælker (fx jan–sep) & automatisk engangs-genindlæsning:** `VerdoClient.fetch()` og `apply_verdo_data()` filtrerer nu tomme `0,0`-døgnpladsholdere fra (også bagudrettet i eksisterende caches), når portalen har positive månedstal, falder pr. måned/døgn tilbage til `m³ × ΔT × 1,163` ved blandede historikker, og udløser automatisk én fuld genindlæsning ved næste synkronisering for berørte caches (`history_v2`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.8.0`.

## [1.7.8] - 2026-12-05

### Tilføjet & Bekræftet
- **Struer Energi bekræftet live ([issue #121](https://github.com/DKAnord/fjernvarme-dk-ha/issues/121), tak til `@kraen`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD Min Forsyning 2-værk (`struer-energi`, `https://struerenergi.dk/selvbetjening/`, verificeret live med lokalt MitID og `kWh`/`m³`-måling samt officielle 2026-takster).
- **Glostrup Forsyning tilføjet og bekræftet live + 2026-takster ([issue #122](https://github.com/DKAnord/fjernvarme-dk-ha/issues/122), tak til `@Jermo66`):** Tilføjet som dedikeret ✅ **Bekræftet** KMD Min Forsyning 2-værk (`glostrup-forsyning`, `plant=364&utility=5` / `utility 0364005`, `https://glostrupforsyning.dk/selvbetjening/min-forsyning`, automatisk opgradering fra `custom` via både portal-URL og KMD `utility`-kode — nu **67** live-bekræftede værker og **92/92** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026-takster inkl. moms (`120,50 kr./GJ` = `0,4338 kr./kWh`, administrationsbidrag `1.053,50 kr./år`, `GJ`/`m³`-måling med automatisk omregning til `kWh`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.8`.

## [1.7.7] - 2026-12-04

### Tilføjet & Bekræftet
- **Kerteminde Forsyning bekræftet live ([issue #116](https://github.com/DKAnord/fjernvarme-dk-ha/issues/116), tak til `@helgedk`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD Min Forsyning 2-værk (`kerteminde-forsyning`, `https://www.kertemindeforsyning.dk/minforsyning-forbrugsapp`, verificeret live med lokalt MitID og `MWh`/`m³`-måling samt officielle 2026-takster).
- **Hinnerup Fjernvarme tilføjet og bekræftet live + 2026-takster ([issue #117](https://github.com/DKAnord/fjernvarme-dk-ha/issues/117), tak til `@ExcaliburDk`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`hinnerup-fjernvarme`, `forsyningId: 10340F7C-C2B6-4009-BFFD-135C92EDC28A`, `https://eforsyning.dk/hinnerupfjernvarme/`, automatisk opgradering fra `eforsyning-custom`) med officielle 2026-takster inkl. moms (`0,52875 kr./kWh` / `528,75 kr./MWh`, BBR-boligareal `26,25 kr./m²/år`, standard 1,5 m³-målerleje `343,75 kr./år` og motivationstarif `±2 %/°C` uden for `30–37 °C` ved fremløb `≥ 65 °C`).
- **Løgten-Skødstrup Fjernvarmeværk A.m.b.a tilføjet og bekræftet live + 2026/2027-takster ([issue #120](https://github.com/DKAnord/fjernvarme-dk-ha/issues/120), tak til `@chpetersen`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`logten-skodstrup-fjernvarmevaerk`, `forsyningId: 159C8291-DC56-4400-B1C5-55E766DB05D6`, `https://eforsyning.dk/loegtenvarme/`, automatisk opgradering fra `eforsyning-custom` — nu **65** live-bekræftede værker og **91/91** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026/2027-takster inkl. moms (`0,7875 kr./kWh` / `15,00 kr./m²/år` / `893,75 kr./år` i 2026; `0,815 kr./kWh` / `21,25 kr./m²/år` / `937,50 kr./år` fra `2027-01-01`; afkølingstillæg `+1 %/°C` ved årsafkøling `ΔT < 30 °C`).
- **Vejle Fjernvarme bekræftet live ([issue #109](https://github.com/DKAnord/fjernvarme-dk-ha/issues/109), tak til `@riisgaard`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** E|Forsyning-værk (`vejle-fjernvarme`, `https://www.vejlefjernvarme.dk/eforsyning/`, verificeret live med `kWh`, `m³` og `°C` samt automatisk synkronisering og officielle 2026-takster).

### Rettet (Verdo Selvbetjening & MitID)
- **Verdo & MitID read-timeout-robusthed ([issue #118](https://github.com/DKAnord/fjernvarme-dk-ha/issues/118), tak til `@kim-nielsen`):**
  - `VerdoSession`, `VerdoMitIDAuthenticator` og `VerdoClient` bruger nu `45 s` HTTP-timeout som standard (inkl. `UrllibSession.default_timeout`), så langsomme svar fra `selvbetjening.verdo.dk` / FoxIDs / Nets eID Broker ikke afbrydes for tidligt.
  - `VerdoMitIDAuthenticator.poll_once()` og `KMDMitIDAuthenticator.poll_once()` fanger nu `TimeoutError` / `URLError` / SSL read-timeouts på MitID's long-poll og fortsætter polling-løkken (`status: "waiting"`) i stedet for at afbryde flowet.
  - Idempotente GET-kald i `VerdoClient` og `_hydrate_session_and_token` (`/login`, `/login?doauthenticate=1`, `/mit-forbrug`, `dr-usercontracts` og `listchartdata.ashx`) prøver automatisk én gang igen ved read-timeout og melder konkret, anonymiseret trin-/endepunktsfejl (`VerdoError`) ved vedvarende timeout, mens timeopslag afbrydes blødt og bevarer allerede hentede års-, måneds- og døgndata.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.7`.

## [1.7.6] - 2026-12-03

### Tilføjet & Bekræftet (E|Forsyning)
- **Svogerslev Fjernvarme A.m.b.a tilføjet og bekræftet live + 2026/2027-takster ([issue #115](https://github.com/DKAnord/fjernvarme-dk-ha/issues/115), tak til `@dyrlund`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`svogerslev-fjernvarme`, `forsyningId: AF8EC598-4CCC-426D-BC1E-6471908DCDB2`, `https://eforsyning.dk/svogerslevfjernvarme/`, automatisk opgradering fra `eforsyning-custom` inkl. portal-alias `svogerslevfjernvarme.dk/eforsyning/` — nu **61** live-bekræftede værker og **89/89** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026/2027-takster inkl. moms (`0,750 kr./kWh` / `750,00 kr./MWh` og andelshaverbidrag `4.812,50 kr./år` i 2026; `0,78125 kr./kWh` / `781,25 kr./MWh` og `5.125,00 kr./år` fra `2027-01-01`; ikke-andelshavere kan angive effektbidrag + abonnementsbidrag i ⚙️).

### Rettet (Verdo Selvbetjening)
- **Verdo kontraktvalg i portalsession før grafopslag & nul-værdi-sikring ([issue #108](https://github.com/DKAnord/fjernvarme-dk-ha/issues/108), tak til `@ThomasOlsson`):**
  - `VerdoClient.fetch()` indlæser nu `GET /mit-forbrug?cid=<cid>&category=heat&measure=energy&contract=<contract>&unit=kWh&active=<1|0>` umiddelbart efter `_select_contract()` og før det første `listchartdata.ashx`-kald (både ved e-mail + adgangskode, MitID og genlogin), så den valgte varmekontrakt bindes i Tangora-sessionen (især på delegerede brugerkonti).
  - Tilføjet sikring mod uvalgt kontrakt: returnerer flerårige energi- og volumengrafer kun `0`-værdier uden `nodata`-besked, genindlæser `fetch()` kontraktsiden én gang og kaster `VerdoError` ved vedvarende 0-serier (samt en ekstra kontrol på måneds-/døgnserier), så historikken ikke forurenes med falske 0-tal.
- **Ikke-blokerende `urllib`/SSL-initialisering på Home Assistants event-loop ([issue #108](https://github.com/DKAnord/fjernvarme-dk-ha/issues/108), tak til `@ThomasOlsson`):** `UrllibSession.opener` initialiseres nu dovent (og `VerdoSession` opretter ikke længere openeren to gange), og `VerdoClient` instantieres inde i executor-jobbet i både `async_validate_verdo_password` (`config_flow.py`) og `async_sync_verdo` (`coordinator.py`), så `load_default_certs` / `set_default_verify_paths` ikke længere udløser blokerende kald på event-loopet ved opsætning og synkronisering.

### Rettet (KMD Easy Energy / Min Forsyning 2)
- **Begræns `m³`/`°C`-timeopslag til dags dato frem for månedens slutning ([issue #114](https://github.com/DKAnord/fjernvarme-dk-ha/issues/114), tak til `@Klokke3300`):** `KMDEasyEnergyCoordinator._async_fetch_from_kmd()` begrænser nu `ZoomLevel=3`-timehentning for `m³` og `°C` til dags dato (+1 dag ekskl.) i stedet for månedens sidste dag + 1 (f.eks. `2027-01-01` i december), så synkronisering i starten af måneden ikke forespørger fremtidige dage eller udløser unødige dag-for-dag-fallbackkald.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.6`.

## [1.7.5] - 2026-12-02

### Bekræftet
- **Kjellerup Fjernvarme bekræftet live ([issue #107](https://github.com/DKAnord/fjernvarme-dk-ha/issues/107), tak til `@tbundgaaard`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** E|Forsyning-værk (`kjellerup-fjernvarme`, `https://eforsyning.dk/kjellerupfjernvarme-varme/`, verificeret live med `kWh`, `m³` og `°C` samt officielle 2026/2027-takster).
- **Lolland Forsyning bekræftet live ([issue #112](https://github.com/DKAnord/fjernvarme-dk-ha/issues/112), tak til `@graenge`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD Min Forsyning 2-værk (`lolland-forsyning`, `https://lollandforsyning.dk/kunde/varme/`, verificeret live med lokalt MitID og `kWh`/`m³`-måling samt officielle 2026-takster — nu **60** live-bekræftede værker).

### Rettet (MitID QR & dashboard-kort)
- **MitID QR-/engangskode-visning på dashboard-kort & tydeligere HA-notifikation ([issue #113](https://github.com/DKAnord/fjernvarme-dk-ha/issues/113), tak til `@helgedk`):**
  - `custom:kmd-easy-energy-card` viser nu altid den levende MitID QR-/engangskode-boks, også når synkroniseringsbjælken er skjult (`show_sync_bar: false`) og synkronisering startes via knappen **Synkroniser MitID** (`button.<værk>_sync`), og genopretter MitID WebSocket-abonnementet automatisk i `connectedCallback()` efter DOM-genmontering.
  - Home Assistant-notifikationen ved `qr_ready` oplyser nu eksplicit, at QR-koden vises på dashboard-kortet **Dansk Fjernvarme: Dashboard** (ikke på enheds-/integrationssiden).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.5`.

## [1.7.4] - 2026-12-02

### Rettet (KMD Easy Energy / Min Forsyning 2)
- **KMD HTTP 500-robusthed & anonymiseret endepunkts-diagnostik ([issue #111](https://github.com/DKAnord/fjernvarme-dk-ha/issues/111), tak til `@graenge`):**
  - `KMDClient.get_hourly_with_fallback()` fanger nu HTTP 5xx/4xx-fejl (undtagen `401`/`403`) på det samlede fler-dages `ZoomLevel=3`-kald og falder tilbage til dag-for-dag-hentning med en indledende 1-dags-probe (så en måler uden timeopløsning stopper efter ét kald i stedet for op til 31 kald).
  - `KMDEasyEnergyCoordinator._async_fetch_from_kmd()` beskytter nu delvise/sekundære opslag (`Daily ZoomLevel=2` når månedlige tal lykkedes, `Hourly ZoomLevel=3`, samt `m³`/`°C`-timeopslag) mod at vælte hele synkroniseringen og kassere opdagede måleenheder (`available_units`) ved KMD HTTP 500, mens `401`/`403` fortsat bobler op som `KMDLoginError`.
  - KMD API-fejl (`KMD API-fejl (HTTP <kode> på /api/...)`) og Home Assistant-loggen viser nu den nøjagtige, persondatafri KMD API-sti, hvis et påkrævet kald fejler.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.4`.

## [1.7.3] - 2026-12-02

### Rettet (E|Forsyning & automatisk synkronisering)
- **E|Forsyning timeout-håndtering & automatisk genforsøg ([issue #109](https://github.com/DKAnord/fjernvarme-dk-ha/issues/109), tak til `@riisgaard`):**
  - `EforsyningClient` bruger nu `45 s` HTTP-timeout (samme som Watts On og Webtools) i stedet for `20 s` og fanger nu også `TimeoutError` i alle API-kald, så langsomme morgensvar på valgfri kald (`afMaanedsvis`, `getberegnregnskab`) fejler blødt uden at vælte hele synkroniseringen, mens fejl på daglige aflæsninger bobler op med konkret endepunkt/fejltype i stedet for en tom `"Fejl: E|Forsyning-fejl"`.
  - `KMDEasyEnergyCoordinator` viser nu fejltypen ved tomme undtagelser (`E|Forsyning-fejl (<Type>)`) og planlægger **ét automatisk genforsøg efter 15 minutter** ved forbigående fejl under automatisk synkronisering (springes over ved egentlige login-fejl og ryddes op ved manuel synkronisering eller genindlæsning).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.3`.

## [1.7.2] - 2026-12-02

### Rettet (Verdo Selvbetjening)
- **Verdo kontrakt-polling efter login & `<meta name="me">` ([issue #108](https://github.com/DKAnord/fjernvarme-dk-ha/issues/108), tak til `@ThomasOlsson`):**
  - `VerdoClient.list_heat_contracts()` poller nu `dr-usercontracts?filter=token$eq:<me>$and:active$eq:1` (2 s → 3 s → 5 s, op til 75 s / 16 forsøg, inkl. en enkelt `/mit-forbrug`-opvarmning og et afsluttende ufiltreret opslag), når Tangora returnerer `count: 0` lige efter login — f.eks. på delegerede brugerkonti — i stedet for at give op efter ~1 sekund. Hvis ikke-varme-kontrakter allerede er indlæst, stoppes der straks, og antal forsøg/forløbet tid logges anonymiseret på debug-niveau.
  - `_extract_verdo_token()` læser nu udelukkende `<meta name="me">` (bruger-GUID til `dr-usercontracts`) og falder ikke længere tilbage til `<meta name="token">` (session keep-alive-token), men henter i stedet `/mit-forbrug` ved behov.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.2`.

## [1.7.1] - 2026-12-02

### Rettet (Verdo Selvbetjening)
- **Verdo-login følger `/login?doauthenticate=1`-viderestilling ([issue #108](https://github.com/DKAnord/fjernvarme-dk-ha/issues/108), tak til `@ThomasOlsson`):** Når OIDC-callback på `selvbetjening.verdo.dk` lander på `/default.aspx` med tom `<meta name="me">` og Tangora-JavaScript-viderestillingen `location.href='/login?doauthenticate=1'` (i stedet for en direkte meta-refresh), følger `_hydrate_session_and_token` nu `GET /login?doauthenticate=1` før `/api/usergroups` og `/mit-forbrug`, så portalsession og brugertoken etableres korrekt ved både e-mail + adgangskode og MitID.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.1`.

## [1.7.0] - 2026-12-01

### Tilføjet (Ny platform: Verdo Selvbetjening)
- **Ny backend `verdo` for Verdo Varme Randers & Herning ([issue #67](https://github.com/DKAnord/fjernvarme-dk-ha/issues/67), tak til Anders Præst):**
  - Tilføjer **Verdo Varme (Randers)** (`verdo-randers`) og **Verdo Varme (Herning)** (`verdo-herning`) på `https://selvbetjening.verdo.dk/` under status 🧪 **Afventer 1. live-test** *(nu **88/88** forudfyldte værker med officielle 2026/2027-takster)*.
  - **Fleksibelt login (MitID Privat eller e-mail + adgangskode):** Understøtter både **100 % lokalt MitID** (`oidcid=1` via FoxIDs OIDC + Nets eID Broker direkte i Home Assistant) og **e-mail + adgangskode** (`oidcid=2` med automatisk daglig synkronisering og valg af varmekontrakt ved flere aftaler). Loginmetode kan skiftes under *Genkonfigurer*, og alle tokens/adgangsdata redigeres i *Diagnostics*.
  - **Time-, døgn-, måneds- & årsdata samt dedikeret afkøling (`ΔT`):** Henter direkte forbrug i `kWh`/`MWh` og `m³` samt 24-timers forbrugsprofil (med sikker `m³ × ΔT × 1,163`-afledning hvis energidata mangler og automatisk filtrering af foreløbige 0-dage), og eksponerer **`sensor.<værk>_cooling` (`Afkøling ΔT`, `°C`)** strengt adskilt fra returtemperatur.
  - **Officielle 2026/2027-takster:** Indbygget takstblad inkl. moms for **Verdo Varme (Randers)** (`0,5963 kr./kWh`, `10,00 kr./m²/år`, `500,00 kr./år` i 2026; `0,6875 kr./kWh`, `11,00 kr./m²/år`, `600,00 kr./år` fra `2027-02-01`, min. `25 °C` årsafkøling) og **Verdo Varme (Herning)** (`0,4200 kr./kWh`, `3,1250 kr./m³`, `15,375 kr./m²/år`, `937,50 kr./år` i 2026; `0,4612 kr./kWh`, `3,1250 kr./m³`, `15,375 kr./m²/år`, `600,00 kr./år` fra `2027-01-01`).

### Bekræftet & Opdateret (E|Forsyning)
- **Skive Fjernvarme bekræftet live + 2027-takst ([issue #105](https://github.com/DKAnord/fjernvarme-dk-ha/issues/105), tak til `@jepperl`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** E|Forsyning-værk (`skive-fjernvarme`, `https://eforsyning.dk/skivefjernvarme/`, verificeret live med `kWh`, `m³` og `°C` — nu **58** live-bekræftede værker) samt tilføjet officielle 2027-takster inkl. moms pr. `2027-01-01` (`0,84 kr./kWh` / `840,00 kr./MWh`, uændret arealbidrag `27,50 kr./m²/år`, abonnement `625,00 kr./år` og asymmetrisk motivationstarif `-2 %/°C` bonus / `+1 %/°C` tillæg over `+5 °C` via `Forv_Retur`).

### Rettet & Vedligehold
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.7.0`.

## [1.6.0] - 2026-11-30

### Tilføjet & Bekræftet (E|Forsyning-værker)
- **SONFOR Varme bekræftet live ([issue #99](https://github.com/DKAnord/fjernvarme-dk-ha/issues/99), tak til `@DevNullGamer`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** E|Forsyning-værk (`sonfor-varme`, `https://eforsyning.dk/sonfor/`, verificeret med `kWh`, `m³` og `°C`) inkl. officielle 2026- og 2027-takster.
- **Mosede Fjernvarmeværk a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #100](https://github.com/DKAnord/fjernvarme-dk-ha/issues/100), tak til `@PerseusDK`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`mosede-fjernvarmevaerk`, `forsyningId: CA63442F-C524-4FA0-A8FC-BDBC688D0E2D`, `https://eforsyning.dk/mosede/`, automatisk opgradering fra `eforsyning-custom`) med officielle 2026-takster inkl. moms (`0,4197 kr./kWh` variabel + `0,60868 kr./kWh` 3-års gennemsnitsbidrag = `1,02838 kr./kWh`, `6,83 kr./m²/år`, `2.093,74 kr./år` enhedsbidrag).
- **Løkken Varmeværk A.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #101](https://github.com/DKAnord/fjernvarme-dk-ha/issues/101), tak til `@r6hcmc`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`lokken-varmevaerk`, `forsyningId: 54EA9177-8AAB-4D90-8E08-66694AD324E4`, `https://eforsyning.dk/lokken/`, automatisk opgradering fra `eforsyning-custom`) med officielle 2026-takster inkl. moms (`0,44375 kr./kWh`, `23,65 kr./m²/år`, `2.343,75 kr./år` fast abonnement + målerleje samt `±1 %/°C` fremløbsafhængig motivationstarif).
- **Trustrup-Lyngby Varmeværk A.m.b.a. tilføjet og bekræftet live + 2026/2027-takster ([issue #102](https://github.com/DKAnord/fjernvarme-dk-ha/issues/102), tak til `@cm7raul7`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`trustrup-lyngby-varmevaerk`, `forsyningId: 6D41BB37-CDD5-45ED-8E49-E81C97804BE0`, `https://eforsyning.dk/tlv-varme/`, automatisk opgradering fra `eforsyning-custom` — nu **57** live-bekræftede værker og **86/86** forudfyldte værker med officielle 2026/2027-takster) med officielle 2026/2027-takster inkl. moms (Zone 1: `0,57125` / `0,61 kr./kWh`, BBR `30,00` / `31,25 kr./m²/år`, målerbidrag `1.000,00` / `1.050,00 kr./år` samt asymmetrisk motivationstarif `-1 %/°C` bonus under `30 °C` og `+2 %/°C` tillæg over `35 °C`, maks. `25 %`).

### Tilføjet (Ny platform: KMD EnergyKey / Webtools 3)
- **Ny backend `webtools` for Frederiksberg Forsyning ([issue #96](https://github.com/DKAnord/fjernvarme-dk-ha/issues/96), tak til `@dabstar`):**
  - Migrerer **Frederiksberg Forsyning** (`frederiksberg-forsyning`) til **KMD EnergyKey / Webtools 3** (`https://webtools.frb-forsyning.dk/`) og tilføjer generisk valgmulighed **Andet KMD EnergyKey / Webtools-værk** (`webtools-custom`).
  - **Login uden MitID & daglig auto-synk:** Logger ind via `/wts/login` med brugernavn og adgangskode (inkl. håndtering af `HTTP 500` + `errorCode: 902`, `Session-Id`/`wt3SessionId`, valg af aktiv `district_heating`-måler fra `/wts/itemGroups` samt understøttelse af flere målere og *Genkonfigurer*), synkroniserer automatisk dagligt (og manuelt via `kmd_easy_energy.sync`), og redigerer alle legitimationsoplysninger og interne ID'er i *Diagnostics*.
  - **Strikt TLS med GoDaddy R1-cross-G2 mellemliggende certifikat:** Indbygget certifikatvalidering (`build_webtools_ssl_context`), så portaler uden mellemliggende cross-sign kæde i standard `certifi`/OpenSSL-storen forbindes sikkert med fuld hostname- og certifikatkontrol (aldrig deaktiveret TLS-verifikation).
- **Forbrug, budgetprognose & dedikeret afkøling (`ΔT`):**
  - Henter døgnforbrug (`month_by_days`), nylige døgn på timebasis (`day_by_hours`) til 24-timers forbrugsprofilen (med sikker `>= 0.0` afskæring for modregnings-/korrektionstimer, korrekt filtrering af ufærdige timer `complete: false, null: true` og fuld historik i Home Assistant Energy via døgnstatistik), samt ÅTD-forbrug vs. budget fra `/wts/overviewDistrictHeating/`.
  - **Ny `cooling`-capability, sensor & kortvisning:** Når en Webtools-portal rapporterer `penaltyType: "Cooling"` / afkølingssensor (`none@celcius`), oprettes **`sensor.<værk>_cooling` (`Afkøling (ΔT)`)**, og både `custom:kmd-easy-energy-card` og `custom:dansk-forbrug-card` viser dedikeret KPI, månedssøjlegraf mod forsyningens målinterval samt indsigt — strengt adskilt fra `return_temperature`, fordi *højere* `ΔT` er bedre.
- **Frederiksberg Forsyning 2027-takst:** Tilføjet officielle 2027-priser pr. `2027-01-01` inkl. moms (`0,61716 kr./kWh` / `617,16 kr./MWh`, fast arealbidrag `27,50 kr./m²/år`, dårlig afkølingstillæg `+0,00531 kr./kWh/°C` over `50 °C`).

### Tilføjet (E|Forsyning: Sammenlign forbrug / normtal)
- **Normtal for lignende ejendomme ([PR #104](https://github.com/DKAnord/fjernvarme-dk-ha/pull/104), tak til `@Lundte`):** E|Forsyning-backenden henter nu én gang pr. sync værkets *Sammenlign forbrug*-benchmark (`api/getnormtal` med værkets offentlige FOF-script fra Umbraco-siden `sammenlign-forbrug`) og eksponerer det som attributten `benchmark` på `sensor.<værk>_overview` (`normtal_kwh_per_m2` / `normtal_m3_per_m2`, `realiseret_kwh_per_m2` / `realiseret_m3_per_m2`, `area_m2`, `year`, `insufficient_data`) samt som ny sensor `sensor.<værk>_normtal_similar_properties` (`kWh/m²` eller `m³/m²`). Hentningen er fail-soft: mangler siden/scriptet, eller fejler kaldet, fortsætter sync uændret og sidst kendte værdi bevares. Sensoren oprettes kun, når værket faktisk leverer et normtal (KMD, Watts On og Webtools er uændrede).

### Rettet
- **Kortets returtemperatur-indstillinger bevarer automatisk `Forv_Retur`-kurve ([issue #70](https://github.com/DKAnord/fjernvarme-dk-ha/issues/70), tak til `@simonruds-sandcraft`):** Indstillingspanelet (`⚙️`) på E|Forsyning / ikke-MitID værker forudfylder og fastfryser ikke længere automatiske `Forv_Retur`- eller dynamiske fremløbsgrænser, når der gemmes varmepris, faste bidrag eller boligareal; nulstilling til `0` nulstiller nu både `bonus_temp` og `penalty_temp`, og ved aktiv manuel overstyring vises en 1-klik knap `↳ Brug automatisk forventet retur`.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.6.0`.

## [1.5.2] - 2026-11-29

### Tilføjet & Bekræftet
- **Galten Varmeværk bekræftet live ([issue #92](https://github.com/DKAnord/fjernvarme-dk-ha/issues/92), [#94](https://github.com/DKAnord/fjernvarme-dk-ha/issues/94), [#97](https://github.com/DKAnord/fjernvarme-dk-ha/issues/97), tak til `@Sgadegaard`, `@Anders-k91` og `@RKOvlesen`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD Easy Energy-værk (`galten-varmevaerk`, verificeret live med lokalt MitID samt `MWh`/`m³`-måling).
- **Varmega a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #93](https://github.com/DKAnord/fjernvarme-dk-ha/issues/93), tak til `@jolesen92`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`varmega`, `forsyningId: 70972368-A45E-4D20-B24F-06FD41B22863`, `https://eforsyning.dk/varmega/`, automatisk opgradering fra `eforsyning-custom`) med officielle 2026-takster inkl. moms: forbrugsbidrag `0,675 kr./kWh` (`675,00 kr./MWh`), effektbidrag privat `15,00 kr./m²/år`, måleromkostninger `625,00 kr./år` samt returtemperaturbidrag `±1,5 %/°C` ift. fremløbsafhængigt `7,5 °C` neutralbånd (`30,9–38,4 °C` ved `65 °C` fremløb).
- **Vildbjerg Varme A/S tilføjet og bekræftet live + 2026-takster ([issue #95](https://github.com/DKAnord/fjernvarme-dk-ha/issues/95), tak til `@maxiimusDK`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`vildbjerg-varme`, `forsyningId: A931B607-13BB-4306-AEB2-619B7DCEC992`, `https://eforsyning.dk/vtvvarme/`, automatisk opgradering fra `eforsyning-custom` — nu **53** live-bekræftede værker og **83/83** forudfyldte værker med officielle 2026/2027-takster) med begge officielle 2026-takstblade inkl. moms: `0,1925 kr./kWh` (`192,50 kr./MWh`) jan–mar 2026 og `0,27125 kr./kWh` (`271,25 kr./MWh`) fra `2026-04-01`, `3,75 kr./m³` vandmængdepris, effektbidrag `15,00 kr./m²/år` samt abonnementsbidrag `1.875,00 kr./år`.

### Rettet & Forbedret (E|Forsyning automatisk aconto & varmeregnskab)
- **Automatisk efterhentning af aconto efter opgradering:** Opgraderer en eksisterende E|Forsyning-installation fra `v1.4.x` (hvor dagens automatiske synkronisering kl. `06:17` allerede har kørt uden `billing_summary`), starter integrationen automatisk ét baggrunds-sync ~15 sek. efter opstart (samt efter *Gem* under indstillinger), så automatisk aconto og restbeløb vises uden manuelt klik.
- **Håndtering af `Restance` / `Ikke betalt acontorate` & mindre gebyrer i `api/getberegnregnskab`:** Afstemmer nu `linieType 18`-restanceposter korrekt mod `linieType 20` (*Forventet indbetalt*), bevarer eksplicitte `Til indbetaling` / `Til udbetaling`-linjer ved f.eks. 100 kr. PBS-gebyr eller overført saldo (mens modstridende `Til gode`-linjer stadig afvises), udvider nøgleord for total-/resultattexter og sætter også `&anr=0` i URL-forespørgslen ved `aktivnr=0`-fallback.
- **Tydeligere E|Forsyning auto-aconto i UI & opsætning:** Præciserer i `Konfigurer` og på kortets `⚙️`-panel, at `0` = automatisk aconto fra E|Forsyning (inkl. 1-klik knap `↳ Brug automatisk aconto fra E|Forsyning (0)` ved aktiv manuel overstyring), og viser tydeligt kilde (`· fra E|Forsyning` vs. `· manuel aconto` / `kalenderårs-estimat 1/1–31/12`) på KPI-flisen `⚖️ Restbeløb vs. aconto`.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.5.2`.

## [1.5.1] - 2026-11-28

### Rettet & Sikret (økonomiske beregninger mod falsk "Til gode")
- **Streng spærre på manuel `Restbeløb vs. aconto` (Model B — aldrig æbler mod pærer):**
  - På KMD, Watts On og ved manuel prisoverstyring beregnes `Restbeløb til fakturering` / `"Til gode"` **kun**, når alle værkets kendte faste bidrag (både arealbidrag inkl. boligareal og evt. fast målerabonnement `suggested_fixed_fee_dkk_per_year`) og evt. `m³`-gennemstrømningsafgift er fuldt udfyldt/dækket. Mangler dele af de faste bidrag eller `m³`-data, holdes `excludes_fixed_fees: true` / `settlement` skjult (samt med hjælpenote om årsagen), og eventuelle gamle `settlement`-entiteter fjernes automatisk fra entitetsregistret.
  - Fjernet 1-klik genvejsknappen `↳ Brug faktureret i <år>` i kortet på KMD samt fjernet koblingen fra KMD's kontoudtog (`billing.total_<år>_kr`) ind i aconto-modregningen, så kvartalsafregning (f.eks. Kredsløb), månedsafregning (10-post vindue) og multiforsyningsregninger (vand/spildevand/affald) ikke kan give falske besparelser. Kort og sensor markerer tydeligt `kalenderårs-estimat 1/1–31/12`.
- **Graddagsprognose forankret til seneste komplette aflæsning:**
  - `forecast_annual` og `kwh_per_hdd` forankres nu til **seneste komplette aflæsningsdato** (`degree_day.as_of_date`) frem for dagens dato på uret, og `daily.days` bruger måned/år fra selve `daily`-datasættet — så manglende MitID-synkronisering i november/december aldrig får den forventede årsudgift til at krympe dag for dag.
- **`m³`-volumenpris & takstskift midt på året i udgiftsestimater og Energy-statistik:**
  - `estimate_variable_costs()` og `statistics.build_cost_buckets()` medregner nu `price_dkk_per_m3` for værker med gennemstrømningsafgift (bl.a. Greve, Kerteminde, Brøndby, Helsingør, Envafors, Fredericia, Lolland, Vordingborg og Kalundborg), og månedlige/ÅTD-estimater tager højde for takstskift midt på året i `utilities.json`.
- **Hærdet E|Forsyning `api/getberegnregnskab`:**
  - Bevarer eksakt fortegn på `linieType 18/20`, beregner manglende `Total inkl. moms` fra `Total ekskl. moms + Moms` og krydstjekker `Total inkl. moms - Aconto == Restbeløb` (modstridende bundlinjer afvises sikkert frem for at gætte).
  - I varmeårets første 30 dage (`settlement.early_period: true`) vises en rolig gul advarsel (`🟡 Tidligt i varmeåret (usikker prognose)` / `(tidligt i varmeåret)`), så tidlig udsving aldrig ligner en sikker gevinst.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.5.1`.

## [1.5.0] - 2026-11-28

### Tilføjet
- **Restbeløb til fakturering / Forventet årsafregning vs. aconto (`settlement`-capability):**
  - **E|Forsyning (`api/getberegnregnskab`):** Integrationen henter nu automatisk værkets *Beregnet varmeregnskab* (`beregnetVarmeRegnskab: "faktisk"`) under daglig synkronisering og sammenligner faktisk forbrug + værkets årsprognose + faste bidrag + motivationsregulering + moms mod opkrævet og forventet aconto. Understøtter både `MWh`, `kWh`, `GJ` (`1 / 0,0036`), takstskift midt på året samt alle varianter af resultatekster (`"Til udbetaling"`, `"Til indbetaling"`, `"Årets forventede beløb til opkrævning"`, `"Årets forventede resultat"` m.fl.) uden at gemme personhenførbare måler-/kundenumre eller rå linjetekster i cache eller attributter.
  - **Ny dynamisk sensor (`sensor.<værk>_restbelob_til_fakturering` / `KMDSettlementSensor`):** Viser forventet restbeløb i `DKK` (`SensorDeviceClass.MONETARY` — negativt tal = til gode / sparer penge, positivt tal = forventet efterbetaling) med detaljerede attributter (`expected_total_dkk`, `aconto_total_dkk`, `aconto_paid_dkk`, `aconto_upcoming_dkk`, `ytd_vs_paid_dkk`, `energy_forecast_kwh` m.fl.). Oprettes automatisk via `settlement`-capability, når data eller aconto er konfigureret (aldrig permanente `"unknown"`-entiteter).
  - **KMD Easy Energy, Watts On & valgfri aconto-overstyring (`aconto_dkk_per_year`):** Nyt valgfrit felt **Årlig aconto inkl. moms (kr./år)** i integrationens indstillinger, `kmd_easy_energy.configure_utility` og kortets `⚙️`-panel (inkl. 1-klik genvej til årets fakturerede beløb på KMD), så også KMD- og Watts On-brugere kan sammenligne forventet årsudgift mod aconto.
  - **Dashboard-kort (`custom:kmd-easy-energy-card` & `custom:dansk-forbrug-card`):** Ny farvekodet KPI-flise **`⚖️ Restbeløb vs. aconto`** (`🟢 Til gode` / `🔴 Efterbetaling` / `🟢 Passer med aconto`) samt aconto-opsummering på Fjernvarme-linjen i `Samlet Forbrug`-kortet.
  - **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.5.0`.

### Rettet
- **KMD totalpræcision på `MWh`/`GJ`-målere & tydelig periode på `Prognose` ([issue #24](https://github.com/DKAnord/fjernvarme-dk-ha/issues/24)):**
  - `annual` og `daily.total` bruger nu KMD's uafrundede `Total.Value` fra `consumptionTimeSeries` (omregnet til `kWh`), når værket leverer den — så års- og månedstotaler på `MWh`-målere ikke længere påvirkes af summen af individuelt afrundede `0,01 MWh` (`10 kWh`) søjler.
  - KPI-flisen **Prognose** viser nu afregningsperioden (`fc.period`, fx `01.11.2026 - 30.11.2026` ved månedsafregning) direkte ved siden af `% mod budget` samt fortegn (`+391% mod budget`).
- **`custom:dansk-forbrug-card` enhedskonvertering for `Wh`/`MWh`/`GJ`-elmålere ([issue #88](https://github.com/DKAnord/fjernvarme-dk-ha/issues/88)):**
  - `DanskForbrugCard` sender nu `units: { energy: "kWh" }` til Home Assistants `recorder/statistics_during_period` og skalerer evt. live Eloverblik-redningsværdier automatisk (`Wh`/`MWh`/`GJ` → `kWh`), så fx SaveEye-sensorer i `Wh` vises korrekt uden faktor-1000-fejl. Kortets editor og `getStubConfig()` opdager desuden nu `Wh`/`MWh`/`GJ`-energisensorer direkte.

## [1.4.4] - 2026-11-28

### Tilføjet & Bekræftet
- **Præstø Fjernvarme a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #90](https://github.com/DKAnord/fjernvarme-dk-ha/issues/90), tak til `@blommetrae-spec`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`praestoe-fjernvarme`, `forsyningId: C874E090-2769-4C2B-A2A8-418ECCEE57CB`, `https://eforsyning.dk/praestoe-fjernvarme/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom`) med officielle 2026-takster inkl. moms: forbrugsafgift `0,74625 kr./kWh` (`746,25 kr./MWh`), motivation/kompensation på årsgennemsnitlig returtemperatur med neutralområde `33–37 °C` (`-1 %/°C` bonus under `33 °C`, `+1 %/°C` afgift over `37 °C`), målerleje `1.500,00 kr./år` samt rumafgift `15,00 kr./m³/år` dokumenteret i værknoten.
- **Vrå Varmeværk a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #89](https://github.com/DKAnord/fjernvarme-dk-ha/issues/89), tak til `@AndreasBu`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`vraa-varmevaerk`, `forsyningId: 84B22C9D-D752-48EF-B675-C6BCF6942D46`, `https://eforsyning.dk/vraa-varmevaerk/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom`) med officielle 2026-takster pr. 1. september 2026 inkl. moms (`VV-Prisblad-2026_V3_010926.pdf`): forbrugsafgift `0,68125 kr./kWh` (`681,25 kr./MWh`), arealbidrag `28,75 kr./m²/år` (private maks. `180 m²`), abonnementsbidrag `2.062,50 kr./år` samt motivationstarif `±1,5 %/°C` uden for neutralområdet `27,0–35,0 °C` ved fremløb `≥ 63 °C` (`+0,44 °C/°C` ved lavere fremløb ned til `50 °C`).
- **Envafors / SK Forsyning bekræftet live ([issue #91](https://github.com/DKAnord/fjernvarme-dk-ha/issues/91), tak til `@kristianvh`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD (Min Forsyning 2)-værk (`envafors`, `https://www.envafors.dk/slagelse/selvbetjening/min-side`, verificeret live med lokalt MitID samt `MWh`- og `m³`-måling — nu **50** live-bekræftede værker og **81/81** forudfyldte værker med officielle 2026/2027-takster).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.4.4`.

## [1.4.3] - 2026-11-28

### Bekræftet
- **Halsnæs Forsyning bekræftet live ([issue #87](https://github.com/DKAnord/fjernvarme-dk-ha/issues/87), tak til `@XeXeX41`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD (Min Forsyning 2)-værk (`halsnaes-forsyning`, `https://hnf.dk/selvbetjening/`, verificeret live med lokalt MitID samt `kWh`- og `m³`-måling — nu **47** live-bekræftede værker og **79/79** forudfyldte værker med officielle 2026/2027-takster).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.4.3`.

## [1.4.2] - 2026-11-28

### Tilføjet & Bekræftet
- **Helsinge Fjernvarme a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #86](https://github.com/DKAnord/fjernvarme-dk-ha/issues/86), tak til `@GGBMLC`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`helsinge-fjernvarme`, `forsyningId: 478043AB-B215-4E8D-B300-F2934C6E64CC`, `https://eforsyning.dk/helsingefjernvarme/`, verificeret med `kWh` og `m³`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **46** live-bekræftede værker og **79/79** forudfyldte værker) med officielle 2026-takster inkl. moms: forbrugsbidrag `0,875 kr./kWh` (`875,00 kr./MWh`), BBR bolig- og erhvervsareal `26,25 kr./m²/år` (kælder/opvarmede garager/udhuse/udestuer `13,13 kr./m²/år`) samt målerbidrag `625,00 kr./år` (årsafkølingsordning ΔT dokumenteret i værknoten).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.4.2`.

## [1.4.1] - 2026-11-28

### Bekræftet
- **Fors A/S (Roskilde) bekræftet live ([issue #84](https://github.com/DKAnord/fjernvarme-dk-ha/issues/84), tak til `@hm0hr`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD Easy Energy-værk (`fors-roskilde`, `https://www.fors.dk/login/`, verificeret live med lokalt MitID og `MWh`-måling — nu **45** live-bekræftede værker og **78/78** forudfyldte værker med officielle 2026/2027-takster).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.4.1`.

## [1.4.0] - 2026-11-28

### Bekræftet & Tilføjet
- **Haderslev Fjernvarme og Skanderborg-Hørning Fjernvarme bekræftet live (via Facebook — nu 44 live-bekræftede værker og 78/78 forudfyldte værker):**
  - **Haderslev Fjernvarme** (`haderslev-fjernvarme`, `forsyningId: C3FF9A98-84EC-42F7-A7B0-44B1B24F8ACF`, `https://eforsyning.dk/haderslev-fjernvarme/`, inkl. officielle 2026/2027-takster `0,66575` / `0,68 kr./kWh` og automatisk opgradering fra `eforsyning-custom`) rykket op til ✅ **Bekræftet**.
  - **Skanderborg-Hørning Fjernvarme** (`skanderborg-horning-fjernvarme`, `forsyningId: FB91926E-E079-470A-B4AA-CD7A42A233D8`, `https://eforsyning.dk/skanderborghorning/`, inkl. officielle 2026/2027-takster `0,5825` / `0,597 kr./kWh` og automatisk opgradering fra `eforsyning-custom`) rykket op til ✅ **Bekræftet**.
- **Forberedt Fors A/S (Roskilde) (`fors-roskilde`) på KMD Easy Energy + officielle 2026-takster (🧪 afventer 1. live-test):** Tilføjet som forudfyldt værk på `https://www.fors.dk/login/` (KMD Easy Energy plugin `0626000` / client `640E33BC-0DA6-4507-9659-85759E83613D`, inkl. `www.`-uafhængig `portal_aliases`-opgradering fra `custom` samt udvidet OIDC-discovery på `/login` og `/min-side`) med officielle 2026-takster inkl. moms for Roskilde (`0,70409 kr./kWh` / `704,09 kr./MWh`, arealafgift `38,45 kr./m²/år`, målerabonnement `625,00 kr./år` og dynamisk fremløbsafhængig afkølingskurve `47,5 → 40,0 → 36,25 °C` med asymmetrisk bonus `-2,64` og betaling `+5,29 kr./MWh/°C`).

### Valgfrit add-on-kort
- **Bundlet valgfrit add-on-kort: `Dansk Fjernvarme: Samlet Forbrug (Valgfri add-on)` (`custom:dansk-forbrug-card` + visuel editor):** Valgfrit ekstra-kort ved siden af det primære `Dansk Fjernvarme`-dashboard (`0 YAML` via Home Assistants `recorder/statistics_during_period` WebSocket). Kombinerer brugerens `Dansk Fjernvarme`-sensor (KMD, E|Forsyning eller Watts On med capability-styret visning) med valgfri **⚡ Strøm** (`Eloverblik` m. datovisning `t.o.m. D/M` og automatisk redning fra `energy_total` + timesensorer eller live `P1` + Strømligning / Energi Data Service / Nordpool / fast pris), **🚗 Elbil-opdeling** (hus vs. elbil klippet pr. døgn) og **💧 Vand** (`Målerportal` m. automatisk `0 L/h` lækage-badge eller valgfri måler samt automatisk 2/3-kolonne layout). Indeholder desuden indbyggede detalje-popups med diskrete `‹ Tilbage`-knapper (`#dfModalBack` + bundknap), timepriser, billigste 3-timers vindue, 30-dages grafer og indlejring af det fulde Fjernvarme-kort.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.4.0`.

## [1.3.30] - 2026-11-28

### Bekræftet
- **Nyborg Forsyning & Service bekræftet live ([issue #80](https://github.com/DKAnord/fjernvarme-dk-ha/issues/80), tak til `@rw-johansen`):** Opgraderet fra 🧪 **Afventer 1. test** til ✅ **Bekræftet** KMD (Min Forsyning 2)-værk (`nyborg-forsyning`, `https://minforsyning-2.kmd.dk/?plant=120&utility=0&plus=True`, verificeret live med lokalt MitID og `kWh`-måling — nu **42** live-bekræftede værker og **77/77** forudfyldte værker med officielle 2026/2027-takster).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.30`.

## [1.3.29] - 2026-11-28

### Tilføjet & Bekræftet
- **Auning Varmeværk a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #79](https://github.com/DKAnord/fjernvarme-dk-ha/issues/79), tak til `@tuxitheone`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`auning-varmevaerk`, `forsyningId: 1E4C4A1C-8846-44E6-8563-9513710E9E3D`, `https://eforsyning.dk/auningvarme/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **41** live-bekræftede værker og **77/77** forudfyldte værker) med officielle 2026-takster inkl. moms: forbrugsbidrag `0,60 kr./kWh` (`600,00 kr./MWh`), boligareal `28,75 kr./m²/år` samt faste årlige bidrag `2.000,00 kr./år` (`750,00 kr./år` målerbidrag + `1.250,00 kr./år` grundtakst; varslet 2027-motivationstarif for afkøling er dokumenteret i værknoten).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.29`.

## [1.3.28] - 2026-11-28

### Rettet
- **Tekst-ombrydning i grafforklaringer og responsivt layout i smalle Afsnit-visninger ([issue #77](https://github.com/DKAnord/fjernvarme-dk-ha/issues/77), tak til `@Dalle75`):**
  - Fjernet `white-space: nowrap` på `.p-leg span` og tilføjet `white-space: normal`, `max-width: 100%`, `min-width: 0` samt `overflow-wrap: break-word` på `.p-head`, `.p-title` og `.p-leg`, så lange grafforklaringer som `Forbrugsdøgn (aflæst kl. 00:00 dagen efter)` ombrydes pænt inden for kortets kant.
  - Skiftet de breddebaserede `@media`-regler for `.kpis`, `.grid2` og `.insights` til `@container`-queries via `container-type: inline-size` på `.wrap`, så et 1-sektions `Afsnit`-layout i Home Assistant ikke længere klemmer to grafpaneler sammen i to smalle kolonner på brede skærme.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.28`.

## [1.3.27] - 2026-11-28

### Tilføjet & Bekræftet
- **Hadsten Varmeværk a.m.b.a. tilføjet og bekræftet live + 2026/2027-takster ([issue #76](https://github.com/DKAnord/fjernvarme-dk-ha/issues/76), tak til `@clausn78`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`hadsten-varmevaerk`, `forsyningId: E75C66C7-CAEB-40E3-A0C3-AA7D5FF9940F`, `https://eforsyning.dk/hadstenvarme/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **40** live-bekræftede værker og **76/76** forudfyldte værker) med officielle takster inkl. moms: 2026 (`0,7375 kr./kWh` / `737,50 kr./MWh`), 2027 fra `2027-01-01` (`0,82625 kr./kWh` / `826,25 kr./MWh`), årligt m²-bidrag `25,00 kr./m²/år` og abonnementbidrag `1.250,00 kr./år` (BR20-halvering, grønt omstillingsbidrag for Hadbjerg/Selling samt ΔT-afkølingstarif på `3,78 kr./MWh/°C` under `26 °C` er dokumenteret i værknoten).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.27`.

## [1.3.26] - 2026-11-28

### Tilføjet & Bekræftet
- **Løsning Fjernvarme a.m.b.a. tilføjet og bekræftet live + 2026-takster ([issue #74](https://github.com/DKAnord/fjernvarme-dk-ha/issues/74), tak til `@Dalle75`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`losning-fjernvarme`, `forsyningId: 7EA4895A-8C70-47BC-AB7D-CF432EBC8A9B`, `https://eforsyning.dk/losningfjernvarme/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **39** live-bekræftede værker og **75/75** forudfyldte værker) med officielle 2026-takster inkl. moms: forbrugsbidrag `0,8125 kr./kWh` (`812,50 kr./MWh`), årligt m²-bidrag `33,75 kr./m²/år` i Løsning By (`56,25 kr./m²/år` i projektområderne Øster Snede/Kragelund og Lindved) samt målerabonnement `562,50 kr./år` (ΔT-baseret afkølingstarif på `2 %` af forbrugsbidraget pr. manglende `°C` under `25 °C` på årsopgørelsen er dokumenteret i værknoten).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.26`.

## [1.3.25] - 2026-11-28

### Tilføjet & Bekræftet
- **Holme Lundshøj Fjernvarme amba tilføjet og bekræftet live + 2026/2027-takster ([issue #73](https://github.com/DKAnord/fjernvarme-dk-ha/issues/73), tak til `@sorentorp`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`holme-lundshoj-fjernvarme`, `forsyningId: A9427320-591C-4FA4-9D05-30D223C17CB5`, `https://eforsyning.dk/hl-fjernvarme-lundshoej/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **38** live-bekræftede værker og **74/74** forudfyldte værker) med officielle takster inkl. moms: 2026 (`0,91375 kr./kWh` / `913,75 kr./MWh`), 2027 fra `2027-01-01` (`0,96625 kr./kWh` / `966,25 kr./MWh`), fast effektbidrag `20,00 kr./m²/år` samt abonnementsbidrag `200,00 kr./år` (alm. bolig/lejlighed 1,5–2,5 m³; ΔT-baseret afkølingstillæg på `6,70 kr./°C/MWh` under `30 °C` årsafkøling er dokumenteret i værknoten).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.25`.

## [1.3.24] - 2026-11-28

### Forbedret
- **Mere robust Watts On PKCE-login (`state`-cache på tværs af dialoger & DevTools-hærdning):**
  - Kortlivet in-memory PKCE `state`-cache i `hass.data` (maks. 16 ventende states, 30 min TTL, engangsbrug, aldrig på disk eller i log), så `msauth://`-redirectet stadig godkendes med den rigtige `code_verifier`, hvis brugeren lukker og genåbner Home Assistant-dialogen, åbner login-linket mere end én gang, eller skifter mellem mobil og PC.
  - Beskyttelse mod genafspilning af allerede brugte engangskoder (`used_codes` SHA-256 i RAM), mens et aktivt login-`state` bevares i cachen ved fejlet kodebytte, så et nyt loginforsøg i samme åbne fane lykkes.
  - Hærdet `parse_redirect` mod linjeskift/tabs fra DevTools Response Headers (`\r`/`\t`) samt afkortede Console-kopier med `…`, og opdaterede danske/engelske fejltekster med tydelig henvisning til at rulle op til punkt 1 samt cache-busting ressource-URL `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.24`.

## [1.3.23] - 2026-11-28

### Forbedret
- **E|Forsyning login med e-mail og adgangskode (`euser` / `user`):** `EforsyningClient` og opsætningsguiden understøtter nu både klassisk **forbrugernummer + webpinkode** (`consumer`) og **e-mail + adgangskode** (`euser`, f.eks. på Næstved Fjernvarme og øvrige værker hvor kunden har oprettet e-mail-login på `eforsyning.dk`) samt ikke-numerisk bruger-ID (`user`), inkl. automatisk casing-normalisering (`lower()` på e-mail / `upper()` på ID), opslag af installationens `EjendomNr` fra `FindInstallationer` til `getforbrug`, entydig valgmulighed ved flere ejendomme med ens `InstallationNr`, opdaterede danske og engelske guidetekster samt cache-busting ressource-URL `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.23`.

## [1.3.22] - 2026-11-27

### Tilføjet & Bekræftet
- **Hornslet Fjernvarme A.m.b.a., Gladsaxe Fjernvarme & Norfors Fjernvarme bekræftet live + yderligere verificering af Fjernvarme Horsens ([issue #70](https://github.com/DKAnord/fjernvarme-dk-ha/issues/70) `@simonruds-sandcraft`, [issue #69](https://github.com/DKAnord/fjernvarme-dk-ha/issues/69) `@IvanSoenderholm`, [issue #50](https://github.com/DKAnord/fjernvarme-dk-ha/issues/50) `@Christianokholmbonde`, [issue #68](https://github.com/DKAnord/fjernvarme-dk-ha/issues/68) `@FrankLeth` — nu 37 live-bekræftede værker og 73/73 forudfyldte værker):**
  - **Hornslet Fjernvarme A.m.b.a.** (`hornslet-fjernvarme`, `forsyningId: CB473D79-8603-415A-9B45-2342F9765E36`, `https://eforsyning.dk/hornslet-fjernvarme/`, automatisk opgradering fra `eforsyning-custom`) med officiel 2026-takst (`0,94 kr./kWh` inkl. moms, fast bidrag `4,70 kr./m²/år`, målerleje `887,50 kr./år`).
  - **Gladsaxe Fjernvarme** (`gladsaxe-fjernvarme`) og **Norfors Fjernvarme** (`norfors-fjernvarme`, inkl. 2026-takst verificeret live) rykket op til ✅ **Bekræftet**, samt credit til `@FrankLeth` på **Fjernvarme Horsens** (`fjernvarme-horsens`).

### Forbedret
- **E|Forsyning serverberegnede måneds- og årstemperaturer (`afMaanedsvis`, [issue #70](https://github.com/DKAnord/fjernvarme-dk-ha/issues/70)):** `EforsyningClient` henter nu også E|Forsynings månedsvise oversigt (`afMaanedsvis`), så måneds-/årskurver for returtemperatur, fremløbstemperatur og `Forv_Retur` bruger værkets eksakte `ENG2`/`TV2`-beregnede gennemsnit i stedet for afrundede døgnværdier.
- **Tydelig forbrugsdøgn- og aflæsningsdato-label på E|Forsyning-døgngrafen ([issue #50](https://github.com/DKAnord/fjernvarme-dk-ha/issues/50), [issue #70](https://github.com/DKAnord/fjernvarme-dk-ha/issues/70)):** Døgnsøjlerne på E|Forsyning vises fortsat på den fysiske forbrugsdag (`FraDato`, så de passer 1:1 med udetemperatur/graddage), nu med tydelig legend (*Forbrugsdøgn (aflæst kl. 00:00 dagen efter)*) og `aflæst DD/MM` i hver søjles tooltip.
- **Forbedret Watts On-opsætningsguide i UI & README ([issue #63](https://github.com/DKAnord/fjernvarme-dk-ha/issues/63)):** Tydelig trin-for-trin-vejledning i både `config_flow` (`da`/`en`) og `README.md` (åbn login i ny fane, slå **F12 → Network → Preserve log** til *før* login, brug Watts On-appens e-mail/adgangskode, og kopiér `msauth://`-redirect fra Console eller `302 location`).
- **Demo-GIF & kortressource:** Opdateret `docs/screenshots/kmd-fjernvarme-demo.gif` samt cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.22`.

## [1.3.21] - 2026-11-27

### Tilføjet & Bekræftet
- **Lemvig Varmeværk a.m.b.a. tilføjet og bekræftet live + 2026-takst & fremløbskurve ([issue #72](https://github.com/DKAnord/fjernvarme-dk-ha/issues/72), tak til `@Un1t7`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`lemvig-varmevaerk`, `forsyningId: AC3C048A-78F6-4EEC-8B0E-34C8724F8EC9`, `https://eforsyning.dk/lemvig/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **34** live-bekræftede værker og **72/72** forudfyldte værker) med officiel 2026-takst (`0,450 kr./kWh` / `450,00 kr./MWh` inkl. moms, fast bidrag `30,00 kr./m²/år`, administrations- og målerbidrag `2.000,00 kr./år`) samt incitamentstarif (`+1,5 %/°C`, kun tillæg uden bonus, maks. `+25 %`, fremløbsafhængig tabel `60–72 °C → 40–30 °C`, bruger automatisk `Forv_Retur` fra E|Forsyning).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.21`.

## [1.3.20] - 2026-11-27

### Tilføjet & Bekræftet
- **Haslev Fjernvarme A.m.b.a. tilføjet og bekræftet live + 2026-takst & 2027 motivationstarif ([issue #71](https://github.com/DKAnord/fjernvarme-dk-ha/issues/71), tak til `@Kaldru`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`haslev-fjernvarme`, `forsyningId: 7FDC9D76-21E2-40C8-BD62-F932DB4812E6`, `https://eforsyning.dk/haslev-fjernvarme/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **33** live-bekræftede værker og **71/71** forudfyldte værker) med officiel 2026-takst (`0,8613 kr./kWh` / `861,30 kr./MWh` inkl. moms, m²-bidrag `33,64 kr./m²/år`, abonnementsbidrag `1.237,50 kr./år`) samt officielt varslet 2027-motivationstarif pr. 1. jan. 2027 (`±1 %/°C`, fradrag under `38 °C`, neutral `38–42 °C`, tillæg over `42 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.20`.

## [1.3.19] - 2026-11-27

### Bekræftet & Forbedret
- **Thisted Varmeforsyning bekræftet live + officiel 2026 fremløbskurve ([issue #64](https://github.com/DKAnord/fjernvarme-dk-ha/issues/64), tak til `@dezito`):** Markeret som ✅ **Bekræftet** E|Forsyning-værk (`thisted-varmeforsyning`, `https://eforsyning.dk/thisted-varmeforsyning/`, verificeret med `kWh`, `m³` og `°C` — nu **32** live-bekræftede værker og **70/70** forudfyldte værker), inkl. eksisterende officielle 2026-takst (`0,65625 kr./kWh` / `656,25 kr./MWh` inkl. moms, fast effektbidrag `20,00 kr./m²/år`, abonnementsbidrag `750,00 kr./år`) samt tilføjet officiel fremløbsafhængig motivationsbidrag-kurve (`+1 %/°C`, kun tillæg uden bonus, `55–80 °C → 41–33 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.19`.

## [1.3.18] - 2026-11-27

### Bekræftet & Forbedret
- **Fjernvarme Horsens bekræftet live + officiel 2026 fremløbskurve ([issue #65](https://github.com/DKAnord/fjernvarme-dk-ha/issues/65), tak til `@Larven1337`):** Markeret som ✅ **Bekræftet** E|Forsyning-værk (`fjernvarme-horsens`, `https://eforsyning.dk/horsens/`, verificeret med `kWh`, `m³` og `°C` — nu **31** live-bekræftede værker og **70/70** forudfyldte værker), inkl. eksisterende officielle 2026-takst (`0,685 kr./kWh` / `685,00 kr./MWh` inkl. moms, fast effektbidrag `30,625 kr./m²/år`, abonnementsbidrag `825,00 kr./år`) samt tilføjet officiel fremløbsafhængig motivationstarif-kurve (`±1 %/°C`, maks. `±35 %`, `50–75 °C → 40–33 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.18`.

## [1.3.17] - 2026-11-27

### Tilføjet & Rettet
- **Nyborg Forsyning & Service tilføjet + officiel 2026-takst ([issue #66](https://github.com/DKAnord/fjernvarme-dk-ha/issues/66), tak til `@rw-johansen`):** Tilføjet som 🧪 **Afventer 1. test** KMD (Min Forsyning 2)-værk (`nyborg-forsyning`, `https://minforsyning-2.kmd.dk/?plant=120&utility=0&plus=True`, `utility_code: 0120000` — nu **70/70** forudfyldte værker) med officiel 2026-takst (`0,75 kr./kWh` / `750,00 kr./MWh` inkl. moms, fast afgift `16,00 kr./m²/år` for 0–5.000 m² og abonnement `750,00 kr./år` inkl. moms).
- **Robust KMD Min Forsyning 2 OIDC-opslag:** Direkte `minforsyning-2.kmd.dk?plant=...`-URL'er opslås nu lokalt uden unødvendigt HTTP-kald, og `_is_discovery_follow_url()` afviser ugyldige URL'er med mellemrum/kontroltegn fra eksterne sider (f.eks. browser-tjek på `nfs.as`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.17`.

## [1.3.16] - 2026-11-27

### Bekræftet & Forbedret
- **Aabenraa Fjernvarme bekræftet live + 2026/2027 afkølingstarif ([issue #62](https://github.com/DKAnord/fjernvarme-dk-ha/issues/62), tak til `@GuezzDK`):** Markeret som ✅ **Bekræftet** E|Forsyning-værk (`aabenraa-fjernvarme`, `https://eforsyning.dk/aabenraa-fjernvarme/`, verificeret med `kWh`, `m³` og `°C` — nu **30** live-bekræftede værker og **69/69** forudfyldte værker), inkl. officielle 2026/2027-takster (`0,511 kr./kWh` / `511,00 kr./MWh` inkl. moms, arealbidrag `12,50 kr./m²/år`, målerabonnement `750,00 kr./år`) samt officiel afkølingstarif (`+1 %/°C`, kun tillæg uden bonus, med fremløbsskema `50–75 °C → 44–36 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.16`.

## [1.3.15] - 2026-11-27

### Bekræftet & Tilføjet
- **Viborg Varme bekræftet live ([issue #61](https://github.com/DKAnord/fjernvarme-dk-ha/issues/61), tak til `@MadzDK`):** Markeret som ✅ **Bekræftet** E|Forsyning-værk (`viborg-varme`, `https://eforsyning.dk/viborg/`, verificeret med `kWh`, `m³` og `°C`), inkl. eksisterende officielle 2026/2027-takster (`0,79` / `0,809 kr./kWh` inkl. moms, fast bidrag `29,75` / `27,88 kr./m²/år`, abonnement `665,00 kr./år` og motivationstarif `±1,0 %/°C` maks. `±25 %`).
- **Aalestrup-Nørager Energi a.m.b.a. bekræftet live + officiel 2026-takst ([issue #60](https://github.com/DKAnord/fjernvarme-dk-ha/issues/60), tak til `@lassealfastsen`):** Tilføjet som ✅ **Bekræftet** E|Forsyning-værk (`aalestrup-norager-energi`, `https://eforsyning.dk/an-energi-varme/`, verificeret med `kWh`, `m³` og `°C`, inkl. automatisk opgradering fra `eforsyning-custom` — nu **29** live-bekræftede værker og **69/69** forudfyldte værker) med officiel 2026-takst (`0,4775 kr./kWh` / `477,50 kr./MWh` inkl. moms, effektbidrag `20,63 kr./m²/år`, målerabonnement `725,00 kr./år` samt afkølingsbidrag `±1 %/°C`, maks. `±15 %`, med officielt fremløbsskema `55–82 °C → 39–25 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.15`.

## [1.3.14] - 2026-11-27

### Bekræftet & Forbedret
- **Greve Fjernvarme bekræftet live ([issue #58](https://github.com/DKAnord/fjernvarme-dk-ha/issues/58), tak til `@heki1972`):** Markeret som ✅ **Bekræftet** E|Forsyning-værk (`greve-fjernvarme`, `https://eforsyning.dk/grevefjernvarme/`, verificeret med `kWh`, `m³` og `°C` — nu **27** live-bekræftede værker og **68/68** forudfyldte værker), inkl. eksisterende officielle 2026/2027-takster (`0,3375` / `0,3825 kr./kWh` inkl. moms, mængdebidrag `6,48` / `6,85 kr./m³`, arealbidrag `35,39 kr./m²/år` og måler-/administrationsbidrag `375,00` / `600,00 kr./år`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.14`.

## [1.3.13] - 2026-11-27

### Bekræftet & Forbedret
- **Brønderslev Forsyning bekræftet live + 2026 motivationstarif ([issue #57](https://github.com/DKAnord/fjernvarme-dk-ha/issues/57), tak til `@tr4x1s`):** Markeret som ✅ **Bekræftet** KMD (Min Forsyning 2)-værk (`bronderslev-forsyning`, `https://www.bronderslevforsyning.dk/`, verificeret med `kWh` — nu **26** live-bekræftede værker og **68/68** forudfyldte værker), inkl. officiel 2026-takst (`0,75825 kr./kWh` / `758,25 kr./MWh` inkl. moms, arealbidrag `18,35 kr./m²/år`, fast abonnement `918,75 kr./år` og nu også officiel motivationstarif på `+1 %/°C` tillæg uden bonus ved årsgennemsnitlig returtemperatur over `30 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.13`.

## [1.3.12] - 2026-11-27

### Tilføjet & Bekræftet
- **Hammel Fjernvarme a.m.b.a. tilføjet og bekræftet live + 2026-takst ([issue #55](https://github.com/DKAnord/fjernvarme-dk-ha/issues/55), tak til `@andreasjuhl2000`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`hammel-fjernvarme`, `forsyningId: F97D7E2D-EB87-4122-A01F-44244527317A`, `https://eforsyning.dk/hammelfjernvarme/`, verificeret med `kWh`, `m³` og `°C` — nu **25** live-bekræftede værker og **68/68** forudfyldte værker) med automatisk opgradering fra `eforsyning-custom` samt officiel 2026-takst (`0,59375 kr./kWh` / `593,75 kr./MWh` inkl. moms, kapacitetsbidrag `28,75 kr./m²/år`, årligt abonnementsbidrag `1.375,00 kr./år` og dokumenteret ΔT-afkølingstillæg på `8,89 kr./°C/MWh` ved årsafkøling under `25 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.12`.

## [1.3.11] - 2026-11-27

### Rettet & Tilføjet
- **Periodekorrekt motivationstarif i årsudgift, ÅTD og effektiv pris ([issue #56](https://github.com/DKAnord/fjernvarme-dk-ha/issues/56), tak til `@Bluhme1`):**
  - `estimate_variable_costs()`, `coordinator.py` og `statistics.py` bruger nu **år-til-dato (ÅTD) vægtet gennemsnitlig returtemperatur** (`annual_return_temp`) ved beregning af `effective_price_dkk_per_kwh`, `adjustment_pct`, `ytd_dkk`, `forecast_annual_dkk` samt `motivation_status` / `motivation_dkk_per_kwh` / `motivation_penalty`, i stedet for at lade seneste enkelte døgns returtemperatur slå igennem på hele året og prognosen.
  - **Seneste døgn** (`latest_day_dkk`) og **månedstal** (`monthly_dkk` / `current_month_dkk`) beregnes fortsat med deres egne respektive døgn-/månedstemperaturer og eventuelle dynamiske krav (`daily_return_temp`, `expected_return_daily`, `expected_return_monthly`), og de nye sensorattributter udstiller både `annual_return_temp`, `return_temp_basis` og periode-specifik `return_temp`.
  - Dashboard-kortet (`kmd-easy-energy-card.js`) viser nu tydeligt den benyttede ÅTD-temperaturforudsætning under **Effektiv pris** (`ÅTD XX,X °C`) og **Forventet årsudgift** (`v/ ÅTD XX,X °C (+X,X %)`).
- **Odder Forsyningsselskab I/S tilføjet og bekræftet live + 2026/2027-takster ([issue #56](https://github.com/DKAnord/fjernvarme-dk-ha/issues/56), tak til `@Bluhme1`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`odder-forsyning`, `forsyningId: ACD7B9D3-E7FA-41DF-A4C1-3E459AD74660`, `https://eforsyning.dk/odderforsyningsselskab-varme/`, verificeret med `kWh`, `m³` og `°C` — nu **24** live-bekræftede værker og **67/67** forudfyldte værker) med automatisk opgradering fra `eforsyning-custom` samt officielle takster (`0,8625 kr./kWh` inkl. moms i 2026 for Odder m.fl. og ensartet `0,9225 kr./kWh` pr. 1. jan. 2027; effektbidrag `22,50 kr./m²/år`, abonnementsbidrag `1.250,00 kr./år` og `+3 %/°C` gebyr-only motivationstarif med dynamisk fremløbskurve `35 °C` ved `>= 60 °C` fremløb og `+0,5 °C` pr. `°C` under `60 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.11`.

## [1.3.10] - 2026-11-27

### Tilføjet & Bekræftet
- **Silkeborg Forsyning bekræftet live ([issue #44](https://github.com/DKAnord/fjernvarme-dk-ha/issues/44), tak til `@CarstenHoell`):** Markeret som ✅ **Bekræftet** KMD (Min Forsyning 2)-værk (`silkeborg-forsyning`, verificeret med `MWh` → automatisk omregning til `kWh`), inkl. eksisterende officielle 2026/2027-takster (`0,855` / `1,04 kr./kWh` inkl. moms pr. 1. feb. 2027).
- **Spjald Fjernvarme- og Vandværk tilføjet og bekræftet live + 2026/2027-takster ([issue #53](https://github.com/DKAnord/fjernvarme-dk-ha/issues/53), tak til `@TheHelzing`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`spjald-fjernvarme`, `forsyningId: B9B79876-4611-4549-933D-93A321AE1AEC`, `https://eforsyning.dk/spjaldvarme/`, verificeret med `kWh`, `m³` og `°C` — nu **23** live-bekræftede værker og **66/66** forudfyldte værker) med automatisk opgradering fra `eforsyning-custom` samt officielle takstblade fra Vildbjerg Tekniske Værker (`0,9125 kr./kWh` inkl. moms pr. 1. jul. 2026, `1,00 kr./kWh` pr. 1. dec. 2026–30. jun. 2027, effektbidrag `37,50 kr./m²/år` og målerabonnement `1.875,00 kr./år`).
- **Dokumentation (`README.md`):** Præciseret tilføjelse i Home Assistants Energy-dashboard under **Gas** (lad *flow rate* stå tomt, jf. [#42](https://github.com/DKAnord/fjernvarme-dk-ha/issues/42)) samt datering efter forbrugsdag (`FraDato`) på E|Forsyning ift. portalens aflæsningsdato (`TilDato`, jf. [#50](https://github.com/DKAnord/fjernvarme-dk-ha/issues/50)).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.10`.

## [1.3.9] - 2026-11-27

### Bekræftet & Forbedret
- **Vestforbrænding bekræftet live ([issue #54](https://github.com/DKAnord/fjernvarme-dk-ha/issues/54), tak til `@Hjeresen`):** Markeret som ✅ **Bekræftet** E|Forsyning-værk (`vestforbraending`, `https://eforsyning.dk/vestfor/`, verificeret med `kWh`, `m³` og `°C` — nu **21** live-bekræftede værker), inkl. eksisterende officiel 2026-takst (`0,52619 kr./kWh` inkl. moms / `526,19 kr./MWh` inkl. affaldsvarmeafgift; fast varmepris baseret på 3-års prognose uden m²- eller målerbidrag, ingen særskilt afkølingstarif).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.9`.

## [1.3.8] - 2026-11-27

### Tilføjet & Bekræftet
- **Marstal Fjernvarme tilføjet og bekræftet live + 2026-takst ([issue #51](https://github.com/DKAnord/fjernvarme-dk-ha/issues/51), tak til `@Milfeldt`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`marstal-fjernvarme`, `forsyningId: 6BC25F8C-370A-40AB-9971-603C31AEDCA8`, `https://www.solarmarstal.dk/eforsyning/`, verificeret med `kWh`, `m³` og `°C` — nu **20** live-bekræftede værker og **65/65** forudfyldte værker) med automatisk opgradering fra `eforsyning-custom` samt officiel 2026-takst (`0,88 kr./kWh` inkl. moms, målerleje `500,00 kr./år`, trindelt fast BBR-arealafgift og +1 %/°C afkølingstillæg under `30 °C` ΔT, maks. 10 %).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.8`.

## [1.3.7] - 2026-11-27

### Tilføjet & Bekræftet
- **Vinderup Varmeværk tilføjet og bekræftet live + 2026/2027-takster ([issue #49](https://github.com/DKAnord/fjernvarme-dk-ha/issues/49), tak til `@askov68`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`vinderup-varmevaerk`, `forsyningId: C0584E30-4F38-4774-B32E-7F6E6AFCCA35`, `https://eforsyning.dk/vinderupvarme/`, verificeret med `kWh`, `m³` og `°C` — nu **19** live-bekræftede værker og **64/64** forudfyldte værker) med automatisk opgradering fra `eforsyning-custom` samt officielle 2026/2027-takster (`0,50` / `0,575 kr./kWh` inkl. moms, fast afgift indenfor byskiltet 0–200 m² `22,38 kr./m²/år`, valgfrit måler- og administrationsgebyr `750,00 kr./år` og `±0,00625 kr./kWh/°C` motivationstarif under `30 °C` / over `35 °C`).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.7`.

## [1.3.6] - 2026-11-27

### Bekræftet & Forbedret
- **Sønderborg Varme bekræftet live ([issue #45](https://github.com/DKAnord/fjernvarme-dk-ha/issues/45), tak til `@CarstenLeonhardt`):** Markeret som ✅ **Bekræftet** E|Forsyning-værk (`sonderborg-varme`, `https://www.sonderborg-varme.dk/eforsyning/`, verificeret med `kWh`, `m³` og `°C` — nu **18** live-bekræftede værker), inkl. eksisterende officielle 2026/2027-takster (`0,58` / `0,6615 kr./kWh` inkl. moms, fast bidrag `27,50 kr./m²/år`, valgfrit målerabonnement `687,50 kr./år` og asymmetrisk motivationstarif `-1,0 %/°C` bonus / `+0,5 %/°C` tillæg).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.6`.

## [1.3.5] - 2026-11-27

### Rettet & Forbedret
- **Grenaa Varmeværk A.m.b.A. tilføjet og bekræftet live + 2026-takst ([issue #48](https://github.com/DKAnord/fjernvarme-dk-ha/issues/48), tak til `@cctreeacdk`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`grenaa-varmevaerk`, `forsyningId: BE112409-C45D-4E63-BFF6-1C4E8F9ED990`, `https://eforsyning.dk/grenaa-varmevaerk/`) med automatisk opgradering fra `eforsyning-custom` samt officiel 2026-takst fra [Takstblad 2026](https://grenaa-varmevaerk.dk/p/Grenaa%20Varmev%C3%A6rk/%C3%98konomi/Takstblad-2026.pdf) (`0,39 kr./kWh` inkl. moms, `28,25 kr./m²/år` effektbidrag, `975,00 kr./år` målerabonnement for 1,5 m³-måler og `±1 %/°C` motivationstarif med `32–35 °C` neutralzone; bruger automatisk `Forv_Retur` fra E|Forsyning hvis oplyst).
- **Vestforsyning (Holstebro) bekræftet live (KMD / Min Forsyning):** Markeret som ✅ **Bekræftet** efter live-verifikation med MitID (nu **17** live-bekræftede værker), inkl. eksisterende officielle 2026/2027-takster (`0,67375` / `0,70125 kr./kWh` inkl. moms, fast bidrag `20,40` / `21,2125 kr./m²/år` samt `±0,00375 kr./kWh/K`).
- **Hurtigere første synkronisering på Watts On & E|Forsyning (`coordinator.py`):** Ved helt ny opsætning uden tidligere synkronisering (`last_sync is None`) starter første automatiske synkronisering nu efter **10 sekunder** i stedet for 120 sekunder, så sensorerne udfyldes næsten med det samme (beholder 120 sek. forsinkelse ved almindelig Home Assistant-genstart med ældre cache).
- **Robust Watts On-målervalg & -opdagelse (`coordinator.py`, `api/wattson_client.py`):**
  - `async_sync_wattson()` respekterer nu et manuelt valgt `wattson_device_id` på tværs af alle fundne enheder før fallback til første varmemåler, så ikke-autoklassificerede målere fra opsætningsguiden ikke længere afvises ved første synkronisering.
  - `WattsOnClient.async_devices()` fletter manglende `kind`, `type` og `unit`, når samme `deviceId` optræder flere steder i `provisioning/api/v1/locations/{loc_id}`.
- **`sync_message` i diagnostics (`diagnostics.py`):** **Download diagnostik** inkluderer nu den sanitiserede `sync_message` (ingen tokens eller persondata), så fejl ved første synkronisering fremgår direkte af supportfiler.
- **Fjernet Høje Taastrup Fjernvarme fra E|Forsyning (`utilities.json`, `api/eforsyning_client.py`, `README.md`):** Høje Taastrup Fjernvarme er overgået til egen selvbetjeningsportal på `selvbetjening.htf.dk`, så værket er fjernet fra de forudfyldte presets og ekskluderet (`htf`) fra E|Forsyning-søgningen (nu **63/63** forudfyldte værker med officielle 2026/2027-takster).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.5`.

## [1.3.4] - 2026-11-27

### Tilføjet & Rettet
- **Ekstern Energy-dashboard prisstatistik (`kmd_easy_energy:cost_<entry_id>`) ([issue #43](https://github.com/DKAnord/fjernvarme-dk-ha/issues/43), tak til `@JBoye`):**
  - Importerer nu en separat ekstern omkostningsstatistik (`DKK`, `unit_class=None`) på præcis de samme time- eller døgnbuckets som `kmd_easy_energy:energy_<entry_id>`, klar til Home Assistant Energy-dashboardets valg *Brug en entitet, der sporer de samlede omkostninger* (*Use an entity tracking the total costs*).
  - Beregner variabel varmeudgift ekskl. faste bidrag pr. time/døgn med automatiske takstskift (inkl. 2026→2027, `effective_from`-datoer og fallback til værkets tidligste takst ved 2025-historik) samt måneds-/dagsbaseret motivationstarif (inkl. dynamisk fremløbskurve, asymmetriske satser og maks.-grænse), når returtemperatur kendes.
  - **Recorder `sum`-forankring:** Slår eksisterende kumulativ sum før første bucket op i Home Assistants recorder (`statistic_during_period`), så rullende historik-afskæring på E|Forsyning/Watts On eller prisændringer i indstillingerne ikke giver store negative eller positive engangs-hop.
  - **Automatisk opstart- & indstillingsopdatering (`coordinator.py`):** Eksisterende opsætninger efterudfylder `cost_<entry_id>` én gang fra den lokale cache ved opstart uden et MitID-login, og pris-/motivationsændringer i indstillingerne genberegner automatisk `cost`-statistikken.
- **`last_reset` på `sensor.<værk>_year_cost` (`sensor.py`):** Eksponerer `1. januar` (`Europe/Copenhagen`) som `last_reset` på den årlige udgiftssensor (`SensorStateClass.TOTAL`), så årsskifte-nulstilling ikke registreres som et negativt beløb i statistikker.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.4`.

## [1.3.3] - 2026-11-27

### Tilføjet & Forbedret
- **63/63 forudfyldte værker med officielle 2026/2027-takster (`utilities.json`):** Færdiggjort de sidste 4 eksisterende værker (`envafors` inkl. rettet portal-URL, `sonfor-varme`, `koge-fjernvarme`, `hoje-taastrup-fjernvarme`), tilføjet 22 nye live-verificerede værker (6 KMD Min Forsyning 2 + 16 E|Forsyning), tilføjet officielle 2027-takster på `beof`, `soroe-fjernvarme` (inkl. 2026-arealbidrag), `frederikshavn-forsyning` og `hadsund-fjernvarme` (nu 30 værker med 2027-takster), samt flyttet `nykobing-sj` (Nykøbing Sjælland Varmeværk) fra KMD til verificeret E|Forsyning (`17086977-7E29-4199-917D-1A76641671BC`, `https://eforsyning.dk/nsfv/`).
- **Ikrafttrædelsesdato (`effective_from`) i `tariff.py`:** `published_tariff()` / `resolve_tariff()` respekterer nu `effective_from`, så varslede midtårs-prisændringer (f.eks. Silkeborg `2027-02-01` og Nykøbing Sj. `2027-03-01`) først træder i kraft på selve datoen.
- **Asymmetriske motivationstariffer (`tariff.py`, `insights.py`, `coordinator.py`, `sensor.py`):** Understøtter separate bonus- og gebyrsatser (`motivation_bonus_*` / `motivation_penalty_*`), aktiveret for Høje Taastrup Fjernvarme (2026), Sønderborg Varme og Hvide Sande Fjernvarme.
- **Valgfrit standard målerabonnement (`kr./år`) med 1-kliks knap (`tariff.py`, `sensor.py`, `kmd-easy-energy-card.js`):** 47 værker har indbygget officielt målerabonnement udstillet som `suggested_fixed_fee_dkk_per_year` med placeholder og 1-kliks `↳ Brug standard (...)`-knap i ⚙️ (forbliver opt-in).
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.3`.

## [1.3.2] - 2026-11-27

### Tilføjet & Forbedret
- **Energi Ikast — officielle 2026/2027-takster (`utilities.json`):** Bundled officielle forbrugsafgifter fra Energi Ikasts takstblade for Ikast/Bording (`0,59625 kr./kWh` inkl. moms i 2026 og `0,57375 kr./kWh` i 2027), fast arealbidrag `25,00 kr./m²/år` (valgfrit ved indtastning af boligareal; `875,00 kr./år` målerabonnement kan indtastes som fast årsbidrag) samt den officielle fremløbsafhængige gebyr-only motivationstarif (`+3,75 kr./°C/MWh` inkl. moms over fremløbskurven `50→42 °C` til `70→32 °C`, maks. `+10 %`). Engesvang-kunder kan overstyre kWh-prisen i ⚙️ (`0,765` / `0,66375 kr./kWh` inkl. moms). Nu 37/41 værker med forudfyldte takster.
- **KMD `/api/cooling/getcoolinginfo` (returtemperatur, fremløbstemperatur & flow i m³):** Ved KMD / Min Forsyning 2-synkronisering hentes månedlige og daglige afkølingsdata best-effort fra `/api/cooling/getcoolinginfo` (`DegreesOut` til returtemperatur, `DegreesIn` til fremløbstemperatur og `Flow` som fallback for `m³` når måleren kun udstiller `kWh`-enheden i `customerActiveMeters`), samt aggregering fra `hourly_temp` når kun time-temperaturer findes.
- **Ingen blanke kort i dashboardet (`kmd-easy-energy-card.js`):** KPI-kort, grafer (måned, returtemperatur, timeprofil, MTD vs. YTD, daglig) og indsigtskort vises kun, når der faktisk findes reelle data — ikke blot ud fra statiske backend-kapabiliteter (skjuler også tomme `–` eller `0 kr.`-kort samt tomme temperaturakser/signaturer).
- **Lille note til manuel indtastning, som kan skjules (`dismiss`):** Når valgfrie felter (varmepris, manuel fremløbstemperatur til dynamisk kurve, eller boligareal til faste bidrag) kan låse flere tal op, vises en diskret note øverst med genvej til ⚙️ og en `✕`-knap, der huskes lokalt i browseren (`localStorage`, samt mulighed for at skjule helt i kortredigeringen).
- **KMD-indstillinger:** Tilføjet manuelt `Fremløbstemperatur (°C)`-felt for værker med dynamisk afkølingskurve, tydeligere `💾 Gem indstillinger`-knap og beskyttelse mod utilsigtet overskrivning af dynamiske returgrænser.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.2`.

## [1.3.1] - 2026-11-26

### Tilføjet & Bekræftet
- **Kongerslev Fjernvarme tilføjet og bekræftet live + 2026/2027-takst ([issue #40](https://github.com/DKAnord/fjernvarme-dk-ha/issues/40), tak til `@cokeman0`):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`kongerslev-fjernvarme`, `forsyningId: 4A530E73-227F-4ACB-9D9B-A84905470921`, `https://eforsyning.dk/kongerslev/`) med automatisk opgradering fra `eforsyning-custom` samt officiel 2026/2027-takst fra [Takstblad 2026–2027](https://kongerslevfjernvarme.dk/oekonomi/priser) (`0,6875 kr./kWh` inkl. moms pr. 1. sep. 2026–30. jun. 2027 og `±3 %/°C` incitamentstarif under `30 °C` / over `37 °C` ved `> 65 °C` fremløb; bruger automatisk `Forv_Retur` fra E|Forsyning hvis oplyst).

### Sikkerhed & Privatliv (opfølgning på HACS-review [`hacs/default#14752`](https://github.com/hacs/default/pull/14752))
- **Kryptografisk SRP-tilfældighed (`mitid_browserclient/CustomSRP.py`):** Skiftet fra `random.getrandbits(256)` til `secrets.randbits(256)` ved generering af SRP-hemmeligheden (`a`).
- **Fjernet MitID Bruger-ID fra fejllogs (`mitid_browserclient/BrowserClient.py`):** `user_id` skrives ikke længere til Home Assistant-fejlloggen ved mislykket identifikation eller authenticator-opslag, så bruger-ID'et ikke ender i delte logs eller fejlrapporter.
- **Kortressource:** Opdateret cache-busting ressource-URL til `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.1`.

## [1.3.0] - 2026-11-26

### Ændret & Sikkerhed (HACS review `#14752`)
- **Integrationsejet statisk kortsti (`/kmd_easy_energy/kmd-easy-energy-card.js?v=1.3.0`):** Integrationen kopierer ikke længere dashboard-kortet ind i brugerens `/config/www/js/`-mappe (`install_frontend_card` fjernet), men serverer kortet direkte fra `frontend/` via integrationens egen HTTP-sti. Eksisterende storage-mode Lovelace-ressourcer under `/local/js/kmd-easy-energy-card.js` migreres og deduplikeres automatisk ved opstart (YAML-mode logger en opdateret advarsel med den nye URL).
- **Administratorbeskyttelse på tjenester (`async_register_admin_service`):** `configure_utility`, `reset_setup`, `update_token` og `start_mitid_sync` kræver nu Home Assistant-administratorrettigheder og valideres med eksplicitte skemaer. Vægtablets og ikke-administratorer kan fortsat synkronisere via `kmd_easy_energy.sync` (uden `mitid_username`- eller `notify_service`-felter), og dashboard-kortet skjuler opsætningsknapper (`⚙️`) for ikke-administratorer efter førstegangsopsætning.

### Rettet
- **Styrket KMD/BEOF-måleridentifikation og kundeforhold ([issue #39](https://github.com/DKAnord/fjernvarme-dk-ha/issues/39)):**
  - Rettet klassifikationsfejl i `kmd_supply.py`, så rene `MWh`- og `GJ`-varmemålere uden `m3`/`°C`-enheder eller `"Varme"`-etiket (som f.eks. Bornholms Energi & Forsyning) nu genkendes korrekt som fjernvarmemålere, og fjernet en tautologi i enhedstjekket.
  - Fjernet `"Addresses"` fra `extract_customers()` så adresseposter i KMD-profilen ikke forveksles med kundeforhold, tilføjet fallback til tokenets standard-kundeforhold hvis kundeforhold-opslag returnerer 0 målere, og udvidet `customer_identity()` / `_unit_names()` med ekstra KMD-feltnavne.
  - Ny selvforklarende, persondatafri fejltekst ved manglende varmemåler (viser fundne målerkategorier eller ukendte enheder) og øget trunkeringsgrænse (140/160 → 220 tegn) i fejlbeskeder og feedback-rapporten.

## [1.2.9] - 2026-11-26

### Tilføjet & Bekræftet
- **Albertslund Forsyning bekræftet live (KMD / Min Forsyning 2):** Markeret som ✅ **Bekræftet** efter live-verifikation via MitID (`minforsyning-2.kmd.dk`, `plant=165`), inkl. eksisterende officielle 2026/2027-takster (`0,84048 kr./kWh` årssnit inkl. moms i 2026, `0,79863 kr./kWh` i 2027 samt `±1 %/°C` afkølingstakst under `35 °C` / over `40 °C`) og opdateret kortressource (`/local/js/kmd-easy-energy-card.js?v=1.2.9`).
- **Kalundborg Forsyning bekræftet live (KMD / Min Forsyning 2):** Markeret som ✅ **Bekræftet** efter live-verifikation via MitID (`minforsyning-2.kmd.dk`, `plant=177`, `utility=1`), inkl. eksisterende officiel 2026-takst (`0,80625 kr./kWh` inkl. moms, belastningsbidrag `0,625 kr./m³`, fast arealpris `45,625 kr./m²/år` samt `±0,00375 kr./kWh/°C` ift. `45 °C`).

## [1.2.8] - 2026-11-25

### Tilføjet & Bekræftet
- **Dronninglund Fjernvarme tilføjet og bekræftet live + 2026-takst:** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`dronninglund-fjernvarme`, `forsyningId: 66D241DC-AE10-49F5-A176-81CC8C58BEF7`, `https://eforsyning.dk/dronninglundfjernvarme/`) efter live-verifikation, inkl. automatisk opgradering fra `eforsyning-custom` samt officiel 2026-takst fra [Tarifblad pr. 1. feb. 2026](https://dronninglundfjernvarme.dk/oekonomi-og-referater/tarifblade/aktuelt-tarifblad) (`0,81875 kr./kWh` inkl. moms, fast arealbidrag `25,00 kr./m²/år` inkl. moms, målerleje `750,00 kr./år` inkl. moms og `±1 %/°C` afkølingstarif under `30 °C` / over `40 °C`).
- **Officielle 2026/2027-takster tilføjet til 25 yderligere værker (nu 35/40 værker med indbyggede takster):** Bl.a. det bekræftede værk **Aalborg Forsyning** (`0,95625 kr./kWh`, `14,00 kr./m²/år`, `±2 %/°C`), **Galten Varmeværk**, **Struer Energi**, **Vestforsyning**, **Kalundborg Forsyning**, **Albertslund Forsyning**, **Nykøbing Sjælland Varmeværk**, **Forsyning Helsingør**, **Hjørring Varmeforsyning**, **Fjernvarme Horsens**, **Vestforbrænding**, **Egedal Fjernvarme**, **Fredericia Fjernvarme**, **Vejle Fjernvarme**, **Sønderborg Varme**, **Avedøre Fjernvarme**, **Solrød Fjernvarme**, **Thisted Varmeforsyning**, **Assens Fjernvarme**, **Ringkøbing Fjernvarme**, **Hvide Sande Fjernvarme**, **Kibæk Varmeværk**, **Kjellerup Fjernvarme**, **Ansager Varmeværk** og **Dianalund Fjernvarme**.

### Oprydning
- **Fjernet 5 ikke-fjernvarmeværker fra værklisten:** `lef`, `provas`, `skanderborg-forsyning`, `samn` og `go-energi` (leverer kun vand/spildevand/affald/el — ikke fjernvarme).

## [1.2.7] - 2026-11-25

### Tilføjet
- **Valgfrit fast arealbidrag / abonnement & forventet årsudgift ([issue #37](https://github.com/DKAnord/fjernvarme-dk-ha/issues/37)):**
  - Tilføjet valgfrie indstillinger for **fast arealbidrag inkl. moms (`fixed_fee_dkk_per_m2_year`, kr./m²/år)**, **boligareal / opvarmet areal (`heated_area_m2`, m²)** og **fast årsabonnement / målerbidrag inkl. moms (`fixed_fee_dkk_per_year`, kr./år)** under integrationens indstillinger (`⚙️`), dashboard-kortets indstillingspanel og tjenesten `kmd_easy_energy.configure_utility` (`0 = deaktiveret / standard`).
  - **Hedensted Fjernvarme** har nu indbygget officiel 2026/2027-takst for fast arealbidrag (**`33,75 kr./m²/år` inkl. moms** pr. 1. nov. 2026), som aktiveres automatisk, så snart du indtaster dit boligareal (`m²`).
  - Når et fast bidrag er konfigureret, indregnes det forholdsmæssigt i døgn-, måneds-, års- og prognosetallene (`cost_estimate` og `degree_day.forecast_annual_dkk`), og dashboard-kortet viser KPI-feltet **Forventet årsudgift** (`forecast_annual_dkk`) sammen med `/local/js/kmd-easy-energy-card.js?v=1.2.7`. Standardværdier er `0`, så eksisterende opsætninger uden areal/abonnement er uændrede.

## [1.2.6] - 2026-11-25

### Tilføjet
- **Dynamisk fremløbsafhængig afkølingstarif for Hillerød Forsyning ([issue #36](https://github.com/DKAnord/fjernvarme-dk-ha/issues/36)):**
  - Understøtter nu Hillerød Forsynings officielle 2026/2027-skema (`47 °C` ved `<= 58 °C` fremløb, faldende med `1 °C/°C` til `37 °C` ved `>= 68 °C` fremløb) automatisk ud fra målerens fremløbstemperatur (`TI` fra Watts On, m³-vægtet pr. måned og år).
  - Afkølingstariffen er nu **kun tillæg (ingen bonus)** som standard (`motivation_bonus: false`, `bonus_temp: 0.0`, `+1 %/°C` ved overskridelse af kravet).
  - Tilføjet valgfri manuel overstyring af **fremløbstemperatur (`forward_temp`)** i integrationsindstillinger (`⚙️`), dashboard-kortets indstillingspanel og tjenesten `kmd_easy_energy.configure_utility` (`0 = automatisk fra måler`).

### Rettet
- **Dashboard-kortet for værker uden bonus (`bonus_temp = 0`):** Returtemperatur-grafen og timeprofilen tegner ikke længere en `0 °C`-linje eller kollapser Y-aksen, søjler farves grønne/røde (`OK` / `Gebyr`), og nye kort via `getStubConfig()` bruger automatisk værkets egne grænser.

## [1.2.5] - 2026-11-25

### Tilføjet
- **Frederikshavn Forsyning 2026-takst ([issue #24](https://github.com/DKAnord/fjernvarme-dk-ha/issues/24)):** Indbygget officiel 2026-takst fra [forsyningen.dk/varme/priser](https://www.forsyningen.dk/varme/priser) (`873,75 kr./MWh` inkl. moms pr. 1. nov. 2026 = `0,87375 kr./kWh`; `798,75 kr./MWh` jan–okt 2026 samt `1 %/°C` motivationstarif).

### Rettet
- **Forbedret migrering af eksisterende KMD `MWh`/`GJ`-caches til `kWh` ([issue #24](https://github.com/DKAnord/fjernvarme-dk-ha/issues/24)):** Ved opgradering fra ældre versioner (før `v1.2.3`) genberegnes `Timeprofil` (`hourly.kwh`), `Døgnforbrug` (`total`, `gennemsnit`, `minimum`, `maksimum` ekskl. ufuldstændig slutdag), `Prognose` (ud fra rå `overview`-værdier når de findes) og Home Assistant Energy-statistik nu direkte ud fra de uafrundede cachede punkter ved opstart, så `0,00 kWh/t` og `0,0 kWh/d` ikke bliver hængende frem til næste MitID-synkronisering.

## [1.2.4] - 2026-11-25

### Tilføjet & Bekræftet
- **Hillerød Forsyning bekræftet live + 2026/2027-takst ([issue #34](https://github.com/DKAnord/fjernvarme-dk-ha/issues/34)):** Markeret som ✅ **Bekræftet** efter første live-verifikation på Watts On fra `@MichaelDepner`, inkl. officielle 2026/2027-takster (`0,67 kr./kWh` inkl. moms i 2026, `0,75 kr./kWh` i 2027 samt `1 %/°C` afkølingstarif fra [Hillerød Forsyning Priser & takster 2026](https://hfors.dk/selvbetjening/priser-takster-2026)).
- **Hedensted Fjernvarme tilføjet og bekræftet live + 2026/2027-takst ([issue #35](https://github.com/DKAnord/fjernvarme-dk-ha/issues/35)):** Tilføjet som dedikeret ✅ **Bekræftet** E|Forsyning-værk (`hedensted-fjernvarme`, `forsyningId: 4F2200AF-8833-4237-81D9-E5CEF34582A2`) efter live-verifikation fra `@henningpetersen` (`kWh, m3, °C`), inkl. automatisk opgradering fra `eforsyning-custom` samt officielle 2026/2027-takster (`0,93125 kr./kWh` inkl. moms pr. 1. nov. 2026 / `0,85 kr./kWh` jan–okt 2026 og `2 %/°C` motivationstarif over `40 °C` + automatisk `Forv_Retur` fra [Hedensted Fjernvarmes prisliste 2026](https://hedensted-fjernvarme.dk/oekonomi/priser)).

### Forbedret
- **Automatisk `available_units`-backfill fra eksisterende cache ([issue #34](https://github.com/DKAnord/fjernvarme-dk-ha/issues/34)):** Eksisterende Watts On- og E|Forsyning-installationer, hvis cache stammer fra før `v1.2.3`, får nu efterudfyldt `available_units` (`kWh`, `m3`, `°C`) direkte ved opstart i `_enrich_derived()` ud fra registrerede kapabiliteter og historik.

## [1.2.3] - 2026-11-24

### Tilføjet
- **Bornholms Energi & Forsyning (BEOF) bekræftet live + 2026-takst ([issue #33](https://github.com/DKAnord/fjernvarme-dk-ha/issues/33)):** Markeret som ✅ **Bekræftet** efter live-verifikation fra `@danieln431` via MitID (Min Forsyning 2), inkl. officiel 2026-takst (`0,7275 kr./kWh` inkl. moms og garantiprovision samt `±1 %/°C` afkølingsregulering fra [BEOF priser](https://beof.dk/vores-varme/priser-og-gebyrer/)).
- **Fjernvarme Fyn bekræftet live + 2026-takst ([issue #29](https://github.com/DKAnord/fjernvarme-dk-ha/issues/29)):** Markeret som ✅ **Bekræftet** efter live-verifikation fra `@PalleEngkjaer` på Watts On (`GJ`-konvertering + `MQ` fallback fra `v1.2.1`), inkl. officiel 2026-energipris (`0,5895 kr./kWh` inkl. moms = `163,75 kr./GJ` / `589,50 kr./MWh` fra [Prisfolder 2026](https://www.fjernvarmefyn.dk/media/efafmmg2/fjernvarmepriser_jan_2026.pdf)).
- **Hadsund Fjernvarme Takstblad 2026 ([issue #32](https://github.com/DKAnord/fjernvarme-dk-ha/issues/32)):** Indbygget officiel 2026-takst (`0,62938 kr./kWh` inkl. moms inkl. NOx-afgift og `±2 %/°C` motivationstarif under `30 °C` / over `40 °C` fra [Takstblad-2026.pdf](https://hadsundfjernvarme.dk/p/Hadsund%20Fjernvarme/Priser/Takstblad-2026.pdf)).

### Rettet
- **KMD-målere i `MWh` og `GJ` konverteres nu til `kWh` ([issue #33](https://github.com/DKAnord/fjernvarme-dk-ha/issues/33)):** Når et KMD-/Min Forsyning-værk (f.eks. Bornholms Energi & Forsyning) leverer varmemålerdata i `MWh` eller `GJ` i stedet for `kWh`, ganges års-, måneds-, dags-, time- og prognosetal nu automatisk med `1000` (`MWh`) eller `1 / 0,0036` (`GJ`), så både kortet, HA Energy-statistik og `kr./kWh`-beregninger vises i rigtige `kWh`. Eksisterende ukorrigerede `MWh`/`GJ`-caches migreres automatisk ved opstart.

### Forbedret
- **Hurtigere og mere kompakt HACS-installation (`kmd_easy_energy.zip`):** HACS og Home Assistant Marketplace henter nu en færdigpakket release-fil kun med selve integrationen (`custom_components/kmd_easy_energy`) via GitHubs release-CDN i stedet for hele udviklings-repoet (tests, dokumentation og byggescripts), hvilket gør installation og opdatering hurtigere og mere robust mod GitHub API rate-limits.
- **Automatisk opgradering af `eforsyning-custom` & `available_units`-rapportering ([issue #32](https://github.com/DKAnord/fjernvarme-dk-ha/issues/32)):** Eksisterende `eforsyning-custom`-opsætninger matches nu automatisk på `eforsyning_supplier_id` eller `portal_url` mod `utilities.json` (og kortets indbyggede værkliste), så de automatisk får ✅ **Bekræftet**-status, værkets standardtakster og bynavn uden genopsætning. Samtidig udfylder både `eforsyning_mapping.py` og `wattson_mapping.py` nu `available_units` (`kWh`, `m3`, `°C`), og dashboard-kortets feedback-rapport udleder enheder fra indlæste data som fallback.
- **Desktop (`>= 1280px`) & ultrawide (`>= 1600px`) dashboard-layout (`custom:kmd-easy-energy-card`):**
  - Begrænset kortets maksimale bredde (`max-width: 1480px`), rettet 3+1-ombrydning i KPI-kort og de 4 vejrkorrelerede indsigter (`.insights`) når Home Assistants sidemenu er åben på desktop, og gjort `.bn-main`-klikfladen skarp uden utilsigtede klik på tom plads.
  - Samlet alle aktive SVG-grafer i én `.grid2`: 4-grafs opsætninger uden timedata (f.eks. E|Forsyning) vises nu i et balanceret 2×2-gitter, mens 5-grafs opsætninger (KMD / Watts On) giver den 5. fuldbredde-graf (*Dagligt forbrug*) et bredt `960×220` `viewBox` med fulde dagsnumre og matchende højde på desktop.
- **Graf-læsbarhed, tema-kontrast & flydende værktøjstip:**
  - Tilføjet flydende desktop-tooltip (`#floatTip`) ved hover/fokus direkte over søjler og temperaturpunkter (ud over mobil-linjen `#tip`).
  - Forbedret kontrast i både lyst og mørkt Home Assistant-tema for aksetekster (`.ax`, `.ax-t`, `.ax-bonus`, `.ax-penalty`), tal-glorier (`.val`), kortrammer (`--ha-card-border-color`) og udeblevne linjeskift i signaturforklaringer (`.p-leg span`).
- **Indstillinger (⚙️), MitID QR/OTP & tastaturnavigation:**
  - Centreret MitID QR/OTP-boksen (`max-width: 540px`, `aria-live="polite"`), erstattet overflydende `50%`-inputpar med CSS Grid `.ob-pair`, adskilt `<label for="notifySel">` fra brugerdefineret notify-felt samt tilføjet fuld tastaturbetjening (`Enter`/`Space` på synkroniseringsbanner, `tabindex="0"` på grafelementer, `:focus-visible`-rammer, `Escape` til at lukke indstillinger og `Enter` til at gemme/starte MitID).

## [1.2.2] - 2026-11-24

### Rettet
- **Asynkron tidszone-indlæsning i KMD-synkronisering ([hacs/default#14752](https://github.com/hacs/default/pull/14752#pullrequestreview-6036764245)):** `ZoneInfo("Europe/Copenhagen")` i `coordinator.py` (`_async_fetch_from_kmd`) er erstattet med `await dt_util.async_get_time_zone("Europe/Copenhagen")`, og `zoneinfo`-importen er fjernet, så første indlæsning sker i executor uden at blokere Home Assistants event loop.
- **Hassfest-afhængighed for statisk kortsti (`manifest.json`):** Tilføjet `"http"` til `after_dependencies` i `manifest.json`, da integrationen registrerer `/local/js/kmd-easy-energy-card.js?v=1.2.2` direkte via `StaticPathConfig`.

## [1.2.1] - 2026-11-24

### Tilføjet & Bekræftet
- **Hadsund Fjernvarme tilføjet og bekræftet live (E|Forsyning):** Markeret som ✅ **Bekræftet** efter live-verifikation fra `@cokeman0` ([issue #16](https://github.com/DKAnord/fjernvarme-dk-ha/issues/16)), inkl. forudfyldt `forsyningid` (`49C73776-76BE-4382-BA5C-2B4E7384CC34`) og portal-URL (`https://eforsyning.dk/hadsundfjernvarme/`).

### Rettet
- **Watts On `MQ`-kvalitetsfilter (Fjernvarme Fyn, [issue #29](https://github.com/DKAnord/fjernvarme-dk-ha/issues/29)):** `parse_heat_items()` accepterer nu også blanke/kendte gyldige kvalitetsværdier og falder sikkert tilbage til ikke-ugyldige intervaller med `quality_fallback`-markering, når et værk ikke returnerer `"Measured"`, så alle aflæsninger ikke længere springes over som `not_measured`. Samtidig registreres de sete `MQ`-værdier (kun nøgler og antal, ingen persondata) i `wattson.quality_seen` i diagnostics.
- **Dashboard-kort på dansk Home Assistant og helt nye installationer ([issue #16](https://github.com/DKAnord/fjernvarme-dk-ha/issues/16)):** Kortet finder nu automatisk overblikssensorer med dansk endelse (`*_overblik`), suffikser (f.eks. `*_overview_2`) og omdøbte sensorer i stedet for at falde tilbage til Kredsløb/MitID-guiden. Derudover registrerer integrationen nu selve `/local/js/kmd-easy-energy-card.js?v=1.2.1` direkte via Home Assistants statiske HTTP-rute (`StaticPathConfig`), så kortet virker med det samme selv på nye installationer uden `<config>/www` ved opstart (uden en ekstra genstart).

## [1.2.0] - 2026-11-23

### Tilføjet & Bekræftet
- **Middelfart Fjernvarme bekræftet live (E|Forsyning):** Markeret som ✅ **Bekræftet** efter live-verifikation fra **Jesper Madsen**, inkl. officiel takst pr. 1. juli 2026 (`0,705 kr./kWh` inkl. moms, `±1 %/°C` motivationstarif med maks. `±20 %` regulering samt `37 °C` standard forventet returtemperatur).
- **Automatisk forventet returtemperatur (`Forv_Retur`) fra E|Forsyning:** Når et E|Forsyning-værk leverer feltet `Forv_Retur` i dagsdataene, gemmes det m³-vægtet og bruges automatisk som forventet returtemperatur i bonus-/gebyrberegning og grafer, medmindre du selv har indtastet andre grænser.
- **Hurtig indtastning af varmepris (`kr./kWh`), forventet returtemperatur (`°C`) & motivation (`%/°C`) direkte på kortet:** Tryk på **⚙️** på dashboard-kortet (virker nu for både KMD, E|Forsyning og Watts On) eller følg det diskrete hint, når kWh-pris ikke er sat endnu. Integrationens indstillingsdialog hedder nu også *Dansk Fjernvarme — Indstillinger* og har fået et dedikeret `% pr. °C`-felt samt `0 = automatisk` for returtemperaturgrænser.

### Forbedret
- **Skarpere fejlrapporter & danske MitID-fejltekster:** GitHub-fejlrapporter skelner nu mellem `Card Version` og backendens `Integration Version`, vedlægger sanitiseret `Sync State` / `Last Sync Message` uden persondata, og oversætter ukendt MitID Bruger-ID samt parallelle MitID-sessioner til tydelige danske fejlbeskeder.

## [1.1.0] - 2026-11-23

### Tilføjet & Bekræftet
- **Frederikshavn Forsyning bekræftet live (KMD / MitID):** Markeret som ✅ **Bekræftet** efter live-verifikation fra `@tirolel` ([issue #24](https://github.com/DKAnord/fjernvarme-dk-ha/issues/24), `MWh` & `M3`).
- **Sorø Fjernvarme tilføjet og bekræftet live (E|Forsyning):** Første fuldt bekræftede E|Forsyning-værk takket være `@Crallebab` ([issue #25](https://github.com/DKAnord/fjernvarme-dk-ha/issues/25)), inkl. forudfyldt `forsyningid` (`CE44A147-CE18-483B-81AF-29A188E33067`) og officiel 2026-takst (`0,981 kr./kWh` inkl. moms samt `±1 %/°C` under 35 °C / over 45 °C).
- **20 nye forudfyldte E|Forsyning-fjernvarmeværker (22 i alt):** Horsens, Vestforbrænding, Egedal, Fredericia, Vejle, Sønderborg Varme, SONFOR Varme, Køge, Høje Taastrup, Avedøre, Middelfart, Solrød, Thisted, Assens, Ringkøbing, Hvide Sande, Kibæk, Kjellerup, Ansager og Dianalund — alle verificeret offentligt mod `GetVaerkSettings`.
- **Live søgbar E|Forsyning-værksliste (300+ værker):** Ny mulighed i opsætningen (*🔎 Søg blandt alle E|Forsyning-værker*) henter alle varmeværker direkte fra `eforsyning.dk` (vandværker filtreres fra), slår `forsyningid` op automatisk og falder pænt tilbage til manuel indtastning ved netværksfejl.
- **Automatisk opslag fra portal-URL eller slug (intet F12 påkrævet):** Under *Andet E|Forsyning-værk* (og genkonfigurering) kan du nu indsætte en portal-URL (f.eks. `https://eforsyning.dk/horsens/`), et slug (`horsens`) eller en `forsyningid`-UUID. Integrationen henter automatisk `forsyningid`, værknavn og portal-URL — og vælger automatisk rigtig enhed ved multi-værkssider eller viser en vælger.
- **E|Forsyning-vælger & statusbadge:** Værk-vælgeren og opsætningsguiden for E|Forsyning skelner nu mellem ✅ **Bekræftet live** (Sorø Fjernvarme) og 🧪 **Afventer 1. test** (øvrige værker).

## [1.0.1] - 2026-11-22

### Rettet
- **Indsigter efter skift fra El til Varme:** Månedssøjlerne blev opdateret, men R², grundlast, kWh/HDD og døgnrytme kunne blive liggende på den gamle elmålers tal. Vejrarkivet (og dermed indsigterne) blev kun beregnet én gang om dagen, og time-/dagshistorik for den forrige måler blev ikke nulstillet. Fra v1.0.1 genberegnes indsigterne ved hver synkronisering ud fra de aktuelle månedstal, og et skift af kundeforhold/måler rydder den cached forbrugshistorik (ikke udetemperaturen) og henter varmemålerens data forfra. Home Assistant Energy-statistik skrives derefter på ny (upsert) for den valgte måler.

## [1.0.0] - 2026-11-22

Første stabile **1.0.0**-udgivelse (ude af beta) af **Dansk Fjernvarme** (`DKAnord/fjernvarme-dk-ha`, ikke-breaking teknisk domæne `kmd_easy_energy`).

### Samlet højdepunkt i 1.0.0
- **Tre danske fjernvarmebackends i én lokal integration:** **KMD Easy Energy / Min Forsyning 2** (100 % lokalt MitID-login med QR eller 4-cifret engangskode), **Watts On** (browser-login med roterende refresh token) og **E|Forsyning** (forbrugernummer + webpinkode).
- **Bekræftet live på tre værker:** **Kredsløb**, **Energi Ikast** (Min Forsyning 2, `@BenzDK` i #19) og **Aalborg Forsyning** (Watts On, `@dkvand` i PR #9).
- **Rigtig varmemåler på Min Forsyning 2 (inkl. fra 0.3.7):** Konti med flere kundeforhold vælger automatisk **Varme** (aldrig El eller Vand), og konti med flere varmemålere kan vælge den rigtige under integrationens indstillinger.
- **Omkostningsestimater i kr. på tværs af alle udbydere:** 4 nye estimatsensorer + indbygget `💰 Estimeret forbrug i kr.`-panel på dashboard-kortet, procentbaseret motivationstarif og skærpede R²/HDD-indsigter.
- **HACS Marketplace-klar:** Fuld HACS + Hassfest-validering, ikke-blokerende opstart og XSS-hærdning i kortet.

## [0.3.7] - 2026-11-22

### Rettet
- **KMD / Min Forsyning 2 med flere kundeforhold:** En konto kan have el som første (standard) kundeforhold og fjernvarme+vand som et senere. Integrationen tog tidligere `Customers[0]` og `meters[0]`, så kortet kunne vise elmålerens flade kWh-serie (E17, GSRN/EAN 5713…) i stedet for **Varme**. Fra v0.3.7 gennemgås alle kundeforhold, og der vælges automatisk varmemåleren (ikke El, ikke Vand). Hvis der er flere varmemålere, vælges den under integrationens indstillinger efter første synkronisering — el vælges aldrig tavst.
- **Indsigter:** Måneder uden data eller med 0 kWh springes over. kWh/HDD vises kun for år med nok data og reelt rumvarmeforbrug (ikke 0,00). Kortet påstår ikke længere, at forbruget "følger temperaturen tæt", når R² er lav, og skjuler HDD-året, når det ikke kan beregnes.

## [0.3.6] - 2026-11-22

### HACS-kvalitet & sikkerhed
- **Ikke-blokerende versionsopslag:** `async_ensure_lovelace_card_resource` læser nu `manifest.json` via `hass.async_add_executor_job`, så Home Assistants event loop ikke blokeres ved opstart.
- **Sikkerhedshærdning i dashboard-kortet:** URL-scheme-tjek (`https?://`) før `window.open` på portal-knappen samt `esc()` på de sidste SVG `data-tip`-attributter.

## [0.3.5] - 2026-11-22

### Navneskifte & HACS Marketplace-forberedelse (ikke breaking)
- **Nyt navn og repo:** Integrationen hedder nu **Dansk Fjernvarme** i HACS og Home Assistant, og GitHub-repoet er flyttet til [`DKAnord/fjernvarme-dk-ha`](https://github.com/DKAnord/fjernvarme-dk-ha) (GitHub omdirigerer automatisk fra det gamle navn).
- **100 % ikke-breaking:** Teknisk `domain` (`kmd_easy_energy`), kort-type (`custom:kmd-easy-energy-card`) og alle entitet-/statistik-ID'er er bevaret uændret, så eksisterende opsætninger og Energy-historik fortsætter uden afbrydelse.
- **Tak & Credits:** Tilføjet en samlet credits-sektion i `README.md` til [kpoppel/homeassistant-eforsyning](https://github.com/kpoppel/homeassistant-eforsyning) (Apache-2.0), [TheRealBatBro/Home-Assistant-Novafos-V2](https://github.com/TheRealBatBro/Home-Assistant-Novafos-V2) (MIT), [Hundter/MitID-BrowserClient](https://github.com/Hundter/MitID-BrowserClient) (MIT) og [@dkvand](https://github.com/dkvand).

## [0.3.4] - 2026-11-22

### Omkostningsestimater & Dashboard (alle udbydere)
- **4 nye udbyder-uafhængige kr.-estimatsensorer** (`Effektiv varmepris`, `Estimeret forbrug (seneste døgn)`, `Estimeret forbrug (denne måned)`, `Estimeret forbrug (i år)` med `monthly_dkk`-attribut) — virker på tværs af KMD, Watts On og E|Forsyning, når varmepris er kendt eller indtastet under integrationens indstillinger.
- **Nyt `💰 Estimeret forbrug i kr.`-panel på dashboard-kortet:** Viser estimat for seneste døgn, denne måned, i år samt effektiv kr/kWh inkl. bonus/gebyr (ekskl. faste afgifter) og `~kr.` i månedsgrafens tooltips — inspireret af [@dkvand](https://github.com/dkvand)s dashboard.
- **Procentbaseret motivationstarif** (`motivation_pct_per_k`) i `tariff.py`, så fx ±2 %/°C automatisk skalerer med den valgte varmepris.
- **Kortets indbyggede værkliste** er synkroniseret med `utilities.json` (Aalborg `confirmed`, Helsingør/Fyn/Hillerød på Watts On), og misvisende `0 kWh` for forrige år uden data skjules.

## [0.3.3] - 2026-11-22

### Watts On
- **Aalborg Forsyning** er markeret som ✅ bekræftet live — stor tak til [@dkvand](https://github.com/dkvand) for live-test, sparring og PR #9 (varme-endpoint og felter `En` / `Vol` / `TI`/`TO` verificeret i v0.3.2).
- Nye Watts On-værker i værk-vælgeren, alle 🧪 afventer første test (beta-testere søges): **Forsyning Helsingør**, **Fjernvarme Fyn** og **Hillerød Forsyning**. Portalerne er verificeret mod Watts' officielle support og værkernes egne sider. Varmemåleren skal først parres i Watts On-appen.
- **Forsyning Helsingør** er skiftet fra KMD-kandidat til Watts On, fordi værket officielt viser fjernvarme i Watts On ([fh.dk/watts](https://www.fh.dk/watts)). Kunder hos Hornbæk Fjernvarme er undtaget. **Novafos** er ikke tilføjet (kun vand).
- Værk-vælgeren viser `✅` / `🧪` for Watts On-værker på samme måde som for KMD-værker.

## [0.3.2] - 2026-11-22

### Rettet
- Efter MitID-godkendelse kunne login hos visse KMD-værker ende med `OIDC authorization code not returned` og URL'en `/Identity/Account/ExternalLogin?…client_id=48…`. `48…` er Kredsløbs OIDC-klient. For andre værker (fx **Energi Ikast**, som bruger **Min Forsyning 2**) faldt opdagelsen tavst tilbage til Kredsløbs klient, så MitID lykkedes, men værkets portal ikke kendte brugeren. Fra v0.3.2 opdages Min Forsyning 2 (`login_type=mf`, fælles klient, `utility` fra plant-nummer) automatisk, og en mislykket opdagelse er en tydelig fejl i stedet for et stille Kredsløb-fald tilbage.
- Auto-POST af SAML/callback-formularer følger nu også formularer uden `action` (de postes til den aktuelle URL) og tager named submit-knapper med. Interaktive sider (første login, opret bruger, vilkår) postes ikke automatisk; kortet viser en dansk besked om at logge ind én gang i en almindelig browser først. Side-titel og eventuelle `error`/`remoteError` logges renset (uden e-mail, tokens eller CPR).

### Watts On / Aalborg Forsyning
- Varme-endpointet er verificeret live i Aalborg af [@dkvand](https://github.com/dkvand) (PR #9, live-test og sparring): `heating/api/v1/devices/{device_id}/consumption/recent` med `?newerThan=`. Feltnavne `En` (kWh), `Vol` (m³) og `TI`/`TO` (frem-/returtemperatur) genkendes. De gamle gættede stier beholdes som fallback.

## [0.3.1] - 2026-11-22

### Rettet
- Efter opdatering fra v0.2.x til v0.3.0 kunne MitID-QR-koden mangle på dashboard-kortet. Home Assistant cacher filer under `/local/` i 31 dage, så browseren eller Companion-appen kunne blive ved med at køre det gamle kort, som læste de fjernede attributter `mitid_qr_svg` / `mitid_otp_code`. Integrationen opretter eller opdaterer nu selv Lovelace-ressourcen til `/local/js/kmd-easy-energy-card.js?v=<version>`. I YAML-tilstand logges en advarsel, hvis URL'en mangler eller er uversioneret.

## [0.3.0] - 2026-11-22

Første stabile **0.3.0**-udgivelse. Samler indholdet fra `v0.3.0-beta.1`–`v0.3.0-beta.4` plus en tydeligere førstegangsguide. Bygger videre på **v0.2.1** (CET-timehentning, spidstime-grafer, fjernet Aula-script).

### Førstegangsopsætning
- README og config-flowet gør det tydeligt, at **Submit kun opretter integrationen**. MitID-login sker bagefter på dashboard-kortet med **🚀 Gem & Start MitID-synkronisering**.
- Ser man en opsætningsdialog med "Login & Token" og et Access token-felt, kører man den gamle **v0.2.0** og skal opdatere i HACS.

### Session-baseret synkronisering (KMD)
- **Hvert tryk på Synkroniser er ét MitID-login.** Data siden sidste synkronisering hentes (inkl. Energy-timestatistik), og KMD-adgangen (gyldig ca. 1 time, ingen refresh token) kasseres straks og gemmes aldrig.
- **Ingen baggrundspolling** mod KMD. Efter genstart vises de senest hentede tal fra den private cache uden kontakt til KMD.
- **Ingen reauth/reparation for udløbet token.** Kun et login, der reelt fejler, vises som fejl på kortet.
- **Blød weekend-påmindelse:** Lørdag og søndag vises en rolig info-linje under Synkroniser-knappen, hvis der ikke er synkroniseret torsdag, fredag eller lørdag samme uge. Ingen notification, repair eller push. `binary_sensor.<værk>_sync_reminder` kan bruges i egne automatiseringer og kan slås fra.
- Ny sensor `sensor.<værk>_last_synced` (*Sidst synkroniseret*). Første synkronisering henter op til 12 måneders timehistorik; senere synkroniseringer udfylder hullet. Statistikken skrives pr. time (upsert).
- **Migrering (config entry 1.1 → 1.2):** et ev. gemt token fjernes automatisk.

### MitID: QR fra tablet/computer og stabil scanning
- Skift til 4-cifret engangskode er **kun** nødvendigt, når opsætningen sker på **samme telefon** som MitID-appen. På tablet eller computer scannes QR-koden på kortet.
- Kortet viser begge MitID QR-frames (skifter hvert sekund), større QR med hvid baggrund og ISO quiet zone.
- In-place QR-opdatering uden at rive Shadow DOM ned; ingen kunstig 1,2 s forsinkelse efter MitID long-poll.
- OTP/QR leveres via websocket-abonnementet `kmd_easy_energy/mitid/subscribe` (virker også for ikke-admin, typisk vægtablet). Eventet `kmd_easy_energy_mitid_challenge` indeholder kun status. Koden lægges ikke på sensorattributter eller i recorderen.

### Udetemperatur
- Rækkefølge: valgfri HA-udetemperatursensor (døgnmiddel fra recorderens langtidsstatistik) → Open-Meteo ved HA-hjemmelokation → værkets placering.
- **Rettet:** tidligere blev værkets koordinater kopieret ind ved opsætning, så HA-hjemmelokationen reelt aldrig blev brugt.
- Kilden vises på kortet og i attributterne `temp_source` / `outdoor_temp` (ingen koordinater). **Migrering 1.2 → 1.3** (ikke brudende).

### E|Forsyning (eksperimentel, ikke testet live)
- Ny backend for værker på **E|Forsyning** (eforsyning.dk / DFF-EDB). Første værk: **Hjørring Varmeforsyning**. Login med forbrugernummer + webpinkode (intet MitID). Automatisk daglig synkronisering. Daglige aflæsninger (ingen timedata, saldo eller budgetprognose).
- Protokollen er studeret fra og genimplementeret efter [kpoppel/homeassistant-eforsyning](https://github.com/kpoppel/homeassistant-eforsyning) (Apache-2.0).

### Watts On / Aalborg Forsyning (eksperimentel, uofficiel, ikke testet live)
- Ny backend `wattson` for fjernvarme vist i **Watts On**-appen. Login i browseren uden MitID (indsæt den sidste `msauth://`-adresse). Kun et refresh token gemmes. Varme-endpoint og feltnavne er gættet; ukendt data skjules frem for at gættes.
- Bygget med [TheRealBatBro/Home-Assistant-Novafos-V2](https://github.com/TheRealBatBro/Home-Assistant-Novafos-V2) (MIT) som inspiration.

### Kapabilitetsstyret kort og entiteter
- Coordinatoren udstiller `capabilities`. Kortet skjuler grafer, KPI-felter og indsigter uden data og viser kun MitID-UI, når backenden bruger MitID. Sensorer oprettes kun, når backenden kan udfylde dem.

### Sikkerhed, Energy-dashboard og pakning
- Forbrugscache skrives til Home Assistants private `.storage` (`kmd_easy_energy.<entry_id>`), ikke til den uautentificerede `www/`-mappe. Eksisterende `www/`-cache migreres og slettes.
- Diagnostics-platform redigerer tokens, MitID-brugernavn, kunde-/måler-id, GPS-koordinater, push-service og adresser.
- Timeværdier (kWh og m³) importeres som eksterne statistikker (`kmd_easy_energy:energy_<entry>` / `:volume_<entry>`) til Energy-dashboardet. Valgfri varmepris i kr./kWh (Kredsløb: offentlig takst for indeværende år). Sensorer for motivationstarif, kWh pr. graddag, årsprognose og unormalt forbrug. Integrationen sender **ingen** lækage-notifikationer af sig selv.
- Entitetsnavne bruger `translation_key` (dansk og engelsk). Vendoret MitID BrowserClient har LICENSE (MIT, © 2024 Hundter) og et root-`NOTICE`. Minimum Home Assistant i `hacs.json` er **2024.12.0**. Forberedte brand-ikoner ligger i `docs/home-assistant-brands/`.

### Brudende ændringer (for tilpassede dashboards og automatiseringer)
- Attributterne `mitid_otp_code` og `mitid_qr_svg` er fjernet. Brug det medfølgende kort 0.3.0 eller websocket-abonnementet `kmd_easy_energy/mitid/subscribe`.
- Access tokens gemmes ikke, og der er ingen baggrundspolling. Automatiseringer, der kaldte `kmd_easy_energy.refresh` for at hente nye data, skal i stedet bruge `start_mitid_sync` (kræver godkendelse i MitID-appen).
- Attributten `token_expired` og reauth-flowet er fjernet.

## [0.2.1] - 2026-11-22

### Ændret
- Timehenting i `kmd_client.py` bruger nu Europe/Copenhagen midnat (UTC-bounds) og falder tilbage til dag-for-dag, hvis enkelte timer mangler i flerdages-svar.
- Timeprofilen (MTD) gennemsnitliggør pr. time pr. dag og ignorerer punkter uden for de komplette dage.
- Dashboard-kortet (`0.2.1`): bedre graf-læsbarhed og automatisk spidstime-detektion.
- Fjernet død Aula-login-kode (`mitid_browserclient/login_flows/aula.py`).

## [0.2.0] - 2026-11-22


### Tilføjet
- **100% lokal MitID-godkendelse i Home Assistant (ren Python):** OIDC PKCE + NemLog-in + MitID SRP (`BrowserClient` + `UrllibSession`) uden behov for Chromium eller ekstern add-on.
- **Smart værk-vælger:** 17 danske fjernvarmeværker opdelt i `✅ Bekræftet` (Kredsløb) og `🧪 Afventer første test` / `🔎 Kandidater`, plus brugerdefineret portal-URL.
- **Plug-and-Play Lovelace-kort (`custom:kmd-easy-energy-card`):**
  - Førstegangsopsætnings-wizard med live visning af 4-cifret MitID-engangskode eller QR-kode.
  - 4 KPI-kort, 5 interaktive SVG-grafer og 4 Open-Meteo vejrkorrelerede indsigter.
  - Indbygget anonymiseret feedback-knap til at bekræfte eller fejlmelde nye værker på GitHub.
  - Automatisk installation af `/local/js/kmd-easy-energy-card.js` ved opsætning af integrationen.
- **Rettet `ZoomLevel=3` timeprofil:** Automatisk dag-for-dag fallback med deduplikering, når KMD's API returnerer nul-udfyldte flerdages-svar.
