# 🔥 Dansk Fjernvarme — Home Assistant Integration & Dashboard

[![Åbn i HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=DKAnord&repository=fjernvarme-dk-ha&category=integration)
[![Tilføj integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=kmd_easy_energy)

Komplet, **100 % lokal** Home Assistant-integration (`kmd_easy_energy`) med **Plug-and-Play dashboard-kort** (`custom:kmd-easy-energy-card`) til danske fjernvarmeværker på **KMD Easy Energy / Min Forsyning**, **E|Forsyning**, **Verdo Selvbetjening**, **KMD EnergyKey / Webtools 3** og **Watts On** — direkte på Raspberry Pi, Home Assistant OS og Docker uden Chromium eller ekstern server.

> [!NOTE]
> Officielt tilgængelig i **HACS / Home Assistant Marketplace** (`v1.9.7` — se [`CHANGELOG.md`](CHANGELOG.md) for versionshistorik). **85 værker er bekræftet live**, **alle 104** forudfyldte værker har officielle 2026/2027-takster indbygget, og over **300+ E|Forsyning-værker** kan vælges direkte fra opsætningsguiden.

---

## 📸 Screenshots & Demo

<p align="center">
  <img src="docs/screenshots/kmd-fjernvarme-demo.gif" alt="Dansk Fjernvarme HA Demo (MitID QR, sync, hover-tooltip og grafer)" width="780" />
</p>

| Desktop-overblik (inkl. 💰 årsudgift & weekend-puf) | Dynamisk afkølingstarif (fremløbsafhængig) |
| :---: | :---: |
| <img src="docs/screenshots/kmd-fjernvarme-desktop-overview.png" alt="Desktop overblik inkl. forventet årsudgift" width="420" /> | <img src="docs/screenshots/kmd-fjernvarme-dynamic-tariff.png" alt="Dynamisk fremløbsafhængig afkølingstarif" width="420" /> |

| MitID QR & pris-/abonnementsindstillinger | Mobil-grafer & Spidstime |
| :---: | :---: |
| <img src="docs/screenshots/kmd-fjernvarme-setup-mitid.png" alt="MitID QR opsætning og prisindstillinger" width="380" /> | <img src="docs/screenshots/kmd-fjernvarme-mobile-charts.png" alt="Mobil grafer" width="210" /> |

---

## ✨ Hvad får du?

- **📊 Rent dashboard uden tomme kort:** Kortet tilpasser sig automatisk de data, dit værk leverer — grafer, KPI'er og indsigter uden data skjules helt. Mangler varmepris, fremløbstemperatur eller boligareal til faste bidrag, vises højst én diskret note med genvej til indtastning, som nemt kan lukkes (`✕`) og gemmes pr. enhed.
- **💰 Officielle 2026/2027-takster & årsudgift:** Alle 104 forudfyldte værker kommer med officielle forbrugspriser, bonus/gebyr-afkølingsregler (inkl. dynamisk fremløbsafhængig kurve) og valgfrie faste bidrag (`kr./m²/år` + `kr./år`) til beregning af forventet årsudgift.
- **🔐 100 % lokalt MitID & login i Home Assistant:** Understøtter både roterende **QR-kode** og **4-cifret engangskode** direkte på kortet for KMD og Verdo (MitID), samt **e-mail/adgangskode** på Verdo og Webtools, **forbrugernummer/webpinkode eller e-mail/adgangskode** på E|Forsyning og browser-PKCE på Watts On.
- **⚡ Home Assistant Energy-dashboard (klar til HA 2027.1+ Varme / Heat):** Importerer timedata eller døgnserier som eksterne statistikker (`kWh`, `m³` og variabel varmeudgift i `DKK`) og eksponerer faste bidragssensorer (`DKK/month` og `DKK/year`) til HA 2027.1+ **Faste omkostninger**, så historik og grafer passer uden dobbelttælling.
- **🌡️ Lokal-først udetemperatur & vejrindsigter:** Bruger din egen Home Assistant-temperatursensor (langtidsstatistik) først og supplerer automatisk med Open-Meteo for graddage (`HDD17`), R²-sammenhæng, grundlast og årsprognose.
- **📣 Privatlivsvenlig værk-feedback:** Tester du et endnu ikke bekræftet værk, kan du sende teknisk kompatibilitet (kun værk-ID og fundne målerenheder — ingen persondata) via knappen på kortet eller i et [GitHub-issue](https://github.com/DKAnord/fjernvarme-dk-ha/issues).

---

## 🚀 Kom godt i gang (3 trin)

1. **Installér fra HACS / Marketplace:** Klik på **Åbn i HACS** øverst (eller søg efter **Dansk Fjernvarme** under Integrationer i HACS) → klik **Hent (Download)** → **genstart Home Assistant**.
2. **Tilføj integrationen:** Klik på **Tilføj integration** øverst (eller gå til **Indstillinger → Enheder og tjenester → Tilføj integration → Dansk Fjernvarme**), vælg dit fjernvarmeværk, og følg guiden.
3. **Tilføj dashboard-kortet:** Redigér dit dashboard → **Tilføj kort** → vælg **Dansk Fjernvarme: Dashboard**. *(Lovelace-ressourcen oprettes og opdateres automatisk i storage-tilstand.)*

<details>
<summary>Lovelace YAML-tilstand, browser-cache &amp; fejlfinding</summary>

* Kortet serveres direkte fra integrationens statiske HTTP-rute uden at skrive til `/config/www/`.
* Bruger du **Lovelace i YAML-tilstand**, skal du registrere ressourcen manuelt som `JavaScript-modul` (se også [`dashboards/lovelace-plug-and-play.yaml`](dashboards/lovelace-plug-and-play.yaml)):
  * **URL:** `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.9.7`
  * **Ressourcetype:** `module` (`JavaScript-modul`)
* Home Assistant kan cache statiske filer og ældre `/local/`-ressourcer i op til **31 dage**. Hvis du ser gammel brugerflade eller mangler QR-kode efter en opdatering: tjek ressource-URL'en under **Indstillinger → Dashboards → (`⋮`) Ressourcer**, lav en hård genindlæsning (**Ctrl+Shift+R** / **Cmd+Shift+R**), eller vælg **Nulstil frontend-cache** i Companion-appen. Du kan verificere den indlæste version på kortelementet via `data-kmd-card-version="1.9.7"`.

</details>

---

## 🏭 Understøttede varmeværker

### ✅ Bekræftet live (85 værker)

<details>
<summary>Vis alle 85 live-bekræftede varmeværker (KMD, Verdo, Webtools, Watts On &amp; E|Forsyning)</summary>

| Værk | By | Platform | Portal |
|---|---|---|---|
| **Kredsløb** | Aarhus / Brabrand | KMD Easy Energy | https://minvarme.kredslob.dk/ |
| **Galten Varmeværk** | Galten | KMD Easy Energy | https://minvarme.kredslob.dk/ |
| **Energi Ikast** | Ikast | KMD (Min Forsyning 2) | https://energi-ikast.dk/ |
| **Frederikshavn Forsyning** | Frederikshavn | KMD Easy Energy | https://www.forsyningen.dk/selvbetjening |
| **Bornholms Energi & Forsyning (BEOF)** | Bornholm | KMD (Min Forsyning 2) | https://minforsyning.beof.dk/ |
| **Kalundborg Forsyning** | Kalundborg | KMD (Min Forsyning 2) | https://kalfor.dk/selvbetjening/min-forsyning |
| **Albertslund Forsyning** | Albertslund | KMD (Min Forsyning 2) | https://forsyning.albertslund.dk/selvbetjening |
| **Vestforsyning** | Holstebro | KMD (Min Forsyning) | https://www.vestforsyning.dk/selvbetjening/ |
| **Silkeborg Forsyning** | Silkeborg | KMD (Min Forsyning 2) | https://www.silkeborgforsyning.dk/selvbetjening/ |
| **Brønderslev Forsyning** | Brønderslev | KMD (Min Forsyning 2) | https://www.bronderslevforsyning.dk/ |
| **Nyborg Forsyning & Service** | Nyborg | KMD (Min Forsyning 2) | https://minforsyning-2.kmd.dk/?plant=120&utility=0&plus=True |
| **Fors A/S (Roskilde)** | Roskilde / Holbæk | KMD Easy Energy | https://www.fors.dk/login/ |
| **Halsnæs Forsyning** | Frederiksværk / Halsnæs | KMD (Min Forsyning 2) | https://hnf.dk/selvbetjening/ |
| **Envafors / SK Forsyning** | Slagelse / Korsør | KMD (Min Forsyning 2) | https://www.envafors.dk/slagelse/selvbetjening/min-side |
| **Lolland Forsyning** | Nakskov / Lolland | KMD (Min Forsyning 2) | https://lollandforsyning.dk/kunde/varme/ |
| **Kerteminde Forsyning** | Kerteminde | KMD (Min Forsyning 2) | https://www.kertemindeforsyning.dk/minforsyning-forbrugsapp |
| **Struer Energi** | Struer | KMD (Min Forsyning 2) | https://struerenergi.dk/selvbetjening/ |
| **Glostrup Forsyning** | Glostrup | KMD (Min Forsyning 2) | https://glostrupforsyning.dk/selvbetjening/min-forsyning |
| **Ringsted Forsyning** | Ringsted | KMD (Min Forsyning 2) | https://ringstedforsyning.dk/min-forsyning |
| **Forsyning Helsingør (Mit FH)** | Helsingør | KMD (Min Forsyning 2) | https://www.fh.dk/selvbetjening/mit-fh |
| **Verdo Varme (Herning)** | Herning | Verdo Selvbetjening | https://selvbetjening.verdo.dk/ |
| **Verdo Varme (Randers)** | Randers | Verdo Selvbetjening | https://selvbetjening.verdo.dk/ |
| **Frederiksberg Forsyning** | Frederiksberg | KMD EnergyKey / Webtools 3 | https://webtools.frb-forsyning.dk/ |
| **Aalborg Forsyning** | Aalborg | Watts On | https://aalborgforsyning.dk/services/forbrug/watts-on/ |
| **Fjernvarme Fyn** | Odense / Fyn | Watts On | https://www.fjernvarmefyn.dk/spar-paa-energien/overblik/watts-on-app/ |
| **Hillerød Forsyning** | Hillerød | Watts On | https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme |
| **Sorø Fjernvarme** | Sorø | E\|Forsyning | https://eforsyning.dk/soroe/ |
| **Middelfart Fjernvarme** | Middelfart | E\|Forsyning | https://eforsyning.dk/middelfartfjernvarme/ |
| **Hadsund Fjernvarme** | Hadsund | E\|Forsyning | https://eforsyning.dk/hadsundfjernvarme/ |
| **Hedensted Fjernvarme** | Hedensted | E\|Forsyning | https://eforsyning.dk/hedenstedfjernvarme/ |
| **Dronninglund Fjernvarme** | Dronninglund | E\|Forsyning | https://eforsyning.dk/dronninglundfjernvarme/ |
| **Kongerslev Fjernvarme** | Kongerslev | E\|Forsyning | https://eforsyning.dk/kongerslev/ |
| **Grenaa Varmeværk** | Grenaa | E\|Forsyning | https://eforsyning.dk/grenaa-varmevaerk/ |
| **Sønderborg Varme** | Sønderborg | E\|Forsyning | https://www.sonderborg-varme.dk/eforsyning/ |
| **Vinderup Varmeværk** | Vinderup | E\|Forsyning | https://eforsyning.dk/vinderupvarme/ |
| **Marstal Fjernvarme** | Marstal | E\|Forsyning | https://www.solarmarstal.dk/eforsyning/ |
| **Vestforbrænding** | Glostrup / Storkøbenhavn | E\|Forsyning | https://eforsyning.dk/vestfor/ |
| **Spjald Fjernvarme- og Vandværk** | Spjald | E\|Forsyning | https://eforsyning.dk/spjaldvarme/ |
| **Odder Forsyningsselskab I/S** | Odder | E\|Forsyning | https://eforsyning.dk/odderforsyningsselskab-varme/ |
| **Hammel Fjernvarme a.m.b.a.** | Hammel | E\|Forsyning | https://eforsyning.dk/hammelfjernvarme/ |
| **Greve Fjernvarme** | Greve | E\|Forsyning | https://eforsyning.dk/grevefjernvarme/ |
| **Viborg Varme** | Viborg | E\|Forsyning | https://eforsyning.dk/viborg/ |
| **Aalestrup-Nørager Energi a.m.b.a.** | Aalestrup / Nørager | E\|Forsyning | https://eforsyning.dk/an-energi-varme/ |
| **Aabenraa Fjernvarme** | Aabenraa | E\|Forsyning | https://eforsyning.dk/aabenraa-fjernvarme/ |
| **Fjernvarme Horsens** | Horsens | E\|Forsyning | https://eforsyning.dk/horsens/ |
| **Thisted Varmeforsyning** | Thisted | E\|Forsyning | https://eforsyning.dk/thisted-varmeforsyning/ |
| **Haslev Fjernvarme A.m.b.a.** | Haslev | E\|Forsyning | https://eforsyning.dk/haslev-fjernvarme/ |
| **Lemvig Varmeværk a.m.b.a.** | Lemvig | E\|Forsyning | https://eforsyning.dk/lemvig/ |
| **Gladsaxe Fjernvarme** | Gladsaxe | E\|Forsyning | https://eforsyning.dk/gladsaxe/ |
| **Norfors Fjernvarme** | Hørsholm / Nordsjælland | E\|Forsyning | https://eforsyning.dk/norfors/ |
| **Hornslet Fjernvarme A.m.b.a.** | Hornslet | E\|Forsyning | https://eforsyning.dk/hornslet-fjernvarme/ |
| **Holme Lundshøj Fjernvarme amba** | Højbjerg | E\|Forsyning | https://eforsyning.dk/hl-fjernvarme-lundshoej/ |
| **Løsning Fjernvarme a.m.b.a.** | Løsning | E\|Forsyning | https://eforsyning.dk/losningfjernvarme/ |
| **Hadsten Varmeværk a.m.b.a.** | Hadsten | E\|Forsyning | https://eforsyning.dk/hadstenvarme/ |
| **Auning Varmeværk a.m.b.a.** | Auning | E\|Forsyning | https://eforsyning.dk/auningvarme/ |
| **Haderslev Fjernvarme** | Haderslev | E\|Forsyning | https://eforsyning.dk/haderslev-fjernvarme/ |
| **Skanderborg-Hørning Fjernvarme** | Skanderborg / Hørning | E\|Forsyning | https://eforsyning.dk/skanderborghorning/ |
| **Helsinge Fjernvarme a.m.b.a.** | Helsinge | E\|Forsyning | https://eforsyning.dk/helsingefjernvarme/ |
| **Præstø Fjernvarme a.m.b.a.** | Præstø | E\|Forsyning | https://eforsyning.dk/praestoe-fjernvarme/ |
| **Vrå Varmeværk a.m.b.a.** | Vrå | E\|Forsyning | https://eforsyning.dk/vraa-varmevaerk/ |
| **Varmega a.m.b.a.** | Vejen | E\|Forsyning | https://eforsyning.dk/varmega/ |
| **Vildbjerg Varme A/S** | Vildbjerg | E\|Forsyning | https://eforsyning.dk/vtvvarme/ |
| **SONFOR Varme** | Sønderborg | E\|Forsyning | https://eforsyning.dk/sonfor/ |
| **Mosede Fjernvarmeværk a.m.b.a.** | Greve | E\|Forsyning | https://eforsyning.dk/mosede/ |
| **Løkken Varmeværk A.m.b.a.** | Løkken | E\|Forsyning | https://eforsyning.dk/lokken/ |
| **Trustrup-Lyngby Varmeværk A.m.b.a.** | Trustrup | E\|Forsyning | https://eforsyning.dk/tlv-varme/ |
| **Skive Fjernvarme** | Skive | E\|Forsyning | https://eforsyning.dk/skivefjernvarme/ |
| **Kjellerup Fjernvarme** | Kjellerup | E\|Forsyning | https://eforsyning.dk/kjellerupfjernvarme-varme/ |
| **Svogerslev Fjernvarme A.m.b.a** | Svogerslev / Roskilde | E\|Forsyning | https://eforsyning.dk/svogerslevfjernvarme/ |
| **Vejle Fjernvarme** | Vejle | E\|Forsyning | https://www.vejlefjernvarme.dk/eforsyning/ |
| **Hinnerup Fjernvarme** | Hinnerup | E\|Forsyning | https://eforsyning.dk/hinnerupfjernvarme/ |
| **Løgten-Skødstrup Fjernvarmeværk A.m.b.a** | Løgten / Skødstrup | E\|Forsyning | https://eforsyning.dk/loegtenvarme/ |
| **Solrød Fjernvarme** | Solrød Strand | E\|Forsyning | https://eforsyning.dk/sfv-amba/ |
| **Ans Kraftvarmeværk** | Ans By | E\|Forsyning | https://eforsyning.dk/ans/ |
| **Genner, Hellevad og Hovslund Forenede Kraftvarmeværker a.m.b.a.** | Hellevad / Rødekro | E\|Forsyning | https://eforsyning.dk/ghh/ |
| **Stoholm Fjernvarme A.m.b.A.** | Stoholm | E\|Forsyning | https://eforsyning.dk/stoholmfjernvarme/ |
| **Skørping Varmeværk a.m.b.a.** | Skørping | E\|Forsyning | https://eforsyning.dk/skoerpingvarmevaerk/ |
| **Næstved Fjernvarme** | Næstved | E\|Forsyning | https://eforsyning.dk/naestvedfjernvarme/ |
| **Skårup Fjernvarme** | Skårup | E\|Forsyning | https://eforsyning.dk/skaarup-fjernvarme/ |
| **Thorsø Fjernvarmeværk a.m.b.a.** | Thorsø | E\|Forsyning | https://eforsyning.dk/thorsoefjernvarme/ |
| **Give Fjernvarme A.m.b.a.** | Give | E\|Forsyning | https://eforsyning.dk/give-fjernvarme/ |
| **Billund Varmeværk a.m.b.a.** | Billund | E\|Forsyning | https://eforsyning.dk/billundvarmevaerk/ |
| **Hjørring Varmeforsyning** | Hjørring | E\|Forsyning | https://eforsyning.dk/hjvarme/ |
| **Svendborg Fjernvarme** | Svendborg | E\|Forsyning | https://eforsyning.dk/svendborgfjernvarme/ |
| **Bramming Fjernvarme a.m.b.a.** | Bramming | E\|Forsyning | https://eforsyning.dk/brammingfjernvarme/ |

</details>

<details>
<summary>Øvrige 19 forudfyldte værker (🧪 afventer 1. live-test) + 300+ E|Forsyning-værker</summary>

Alle tilbagemeldinger på værker uden live-bekræftelse er meget velkomne — brug feedback-knappen på kortet eller opret et [GitHub-issue](https://github.com/DKAnord/fjernvarme-dk-ha/issues) (uden persondata):

* **KMD Easy Energy / Min Forsyning (0 afventende — alle 20 forudfyldte bekræftet):** *(samt Brugerdefineret URL for øvrige KMD-værker)*.
* **Verdo Selvbetjening (0 afventende — alle 2 forudfyldte bekræftet):** *(Randers og Herning er begge bekræftet live)*.
* **KMD EnergyKey / Webtools 3 (0 afventende — alle 1 forudfyldte bekræftet):** *(samt Brugerdefineret URL — `webtools-custom`)*
* **E\|Forsyning (17 forudfyldte + 300+ i søgeoversigt):** Egedal Fjernvarme A/S, Fredericia Fjernvarme, Køge Fjernvarme, Avedøre Fjernvarme, Assens Fjernvarme, Ringkøbing Fjernvarme, Hvide Sande Fjernvarme, Kibæk Varmeværk, Ansager Varmeværk, Dianalund Fjernvarme, Nykøbing Sjælland Varmeværk, Gentofte Fjernvarme, Rødovre Fjernvarme, Brøndby Fjernvarme, Tårnby Forsyning, Vordingborg Fjernvarme og Hobro Varmeværk. Derudover kan alle 300+ værker på `eforsyning.dk` vælges direkte via den indbyggede søgning eller portal-URL/slug.
* **Watts On (1):** Forsyning Helsingør *(Novafos er kun vand, og Hornbæk Fjernvarme er undtaget på Forsyning Helsingørs Watts On-løsning)*.
* **Forsyning Online / 365Portal (1 beta):** Guldborgsund Forsyning.

</details>

---

## 🔑 Opsætning & synkronisering pr. platform

### KMD Easy Energy / Min Forsyning (MitID)
1. Opret integrationen i Home Assistant, vælg dit KMD-værk og indtast evt. dit **MitID Bruger-ID** *(oprettelsen starter endnu ikke et login)*.
2. Tilføj **Dansk Fjernvarme: Dashboard** på dit dashboard og tryk **🚀 Gem & Start MitID-synkronisering**.
3. **Åbn straks MitID-appen på telefonen og lås den op** *(MitID danner først QR-/engangskoden i det øjeblik, appen åbnes)*.
4. Scan **QR-koden** fra computer/tablet, eller indtast den **4-cifrede engangskode**, hvis du godkender på samme telefon som MitID-appen.

> [!TIP]
> **Undgå `CAP008` og opsætning på samme telefon:** Åbn ikke værkets portal i en anden browser-fane samtidig med et MitID-login i Home Assistant. Godkender du fra *samme telefon* som MitID-appen, skal **Engangskoder** være aktiveret under **MitID-app → Menu (⚙️) → Godkend med QR- eller engangskoder** *(MitID har 24 timers sikkerhedskarantæne første gang det slås til)*. Har du aldrig været logget ind hos dit værk før, så log ind én gang i en almindelig browser først for at acceptere vilkår.

**Sådan synkroniserer KMD (session-baseret):** KMD udsteder kun en adgang, der gælder ca. 1 time, uden refresh token. Hvert tryk på **🔄 Synkroniser** er derfor ét MitID-login, der henter alle nye data (inkl. timehistorik og evt. afkøling/temperaturer fra `/api/cooling/getcoolinginfo`), opdaterer den lokale cache og straks kasserer adgangstokenet. Integrationen poller aldrig i baggrunden og laver ingen fejlagtige "log ind igen"-reparationer. Vil du mindes om det, viser kortet automatisk en rolig weekend-note lørdag/søndag, hvis der ikke er synkroniseret torsdag–lørdag *(kan slås fra under konfiguration)*.

---

### E\|Forsyning (`eforsyning.dk`)
* **Login uden MitID:** Vælg dit værk (eller **🔎 Søg blandt alle 300+ E|Forsyning-værker** / indsæt portal-URL eller slug som `horsens` — `forsyningid` hentes automatisk uden F12) og indtast **forbrugernummer** og **webpinkode** fra din varmeregning — eller din **e-mail** og **adgangskode**, hvis du har oprettet e-mail-login på `eforsyning.dk`.
* **Automatisk daglig synkronisering:** Henter nye aflæsninger automatisk ca. kl. 06:17 hver morgen *(kan ændres eller slås fra)* samt manuelt med **Synkroniser nu**.
* **Datadækning:** Leverer døgn- og månedstal (`kWh`, `m³`, returtemperatur og evt. `Forv_Retur` fra værket) samt **Beregnet varmeregnskab** (*restbeløb til fakturering* / forventet årsafregning vs. aconto, når værket understøtter det) — ikke timedata eller KMD-fakturabilag. Kortet viser kun de kort og grafer, der er data til. *(Døgntal dateres efter **forbrugsdagen** `FraDato` — dvs. 1 dag tidligere end portalens/CSV'ens aflæsningsdato `TilDato`, vist med `aflæst DD/MM` i tooltippen, så forbrug følger udetemperatur/graddage og Energy-døgnbuckets — mens måneds- og årstemperaturer bruger E|Forsynings serverberegnede `afMaanedsvis`-gennemsnit fra `ENG2`/`TV2`.)*

---

### KMD EnergyKey / Webtools 3 (`webtools`)
* **Login uden MitID:** Vælg dit Webtools-værk (f.eks. **Frederiksberg Forsyning** eller **Andet KMD EnergyKey / Webtools-værk** med portal-URL) og log ind med det **brugernavn** og den **adgangskode**, du bruger på selvbetjeningsportalen (`webtools.frb-forsyning.dk`). Har du flere fjernvarmemålere på kontoen, vælges måleren automatisk eller i næste trin.
* **Automatisk daglig synkronisering:** Henter nye data automatisk én gang i døgnet *(ca. kl. 06:17, kan ændres eller slås fra)* samt manuelt med **Synkroniser nu**. Bruger strikt TLS inkl. indbygget GoDaddy R1-cross-G2 mellemliggende certifikat.
* **Datadækning:** Leverer døgnforbrug (`month_by_days`), 24-timers profil (`day_by_hours`), ÅTD-forbrug vs. budget (`overviewDistrictHeating`) samt enten **afkøling (`ΔT`)** (`sensor.<værk>_cooling` + dedikeret KPI/graf, holdes adskilt fra returtemperatur) eller returtemperatur samt synlig `m³`-serie, når portalen eksponerer dem.

---

### Verdo Selvbetjening (`verdo`)
* **Valgfri loginmetode (MitID eller e-mail + adgangskode):** Vælg **Verdo Varme (Randers)** eller **Verdo Varme (Herning)** (`https://selvbetjening.verdo.dk/`). Du kan enten synkronisere sessionsbaseret med **MitID** (QR / engangskode direkte på kortet — uden gemt kodeord) eller med **e-mail + adgangskode** (understøtter automatisk daglig synkronisering samt valg af kontrakt ved flere varmeaftaler). Metoden kan skiftes under *Genkonfigurer*.
* **Datadækning:** Henter års-, måneds- og døgnforbrug (`kWh` og `m³`), 24-timers profil (op til 3 måneders historik) samt dedikeret **afkøling (`ΔT` i `°C`)** (`sensor.<værk>_cooling` + dedikeret KPI/graf mod 25 °C-minimumskravet, strengt adskilt fra returtemperatur). Har portalen ikke direkte energital, afledes `kWh` automatisk ud fra `m³ × ΔT × 1,163`.

---

### Watts On *(eksperimentel, uofficiel API)*

> [!WARNING]
> **Uofficiel app-API (ikke-kommerciel brug på eget ansvar):** Watts On har ingen dokumenteret offentlig API. Integrationen bruger appens egne endpoints og kan ophøre med at virke, hvis Watts ændrer grænsefladen.

1. Sørg for at din varmemåler først er tilføjet og aktiv i **Watts On-appen** (log ind i guiden med din **Watts On-e-mail og adgangskode** — ikke MitID eller værkets egen selvbetjening).
2. Tilføj **Dansk Fjernvarme** på en **computer** (ikke telefonen med Watts-appen), vælg dit Watts On-værk, **højreklik** på login-linket og vælg **Åbn link i ny fane**.
3. **Vigtigt — åbn F12 *før* du logger ind:** På den nye fane trykker du **F12** *(Mac: `Cmd + Option + I`; Safari: Udvikler → Webinspektør)* → fanen **Network / Netværk** → slå **Preserve log / Bevar log** til, og log derefter ind med din Watts On-konto. Til sidst forsøger browseren at åbne en `msauth://…`-adresse *(det fejler forventeligt i desktop-browsere)*.
4. Kopiér den **fulde** `msauth://`-adresse uden afkortning (`...` / `…`) og indsæt den i dialogen inden for ca. 10 minutter:
   * **Firefox:** Klik på linjen **`GET … NS_ERROR_UNKNOWN`** (eller sidste `302`-omdirigering) i **Netværk** → **Headers / Hoveder** → rul ned til **`location`** → **højreklik → Copy value / Kopiér værdi** *(brug **ikke** `Ctrl+C`/`Cmd+C`, da Firefox indsætter `...` midt i koden)*.
   * **Chrome / Edge:** Klik på sidste **`302`**-omdirigering i **Network** → **Headers → Response Headers** → **højreklik → Copy value** på `location` *(eller kopiér hele linjen `Failed to launch 'msauth://…'` fra **Console**, hvis den ikke er afkortet)*.
   * **Safari (Mac):** Under **Netværk** klik på sidste `302`-omdirigering → **Overskrifter / Headers** → kopiér hele `location`-værdien.
5. Integrationen gemmer kun et roterende refresh token, synkroniserer timedata (`En`, `Vol`, `TI`/`TO` samt `/utilisations`-temperaturer) **hver time** som standard *(kan indstilles til `1–24 t` eller slås fra)* og viser diskret besked på kortet, hvis login senere udløber.

<details>
<summary>Watts On fejlfinding: energienhed &amp; endpoint-skabelon</summary>

* Under integrationens indstillinger kan du ved behov vælge **energienhed** (`auto`, `kWh`, `MWh`, `GJ`), hvis dit værks måler rapporterer en afvigende faktor.
* Bruger et nyt/ikke-testet Watts On-værk en anden varme-sti, kan du angive en brugerdefineret **endpoint-skabelon**: stier der slutter på `/recent` får automatisk `?newerThan=`, mens andre stier får `?startDate=`.

</details>

---

## ⚡ Energy-dashboard, priser & udetemperatur

* **Home Assistant Energy-dashboard (HA 2027.1+ · Varme / Heat):** Home Assistant 2027.1 har nu en selvstændig **Varme (Heat)**-fane og understøttelse for **faste omkostninger**. Gå til **Indstillinger → Dashboards → Energi** og tilføj under **Varme (Heat)**:
  * **Forbrug:** den eksterne statistik **`kmd_easy_energy:energy_<entry_id>`** (`kWh`) *(lad feltet til *varmeeffekt / heat power* stå tomt)*.
  * **Samlede variable omkostninger:** vælg **Brug en entitet, der sporer de samlede omkostninger** (*Use an entity tracking the total costs*) og peg på **`kmd_easy_energy:cost_<entry_id>`** (`DKK`). Prisstatistikken beregnes time-for-time (eller døgn-for-døgn på E|Forsyning) ud fra dine variable takster — dvs. **ekskl. faste bidrag**, følger automatisk værkets takstskift (f.eks. 2026→2027 og `effective_from`-datoer) samt måneds-/dags-motivationstarif når returtemperatur kendes *(bruger du manuel kWh-pris i ⚙️, gælder din indtastede pris ensartet for hele historikken)*.
  * **Faste omkostninger (Fixed costs):** tilføj enten **`sensor.<værk>_monthly_fixed_fee`** (`DKK/month`, månedlig fordeling) eller **`sensor.<værk>_annual_fixed_fee`** (`DKK/year`, årlig engangspost 1. jan.) under **Faste omkostninger** for Varme *(husk at indtaste boligareal i ⚙️, hvis værket opkræver arealbidrag)*.
  * **Migrering & ældre HA (< 2027.1):** Har du tidligere brugt **Gas**-løsningen, tilbyder Home Assistant 2027.1 automatisk en *Reparation* til at flytte kilden + historik til **Varme (Heat)** *(på HA `< 2027.1` kan du fortsat tilføje `kmd_easy_energy:energy_<entry_id>`, `:volume_<entry_id>` og `:cost_<entry_id>` under **Gas**)*. Brug *ikke* måned-til-dato- eller års-sensorerne (`sensor.*_energy`, `sensor.*_overview` eller `sensor.*_year_cost`) i Energy-dashboardet.
* **Varmepriser, faste bidrag, aconto & afkølingskrav:** For **alle 104/104** værker er officielle 2026/2027-takster klar ud af boksen. Tryk **⚙️** på kortet (eller åbn *Konfigurer* på integrationen) for at tilpasse `kr./kWh`, boligareal (`m²`) til arealafgift, fast årsabonnement (`kr./år`), valgfri årlig **aconto** (`aconto_dkk_per_year` i `kr./år` til sammenligning med forventet årsudgift), fremløbstemperatur (`°C`) eller bonus-/gebyrgrænser. Sæt `0` for at falde tilbage på værkets standard (og på E|Forsyning bruges `Forv_Retur` samt *Beregnet varmeregnskab* automatisk, når værket sender dem).
* **Udetemperatur (lokal først):** Integrationen bruger døgnmiddel fra din egen Home Assistant-sensor (`device_class: temperature` + `state_class: measurement` via langtidsstatistik, minimum 18 timer pr. døgn) og kalder kun Open-Meteo for historiske/manglende dage uden sensordækning. Som standard bruges Home Assistants hjemmelokation (alternativt egen lokation eller værkets by); koordinater vises aldrig i UI.

---

## 🔌 Valgfrit add-on-kort: Samlet Forbrug (`custom:dansk-forbrug-card`)

**Dansk Fjernvarme** (`custom:kmd-easy-energy-card`) er altid integrationens hovedleverance og kræver intet andet. Vil du derudover have et samlet overblikskort over hjemmets forsyninger, følger det **100 % valgfrie** ekstra-kort **Dansk Fjernvarme: Samlet Forbrug (Valgfri add-on)** (`custom:dansk-forbrug-card`) med i **+ Tilføj kort** — med **0 YAML**, direkte WebSocket-opslag i Home Assistants Recorder og visuel editor.

<details>
<summary>Funktioner i det valgfrie Samlet Forbrug-kort (Fjernvarme + valgfri Strøm, Elbil &amp; Vand)</summary>

* **🔥 Fjernvarme (automatisk):** Finder selv din `Dansk Fjernvarme`-sensor på tværs af **KMD**, **E\|Forsyning**, **Verdo**, **Webtools** og **Watts On**, skjuler felter uden data og åbner hele `Dansk Fjernvarme`-dashboardet i en popup (hvis du ikke peger på et eget `heat_link`).
* **⚡ Strøm & 🚗 Elbil (valgfri):** Vælg din elmåler (`Eloverblik` m. datovisning + automatisk redning af nyeste dag eller live `P1`-måler), pris-sensor (`Strømligning`, `Energi Data Service`, `Nordpool` eller fast pris) samt evt. ladeboks til opdeling mellem **Hus** og **Elbil** — inkl. indbygget detalje-popup med timepriser, billigste 3-timers vindue, 30-dages graf og diskret `‹ Tilbage`-knap.
* **💧 Vand (valgfri):** Vælg din vandmåler (`Målerportal` m. automatisk `0 L/h` tætheds-badge eller enhver `m³`/`L`-sensor) og vandpris (`kr./m³`) med indbygget 30-dages liter-graf. Uden vandmåler skifter layoutet automatisk til 2 kolonner.

</details>

---

## 🧩 Entiteter & tjenester

Integrationen opretter kun de entiteter, som din valgte platform og måler faktisk understøtter (`capabilities` på overblikssensoren — ved Watts On tilføjes volumen og returtemperatur automatisk, når første synkronisering finder felterne).

<details>
<summary>Komplet oversigt over sensorer, binære sensorer, knapper og tjenester</summary>

**Sensorer & kontroller pr. værk:**
* `sensor.<værk>_overview` — ÅTD-forbrug (`kWh`) og komplette dashboard-attributter (`annual`, `monthly`, `daily`, `daily_m3`, `hourly`, `latest_reading`, `return_temp`, `cooling`, `weather`, `insights`, `forecast`, `billing`, `cost_estimate`, `benchmark`, `capabilities`)
* `sensor.<værk>_energy` — Aktuel måneds forbrug (`kWh`)
* `sensor.<værk>_volume` — Volumen (`m³`, cirkulerende fjernvarmevand)
* `sensor.<værk>_return_temperature` — Returtemperatur (`°C`)
* `sensor.<værk>_forward_temperature` — Fremløbstemperatur (`°C`, når måleren/portalen leverer fremløb)
* `sensor.<værk>_expected_return_temperature` — Forventet returtemperatur (`°C`, fra portal eller fremløbskurve)
* `sensor.<værk>_cooling` — Afkøling `ΔT` (`°C`, fra Verdo, Webtools, E|Forsyning eller KMD `fremløb − retur`)
* `sensor.<værk>_latest_day_energy` / `sensor.<værk>_latest_day_volume` — Seneste komplette døgns energi (`kWh`) og volumen (`m³`) med `measurement`-langtidsstatistik
* `sensor.<værk>_latest_day_expected_energy` / `sensor.<værk>_latest_day_expected_volume` — Portalens forventede energi (`kWh`) og volumen (`m³`) for seneste døgn *(oprettes kun når E\|Forsyning leverer positive forventede tal)*
* `sensor.<værk>_balance` — Saldo (`DKK`, når understøttet)
* `sensor.<værk>_settlement` — Restbeløb til fakturering (`DKK`, forventet årsafregning vs. aconto — negativt beløb = til gode)
* `sensor.<værk>_heating_degree_days_7d` — 7-dages graddage (`HDD17`)
* `sensor.<værk>_energy_price` / `sensor.<værk>_effective_energy_price` — Grundpris & effektiv varmepris (`DKK/kWh`)
* `sensor.<værk>_annual_fixed_fee` / `sensor.<værk>_monthly_fixed_fee` — Fast årsbidrag (`DKK/year`) & månedsbidrag (`DKK/month`) til HA 2027.1+ Energy **Faste omkostninger**
* `sensor.<værk>_latest_day_cost` / `sensor.<værk>_month_cost` / `sensor.<værk>_year_cost` — Estimerede udgifter (`DKK`, inkl. valgfrie faste bidrag)
* `sensor.<værk>_motivation_status` / `sensor.<værk>_motivation_adjustment` — Motivationstarif (`bonus` / `neutral` / `penalty` og `DKK/kWh`)
* `sensor.<værk>_kwh_per_hdd` — Vejrkorrigeret effektivitet (`kWh/HDD17`)
* `sensor.<værk>_normalized_annual_energy` / `sensor.<værk>_forecast_annual_energy` — Normalårskorrigeret forbrug & årsprognose (`kWh`)
* `sensor.<værk>_normtal_similar_properties` — *(kun E|Forsyning-værker med siden "Sammenlign forbrug")* Normtal: sidste års gennemsnitsforbrug pr. m² for lignende ejendomme i værkets område (`kWh/m²` eller `m³/m²`); attributter `year`, `realiseret_kwh_per_m2` / `realiseret_m3_per_m2` (eget forbrug pr. m², udeladt ved delår), `area_m2`, `insufficient_data` (normtal 0 = for lille datagrundlag)
* `sensor.<værk>_last_synced` — Tidspunkt for seneste synkronisering
* `binary_sensor.<værk>_motivation_penalty` — Slår til i gebyrzonen
* `binary_sensor.<værk>_abnormal_consumption` — Slår til ved unormalt højt døgnforbrug for årstiden/ugedagen
* `binary_sensor.<værk>_sync_reminder` — Blød weekend-påmindelse ved manglende KMD-sync
* `button.<værk>_sync` — Knap til synkronisering

**Tjenester (`services.yaml`):**
* `kmd_easy_energy.sync` — Synkroniser valgt værk *(virker også for ikke-admin vægtablets)*
* `kmd_easy_energy.start_mitid_sync` *(kun admin)* — Start MitID-sync inkl. evt. opdatering af MitID Bruger-ID eller push-tjeneste
* `kmd_easy_energy.configure_utility` *(kun admin)* — Opdater takster, boligareal, fremløbstemp, værk eller lokation
* `kmd_easy_energy.refresh` — Genberegn afledte tal og udgifter ud fra lokal cache (kontakter ikke værket)
* `kmd_easy_energy.update_token` *(kun admin)* — Avanceret: engangssync med manuelt bearer token
* `kmd_easy_energy.reset_setup` *(kun admin)* — Nulstil opsætningsguide på kortet

</details>

---

## 🔒 Privatliv & sikkerhed

- **Direkte kommunikation:** Home Assistant taler kun direkte med dit valgte varmeværk (KMD / NemLog-in / MitID, `eforsyning.dk`, Verdo Selvbetjening, Webtools 3 eller Watts On) samt Open-Meteo for manglende vejrdata.
- **Lokal lagring:** Forbrugsdata caches lokalt i `.storage/kmd_easy_energy.<entry_id>` (ikke i `/config/www/`). MitID Bruger-ID og evt. E|Forsyning-pinkode, Verdo-/Webtools-kodeord eller roterende Watts On refresh token opbevares krypteret i Home Assistants `.storage/core.config_entries` som almindelige integrationers adgangsdata.
- **Engangsadgang på KMD:** MitID access tokens gemmes aldrig på disk og kasseres straks efter synkronisering.
- **Ingen koder i historikken:** Live QR-frames og engangskoder sendes over integrationens eget websocket-abonnement (`kmd_easy_energy/mitid/subscribe`) og skrives **ikke** til sensorattributter eller Home Assistants recorder/event-bus *(hvis du tilvælger mobil-push af 4-cifret engangskode, logger HA tjenestekald i recorderen i kodens korte levetid)*.
- **Sikker support:** **Download diagnostics** redigerer automatisk tokens, MitID-ID, kunde-/måler-ID, GPS-koordinater, push-tjenester og adresser.

---

## 🇬🇧 English Summary

**Dansk Fjernvarme** (`kmd_easy_energy`) is a 100% local Home Assistant integration and plug-and-play Lovelace dashboard card (`custom:kmd-easy-energy-card`) supporting Danish district heating utilities across **KMD Easy Energy / Min Forsyning** (built-in Python MitID QR & 4-digit OTP — no external browser add-on), **E|Forsyning** (consumer no. + web PIN or e-mail + password, 300+ searchable utilities), **Verdo Selvbetjening** (MitID or e-mail + password, hourly/daily energy, volume & `ΔT` cooling for Randers & Herning), **KMD EnergyKey / Webtools 3** (username + password, e.g. Frederiksberg Forsyning), and **Watts On** *(experimental/unofficial browser-PKCE backend)*.

- **Quick setup:** Install via HACS / Home Assistant Marketplace, add the **Dansk Fjernvarme** integration, and place **Dansk Fjernvarme: Dashboard** (or the optional add-on card **Dansk Fjernvarme: Samlet Forbrug (Valgfri add-on)** `custom:dansk-forbrug-card` for combined heating + optional electricity, EV, and water) on any view. The card bundle is served directly at `/kmd_easy_energy/kmd-easy-energy-card.js?v=1.9.7` (managed automatically in storage mode; for YAML mode add it as a `module`, keeping in mind HA may cache legacy `/local/` resources for up to `31 days`).
- **Tariffs & zero blank cards:** **85 utilities** are confirmed live and **all 104** curated presets ship with official 2026/2027 tariffs (including dynamic supply-temperature cooling curves and optional fixed fees). Sections without underlying data are strictly hidden, with at most a compact dismissible hint (persisted per entry in `localStorage` or disabled via `hide_manual_hints`) suggesting optional manual fields like heat price, supply temperature, or heated area.
- **Energy dashboard & weather:** Ready for Home Assistant 2027.1+'s native **Heat** tab and **Fixed costs** — add external statistics `kmd_easy_energy:energy_<entry_id>` (`kWh`) and `kmd_easy_energy:cost_<entry_id>` (*Use an entity tracking the total costs*, variable heating cost excl. fixed fees) under **Heat**, plus `sensor.<utility>_monthly_fixed_fee` (`DKK/month`) or `sensor.<utility>_annual_fixed_fee` (`DKK/year`) under **Fixed costs** (on HA `< 2027.1`, keep using **Gas**; HA 2027.1 offers an automatic Repair to migrate history). Degree-day weather insights prefer your local HA temperature sensor's long-term statistics and only query Open-Meteo for missing days.
- **History & licensing:** Full release notes live in [`CHANGELOG.md`](CHANGELOG.md), and third-party open-source attributions live in [`NOTICE`](NOTICE).

---

## 🙏 Tak & Credits

En stor tak til de open-source-projekter og fællesskabstestere, der har gjort integrationen mulig:

- **[kpoppel/homeassistant-eforsyning](https://github.com/kpoppel/homeassistant-eforsyning)** *(Apache-2.0)* — Oprindelig E|Forsyning-integration; protokollen er genimplementeret asynkront i `api/eforsyning_client.py`.
- **[TheRealBatBro/Home-Assistant-Novafos-V2](https://github.com/TheRealBatBro/Home-Assistant-Novafos-V2)** *(MIT)* — Inspiration til Watts On B2C/PKCE-login og API-struktur i `api/wattson_client.py`.
- **[Hundter/MitID-BrowserClient](https://github.com/Hundter/MitID-BrowserClient)** *(MIT)* — MitID SRP-klient til lokalt MitID-login i Home Assistant.
- **Fællesskabstestere:** **[@dkvand](https://github.com/dkvand)** (Watts On / Aalborg Forsyning + kr.-estimat), **[@BenzDK](https://github.com/BenzDK)** (Energi Ikast), **[@tirolel](https://github.com/tirolel)** (Frederikshavn Forsyning), **[@Crallebab](https://github.com/Crallebab)** (Sorø Fjernvarme), **Jesper Madsen** (Middelfart Fjernvarme), **[@cokeman0](https://github.com/cokeman0)** (Hadsund & Kongerslev Fjernvarme), **[@PalleEngkjaer](https://github.com/PalleEngkjaer)** (Fjernvarme Fyn), **[@MichaelDepner](https://github.com/MichaelDepner)** (Hillerød Forsyning), **[@henningpetersen](https://github.com/henningpetersen)** (Hedensted Fjernvarme), **[@cctreeacdk](https://github.com/cctreeacdk)** (Grenaa Varmeværk), **[@CarstenLeonhardt](https://github.com/CarstenLeonhardt)** (Sønderborg Varme), **[@askov68](https://github.com/askov68)** (Vinderup Varmeværk), **[@Milfeldt](https://github.com/Milfeldt)** (Marstal Fjernvarme), **[@Hjeresen](https://github.com/Hjeresen)** (Vestforbrænding), **[@CarstenHoell](https://github.com/CarstenHoell)** (Silkeborg Forsyning), **[@TheHelzing](https://github.com/TheHelzing)** (Spjald Fjernvarme- og Vandværk), **[@Bluhme1](https://github.com/Bluhme1)** (Odder Forsyningsselskab I/S), **[@andreasjuhl2000](https://github.com/andreasjuhl2000)** (Hammel Fjernvarme a.m.b.a.), **[@tr4x1s](https://github.com/tr4x1s)** (Brønderslev Forsyning), **[@heki1972](https://github.com/heki1972)** (Greve Fjernvarme), **[@snoopylarsen-wq](https://github.com/snoopylarsen-wq)** & **[@Rimers](https://github.com/Rimers)** (Vestforsyning), **[@lassealfastsen](https://github.com/lassealfastsen)** (Aalestrup-Nørager Energi a.m.b.a.), **[@MadzDK](https://github.com/MadzDK)** (Viborg Varme), **[@GuezzDK](https://github.com/GuezzDK)** (Aabenraa Fjernvarme), **[@Larven1337](https://github.com/Larven1337)** & **[@FrankLeth](https://github.com/FrankLeth)** (Fjernvarme Horsens), **[@dezito](https://github.com/dezito)** (Thisted Varmeforsyning), **[@Kaldru](https://github.com/Kaldru)** (Haslev Fjernvarme A.m.b.a.), **[@Un1t7](https://github.com/Un1t7)** (Lemvig Varmeværk a.m.b.a.), **[@IvanSoenderholm](https://github.com/IvanSoenderholm)** (Gladsaxe Fjernvarme), **[@Christianokholmbonde](https://github.com/Christianokholmbonde)** (Norfors Fjernvarme), **[@simonruds-sandcraft](https://github.com/simonruds-sandcraft)** (Hornslet Fjernvarme A.m.b.a.), **[@sorentorp](https://github.com/sorentorp)** (Holme Lundshøj Fjernvarme amba), **[@Dalle75](https://github.com/Dalle75)** (Løsning Fjernvarme a.m.b.a.) **[@clausn78](https://github.com/clausn78)** (Hadsten Varmeværk a.m.b.a.), **[@tuxitheone](https://github.com/tuxitheone)** (Auning Varmeværk a.m.b.a.), **[@rw-johansen](https://github.com/rw-johansen)** (Nyborg Forsyning & Service), **[@hm0hr](https://github.com/hm0hr)** (Fors A/S (Roskilde)), **[@GGBMLC](https://github.com/GGBMLC)** (Helsinge Fjernvarme a.m.b.a.), **[@XeXeX41](https://github.com/XeXeX41)** (Halsnæs Forsyning), **[@blommetrae-spec](https://github.com/blommetrae-spec)** (Præstø Fjernvarme a.m.b.a.), **[@AndreasBu](https://github.com/AndreasBu)** (Vrå Varmeværk a.m.b.a.), **[@kristianvh](https://github.com/kristianvh)** (Envafors / SK Forsyning), **[@Sgadegaard](https://github.com/Sgadegaard)**, **[@Anders-k91](https://github.com/Anders-k91)** & **[@RKOvlesen](https://github.com/RKOvlesen)** (Galten Varmeværk), **[@jolesen92](https://github.com/jolesen92)** & **[@mm98](https://github.com/mm98)** (Varmega a.m.b.a. + PR #138), **[@maxiimusDK](https://github.com/maxiimusDK)** (Vildbjerg Varme A/S), **[@dabstar](https://github.com/dabstar)** (Frederiksberg Forsyning / Webtools 3), **[@Lundte](https://github.com/Lundte)** (E\|Forsyning normtal-benchmark, PR #104), **[@DevNullGamer](https://github.com/DevNullGamer)** (SONFOR Varme), **[@PerseusDK](https://github.com/PerseusDK)** (Mosede Fjernvarmeværk), **[@r6hcmc](https://github.com/r6hcmc)** (Løkken Varmeværk), **[@cm7raul7](https://github.com/cm7raul7)** (Trustrup-Lyngby Varmeværk), **[@jepperl](https://github.com/jepperl)** (Skive Fjernvarme), **[@tbundgaaard](https://github.com/tbundgaaard)** (Kjellerup Fjernvarme), **[@graenge](https://github.com/graenge)** (Lolland Forsyning), **[@dyrlund](https://github.com/dyrlund)** (Svogerslev Fjernvarme A.m.b.a), **[@riisgaard](https://github.com/riisgaard)** (Vejle Fjernvarme), **[@helgedk](https://github.com/helgedk)** (Kerteminde Forsyning), **[@ExcaliburDk](https://github.com/ExcaliburDk)** (Hinnerup Fjernvarme), **[@chpetersen](https://github.com/chpetersen)** (Løgten-Skødstrup Fjernvarmeværk A.m.b.a), **[@kraen](https://github.com/kraen)** & **[@Frozengato](https://github.com/Frozengato)** (Struer Energi), **[@Jermo66](https://github.com/Jermo66)** (Glostrup Forsyning), **[@fiing](https://github.com/fiing)** & **[@pcv14](https://github.com/pcv14)** (Verdo Varme Herning), **[@MerlinSmiles](https://github.com/MerlinSmiles)** (Solrød Fjernvarme + #124), **[@kim-nielsen](https://github.com/kim-nielsen)** (Verdo Varme Randers), **[@ThomasOlsson](https://github.com/ThomasOlsson)** (Verdo Herning delegeret login, #108), **[@fMads](https://github.com/fMads)** (Verdo Varme Herning MitID, #128), **[@kbubandt](https://github.com/kbubandt)** (Ans Kraftvarmeværk), **[@Jensen40](https://github.com/Jensen40)** (Ringsted Forsyning), **[@praun](https://github.com/praun)** (GHH Fjernvarme), **[@silasolausenolausen](https://github.com/silasolausenolausen)** (Stoholm Fjernvarme A.m.b.A.), **[@KristofferEriksenPrivate](https://github.com/KristofferEriksenPrivate)** (Næstved Fjernvarme), **[@WantedLange](https://github.com/WantedLange)** (Watts On / Aalborg Forsyning, PR #142), **[@ZenithDK](https://github.com/ZenithDK)** (Watts On Firefox `Copy value`-guide, PR #5), **[@Dude-666](https://github.com/Dude-666)** (Skårup Fjernvarme), **[@JanSkinnerup](https://github.com/JanSkinnerup)** (Thorsø Fjernvarmeværk a.m.b.a.), **[@cjojohnsen](https://github.com/cjojohnsen)** (Give Fjernvarme A.m.b.a.), **[@Kims2009](https://github.com/Kims2009)** (Billund Varmeværk a.m.b.a.), **[@kogfjn](https://github.com/kogfjn)** (Hjørring Varmeforsyning), **[@Mikkel-Mellerup](https://github.com/Mikkel-Mellerup)** (Forsyning Helsingør / Mit FH) og **Anders Præst** (Verdo Selvbetjening, #67).

Se [`NOTICE`](NOTICE) for fulde licens- og copyright-tekster og [`CHANGELOG.md`](CHANGELOG.md) for hele ændringshistorikken.
