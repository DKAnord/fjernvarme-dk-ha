/* KMD Easy Energy Card – Plug-and-Play District Heating Dashboard & Visual Editor
 * Supports any utility on easy-energy-plugin-api.kmd.dk (and legacy sensor.kredslob_varme).
 * Zero external dependencies, Shadow DOM, responsive, interactive tooltips, DA/EN i18n.
 */
(() => {
  const VER = "1.9.7";
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"];
  const DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  const isLeapYear = (y) => (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
  const daysInMonth = (mIdx, yr) => (mIdx === 1 && isLeapYear(yr) ? 29 : DAYS_IN_MONTH[mIdx] || 30);

  const identifyPeakHours = (kwh) => {
    const valid = (Array.isArray(kwh) ? kwh : []).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
    if (valid.length < 4) {
      return { peaks: new Set(), peakList: [], median: 0, maxVal: 0, maxIdx: 0, minPos: 0 };
    }
    const s = [...valid].sort((a, b) => a - b);
    const n = s.length;
    const mid = Math.floor(n / 2);
    const median = n % 2 === 1 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
    const q25 = s[Math.floor(n * 0.25)];
    const q75 = s[Math.floor(n * 0.75)];
    const iqr = q75 - q25;
    const absDev = s.map((v) => Math.abs(v - median)).sort((a, b) => a - b);
    const mad = n % 2 === 1 ? absDev[mid] : (absDev[mid - 1] + absDev[mid]) / 2;
    let sigma = Math.max(1.4826 * mad, iqr / 1.349);
    if (sigma === 0) {
      const mean = s.reduce((a, b) => a + b, 0) / n;
      sigma = Math.sqrt(s.reduce((a, v) => a + (v - mean) ** 2, 0) / n);
    }
    const maxVal = s[n - 1];
    const minPos = s[0];
    const maxIdx = kwh.indexOf(maxVal);
    if (maxVal <= 0 || (maxVal - median) < Math.max(0.05, median * 0.05)) {
      return { peaks: new Set(), peakList: [], median, maxVal, maxIdx, minPos };
    }
    const thresh = Math.max(
      median + Math.max(1.0 * sigma, median * 0.10),
      median + 0.55 * (maxVal - median)
    );
    let candidates = [];
    kwh.forEach((v, h) => {
      if (typeof v === "number" && Number.isFinite(v) && v >= thresh) {
        candidates.push([h, v]);
      }
    });
    if (candidates.length === 0 && maxVal >= median * 1.08) {
      kwh.forEach((v, h) => {
        if (typeof v === "number" && Number.isFinite(v) && v >= maxVal - 1e-6) {
          candidates.push([h, v]);
        }
      });
    }
    candidates.sort((a, b) => (b[1] - a[1]) || (a[0] - b[0]));
    const top = candidates.slice(0, 4);
    return {
      peaks: new Set(top.map((c) => c[0])),
      peakList: top.map((c) => c[0]).sort((a, b) => a - b),
      median,
      maxVal,
      maxIdx,
      minPos,
    };
  };

  const niceStep = (maxV, targetTicks = 4) => {
    if (maxV <= 0) return 1;
    const raw = maxV / targetTicks;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    if (norm <= 1) return mag;
    if (norm <= 2) return 2 * mag;
    if (norm <= 2.5) return 2.5 * mag;
    if (norm <= 5) return 5 * mag;
    return 10 * mag;
  };

  const UTILITIES = [
    { id: "kredslob", name: "Kredsløb", city: "Aarhus", url: "https://minvarme.kredslob.dk/", status: "confirmed" },
    { id: "galten-varmevaerk", name: "Galten Varmeværk", city: "Galten", url: "https://minvarme.kredslob.dk/", status: "confirmed" },
    { id: "energi-ikast", name: "Energi Ikast", city: "Ikast", url: "https://energi-ikast.dk/", status: "confirmed" },
    { id: "struer-energi", name: "Struer Energi", city: "Struer", url: "https://struerenergi.dk/selvbetjening/", status: "confirmed" },
    { id: "envafors", name: "Envafors / SK Forsyning", city: "Slagelse / Korsør", url: "https://www.envafors.dk/slagelse/selvbetjening/min-side", status: "confirmed" },
    { id: "frederikshavn-forsyning", name: "Frederikshavn Forsyning", city: "Frederikshavn", url: "https://www.forsyningen.dk/selvbetjening", status: "confirmed" },
    { id: "vestforsyning", name: "Vestforsyning", city: "Holstebro", url: "https://www.vestforsyning.dk/selvbetjening/", status: "confirmed" },
    { id: "beof", name: "Bornholms Energi & Forsyning", city: "Bornholm", url: "https://minforsyning.beof.dk/", status: "confirmed" },
    { id: "kalundborg-forsyning", name: "Kalundborg Forsyning", city: "Kalundborg", url: "https://kalfor.dk/selvbetjening/min-forsyning", status: "confirmed" },
    { id: "albertslund-forsyning", name: "Albertslund Forsyning", city: "Albertslund", url: "https://forsyning.albertslund.dk/selvbetjening", status: "confirmed" },
    { id: "frederiksberg-forsyning", name: "Frederiksberg Forsyning", city: "Frederiksberg", url: "https://webtools.frb-forsyning.dk/", status: "confirmed", backend: "webtools" },
    { id: "silkeborg-forsyning", name: "Silkeborg Forsyning", city: "Silkeborg", url: "https://www.silkeborgforsyning.dk/selvbetjening/", status: "confirmed" },
    { id: "bronderslev-forsyning", name: "Brønderslev Forsyning", city: "Brønderslev", url: "https://www.bronderslevforsyning.dk/", status: "confirmed" },
    { id: "lolland-forsyning", name: "Lolland Forsyning", city: "Nakskov / Lolland", url: "https://lollandforsyning.dk/kunde/varme/", status: "confirmed" },
    { id: "halsnaes-forsyning", name: "Halsnæs Forsyning", city: "Frederiksværk / Halsnæs", url: "https://hnf.dk/selvbetjening/", status: "confirmed" },
    { id: "kerteminde-forsyning", name: "Kerteminde Forsyning", city: "Kerteminde", url: "https://www.kertemindeforsyning.dk/minforsyning-forbrugsapp", status: "confirmed" },
    { id: "nyborg-forsyning", name: "Nyborg Forsyning & Service", city: "Nyborg", url: "https://minforsyning-2.kmd.dk/?plant=120&utility=0&plus=True", status: "confirmed" },
    { id: "fors-roskilde", name: "Fors A/S (Roskilde)", city: "Roskilde / Holbæk", url: "https://www.fors.dk/login/", status: "confirmed" },
    { id: "glostrup-forsyning", name: "Glostrup Forsyning", city: "Glostrup", url: "https://glostrupforsyning.dk/selvbetjening/min-forsyning", status: "confirmed" },
    { id: "ringsted-forsyning", name: "Ringsted Forsyning", city: "Ringsted", url: "https://ringstedforsyning.dk/min-forsyning", status: "confirmed" },
    { id: "forsyning-helsingor-kmd", name: "Forsyning Helsingør (Mit FH)", city: "Helsingør", url: "https://www.fh.dk/selvbetjening/mit-fh", status: "confirmed" },
    { id: "nykobing-sj", name: "Nykøbing Sjælland Varmeværk", city: "Odsherred", url: "https://eforsyning.dk/nsfv/", status: "pending_test", backend: "eforsyning" },
    { id: "forsyning-helsingor", name: "Forsyning Helsingør", city: "Helsingør", url: "https://www.fh.dk/watts", status: "pending_test", backend: "wattson" },
    { id: "soroe-fjernvarme", name: "Sorø Fjernvarme", city: "Sorø", url: "https://eforsyning.dk/soroe/", status: "confirmed", backend: "eforsyning" },
    { id: "middelfart-fjernvarme", name: "Middelfart Fjernvarme", city: "Middelfart", url: "https://eforsyning.dk/middelfartfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "hadsund-fjernvarme", name: "Hadsund Fjernvarme", city: "Hadsund", url: "https://eforsyning.dk/hadsundfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "hedensted-fjernvarme", name: "Hedensted Fjernvarme", city: "Hedensted", url: "https://eforsyning.dk/hedenstedfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "dronninglund-fjernvarme", name: "Dronninglund Fjernvarme", city: "Dronninglund", url: "https://eforsyning.dk/dronninglundfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "kongerslev-fjernvarme", name: "Kongerslev Fjernvarme", city: "Kongerslev", url: "https://eforsyning.dk/kongerslev/", status: "confirmed", backend: "eforsyning" },
    { id: "grenaa-varmevaerk", name: "Grenaa Varmeværk", city: "Grenaa", url: "https://eforsyning.dk/grenaa-varmevaerk/", status: "confirmed", backend: "eforsyning" },
    { id: "sonderborg-varme", name: "Sønderborg Varme", city: "Sønderborg", url: "https://www.sonderborg-varme.dk/eforsyning/", status: "confirmed", backend: "eforsyning" },
    { id: "vinderup-varmevaerk", name: "Vinderup Varmeværk", city: "Vinderup", url: "https://eforsyning.dk/vinderupvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "marstal-fjernvarme", name: "Marstal Fjernvarme", city: "Marstal", url: "https://www.solarmarstal.dk/eforsyning/", status: "confirmed", backend: "eforsyning" },
    { id: "vestforbraending", name: "Vestforbrænding", city: "Glostrup / Storkøbenhavn", url: "https://eforsyning.dk/vestfor/", status: "confirmed", backend: "eforsyning" },
    { id: "spjald-fjernvarme", name: "Spjald Fjernvarme- og Vandværk", city: "Spjald", url: "https://eforsyning.dk/spjaldvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "odder-forsyning", name: "Odder Forsyningsselskab I/S", city: "Odder", url: "https://eforsyning.dk/odderforsyningsselskab-varme/", status: "confirmed", backend: "eforsyning" },
    { id: "hammel-fjernvarme", name: "Hammel Fjernvarme a.m.b.a.", city: "Hammel", url: "https://eforsyning.dk/hammelfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "greve-fjernvarme", name: "Greve Fjernvarme", city: "Greve", url: "https://eforsyning.dk/grevefjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "viborg-varme", name: "Viborg Varme", city: "Viborg", url: "https://eforsyning.dk/viborg/", status: "confirmed", backend: "eforsyning" },
    { id: "aalestrup-norager-energi", name: "Aalestrup-Nørager Energi a.m.b.a.", city: "Aalestrup / Nørager", url: "https://eforsyning.dk/an-energi-varme/", status: "confirmed", backend: "eforsyning" },
    { id: "aabenraa-fjernvarme", name: "Aabenraa Fjernvarme", city: "Aabenraa", url: "https://eforsyning.dk/aabenraa-fjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "fjernvarme-horsens", name: "Fjernvarme Horsens", city: "Horsens", url: "https://eforsyning.dk/horsens/", status: "confirmed", backend: "eforsyning" },
    { id: "thisted-varmeforsyning", name: "Thisted Varmeforsyning", city: "Thisted", url: "https://eforsyning.dk/thisted-varmeforsyning/", status: "confirmed", backend: "eforsyning" },
    { id: "haslev-fjernvarme", name: "Haslev Fjernvarme A.m.b.a.", city: "Haslev", url: "https://eforsyning.dk/haslev-fjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "lemvig-varmevaerk", name: "Lemvig Varmeværk a.m.b.a.", city: "Lemvig", url: "https://eforsyning.dk/lemvig/", status: "confirmed", backend: "eforsyning" },
    { id: "gladsaxe-fjernvarme", name: "Gladsaxe Fjernvarme", city: "Gladsaxe", url: "https://eforsyning.dk/gladsaxe/", status: "confirmed", backend: "eforsyning" },
    { id: "norfors-fjernvarme", name: "Norfors Fjernvarme", city: "Hørsholm / Nordsjælland", url: "https://eforsyning.dk/norfors/", status: "confirmed", backend: "eforsyning" },
    { id: "hornslet-fjernvarme", name: "Hornslet Fjernvarme A.m.b.a.", city: "Hornslet", url: "https://eforsyning.dk/hornslet-fjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "holme-lundshoj-fjernvarme", name: "Holme Lundshøj Fjernvarme amba", city: "Højbjerg", url: "https://eforsyning.dk/hl-fjernvarme-lundshoej/", status: "confirmed", backend: "eforsyning" },
    { id: "losning-fjernvarme", name: "Løsning Fjernvarme a.m.b.a.", city: "Løsning", url: "https://eforsyning.dk/losningfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "hadsten-varmevaerk", name: "Hadsten Varmeværk a.m.b.a.", city: "Hadsten", url: "https://eforsyning.dk/hadstenvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "auning-varmevaerk", name: "Auning Varmeværk a.m.b.a.", city: "Auning", url: "https://eforsyning.dk/auningvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "haderslev-fjernvarme", name: "Haderslev Fjernvarme", city: "Haderslev", url: "https://eforsyning.dk/haderslev-fjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "skanderborg-horning-fjernvarme", name: "Skanderborg-Hørning Fjernvarme", city: "Skanderborg / Hørning", url: "https://eforsyning.dk/skanderborghorning/", status: "confirmed", backend: "eforsyning" },
    { id: "helsinge-fjernvarme", name: "Helsinge Fjernvarme a.m.b.a.", city: "Helsinge", url: "https://eforsyning.dk/helsingefjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "praestoe-fjernvarme", name: "Præstø Fjernvarme a.m.b.a.", city: "Præstø", url: "https://eforsyning.dk/praestoe-fjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "vraa-varmevaerk", name: "Vrå Varmeværk a.m.b.a.", city: "Vrå", url: "https://eforsyning.dk/vraa-varmevaerk/", status: "confirmed", backend: "eforsyning" },
    { id: "varmega", name: "Varmega a.m.b.a.", city: "Vejen", url: "https://eforsyning.dk/varmega/", status: "confirmed", backend: "eforsyning" },
    { id: "vildbjerg-varme", name: "Vildbjerg Varme A/S", city: "Vildbjerg", url: "https://eforsyning.dk/vtvvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "sonfor-varme", name: "SONFOR Varme", city: "Sønderborg", url: "https://eforsyning.dk/sonfor/", status: "confirmed", backend: "eforsyning" },
    { id: "mosede-fjernvarmevaerk", name: "Mosede Fjernvarmeværk a.m.b.a.", city: "Greve", url: "https://eforsyning.dk/mosede/", status: "confirmed", backend: "eforsyning" },
    { id: "lokken-varmevaerk", name: "Løkken Varmeværk A.m.b.a.", city: "Løkken", url: "https://eforsyning.dk/lokken/", status: "confirmed", backend: "eforsyning" },
    { id: "trustrup-lyngby-varmevaerk", name: "Trustrup-Lyngby Varmeværk A.m.b.a.", city: "Trustrup", url: "https://eforsyning.dk/tlv-varme/", status: "confirmed", backend: "eforsyning" },
    { id: "skive-fjernvarme", name: "Skive Fjernvarme", city: "Skive", url: "https://eforsyning.dk/skivefjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "kjellerup-fjernvarme", name: "Kjellerup Fjernvarme", city: "Kjellerup", url: "https://eforsyning.dk/kjellerupfjernvarme-varme/", status: "confirmed", backend: "eforsyning" },
    { id: "svogerslev-fjernvarme", name: "Svogerslev Fjernvarme A.m.b.a", city: "Svogerslev / Roskilde", url: "https://eforsyning.dk/svogerslevfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "vejle-fjernvarme", name: "Vejle Fjernvarme", city: "Vejle", url: "https://www.vejlefjernvarme.dk/eforsyning/", status: "confirmed", backend: "eforsyning" },
    { id: "hinnerup-fjernvarme", name: "Hinnerup Fjernvarme", city: "Hinnerup", url: "https://eforsyning.dk/hinnerupfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "logten-skodstrup-fjernvarmevaerk", name: "Løgten-Skødstrup Fjernvarmeværk A.m.b.a", city: "Løgten / Skødstrup", url: "https://eforsyning.dk/loegtenvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "solrod-fjernvarme", name: "Solrød Fjernvarme", city: "Solrød Strand", url: "https://eforsyning.dk/sfv-amba/", status: "confirmed", backend: "eforsyning" },
    { id: "ans-kraftvarmevaerk", name: "Ans Kraftvarmeværk", city: "Ans By", url: "https://eforsyning.dk/ans/", status: "confirmed", backend: "eforsyning" },
    { id: "ghh-fjernvarme", name: "Genner, Hellevad og Hovslund Forenede Kraftvarmeværker a.m.b.a.", city: "Hellevad / Rødekro", url: "https://eforsyning.dk/ghh/", status: "confirmed", backend: "eforsyning" },
    { id: "stoholm-fjernvarme", name: "Stoholm Fjernvarme A.m.b.A.", city: "Stoholm", url: "https://eforsyning.dk/stoholmfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "skorping-varmevaerk", name: "Skørping Varmeværk a.m.b.a.", city: "Skørping", url: "https://eforsyning.dk/skoerpingvarmevaerk/", status: "confirmed", backend: "eforsyning" },
    { id: "naestved-fjernvarme", name: "Næstved Fjernvarme", city: "Næstved", url: "https://eforsyning.dk/naestvedfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "skaarup-fjernvarme", name: "Skårup Fjernvarme", city: "Skårup", url: "https://eforsyning.dk/skaarup-fjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "thorsoe-fjernvarmevaerk", name: "Thorsø Fjernvarmeværk a.m.b.a.", city: "Thorsø", url: "https://eforsyning.dk/thorsoefjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "give-fjernvarme", name: "Give Fjernvarme A.m.b.a.", city: "Give", url: "https://eforsyning.dk/give-fjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "billund-varmevaerk", name: "Billund Varmeværk a.m.b.a.", city: "Billund", url: "https://eforsyning.dk/billundvarmevaerk/", status: "confirmed", backend: "eforsyning" },
    { id: "hjorring-varmeforsyning", name: "Hjørring Varmeforsyning", city: "Hjørring", url: "https://eforsyning.dk/hjvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "svendborg-fjernvarme", name: "Svendborg Fjernvarme", city: "Svendborg", url: "https://eforsyning.dk/svendborgfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "bramming-fjernvarme", name: "Bramming Fjernvarme a.m.b.a.", city: "Bramming", url: "https://eforsyning.dk/brammingfjernvarme/", status: "confirmed", backend: "eforsyning" },
    { id: "egedal-fjernvarme", name: "Egedal Fjernvarme A/S", city: "Ølstykke / Stenløse", url: "https://www.egedalfjernvarme.dk/eforsyning/", status: "pending_test", backend: "eforsyning" },
    { id: "fredericia-fjernvarme", name: "Fredericia Fjernvarme", city: "Fredericia", url: "https://eforsyning.dk/fredericiafjernvarme/", status: "pending_test", backend: "eforsyning" },
    { id: "koge-fjernvarme", name: "Køge Fjernvarme", city: "Køge", url: "https://eforsyning.dk/koege/", status: "pending_test", backend: "eforsyning" },
    { id: "avedore-fjernvarme", name: "Avedøre Fjernvarme", city: "Hvidovre", url: "https://eforsyning.dk/avedore/", status: "pending_test", backend: "eforsyning" },
    { id: "assens-fjernvarme", name: "Assens Fjernvarme", city: "Assens", url: "https://eforsyning.dk/assensfjernvarme/", status: "pending_test", backend: "eforsyning" },
    { id: "ringkobing-fjernvarme", name: "Ringkøbing Fjernvarme", city: "Ringkøbing", url: "https://eforsyning.dk/rfv/", status: "pending_test", backend: "eforsyning" },
    { id: "hvide-sande-fjernvarme", name: "Hvide Sande Fjernvarme", city: "Hvide Sande", url: "https://eforsyning.dk/hsfv/", status: "pending_test", backend: "eforsyning" },
    { id: "kibaek-varmevaerk", name: "Kibæk Varmeværk", city: "Kibæk", url: "https://eforsyning.dk/kibaek/", status: "pending_test", backend: "eforsyning" },
    { id: "ansager-varmevaerk", name: "Ansager Varmeværk", city: "Ansager", url: "https://eforsyning.dk/ansager/", status: "pending_test", backend: "eforsyning" },
    { id: "dianalund-fjernvarme", name: "Dianalund Fjernvarme", city: "Dianalund", url: "https://eforsyning.dk/dianalund/", status: "pending_test", backend: "eforsyning" },
    { id: "gentofte-fjernvarme", name: "Gentofte Fjernvarme", city: "Gentofte", url: "https://eforsyning.dk/gentofte/", status: "pending_test", backend: "eforsyning" },
    { id: "rodovre-fjernvarme", name: "Rødovre Fjernvarme", city: "Rødovre", url: "https://eforsyning.dk/rodovrefjernvarme/", status: "pending_test", backend: "eforsyning" },
    { id: "brondby-fjernvarme", name: "Brøndby Fjernvarme", city: "Brøndby", url: "https://eforsyning.dk/brondbyfjernvarme/", status: "pending_test", backend: "eforsyning" },
    { id: "taarnby-forsyning", name: "Tårnby Forsyning", city: "Tårnby / Amager", url: "https://eforsyning.dk/taarnby/", status: "pending_test", backend: "eforsyning" },
    { id: "vordingborg-fjernvarme", name: "Vordingborg Fjernvarme", city: "Vordingborg", url: "https://eforsyning.dk/vordingborgvarme/", status: "pending_test", backend: "eforsyning" },
    { id: "hobro-varmevaerk", name: "Hobro Varmeværk", city: "Hobro", url: "https://eforsyning.dk/hobrovarme/", status: "pending_test", backend: "eforsyning" },
    { id: "aalborg-forsyning", name: "Aalborg Forsyning", city: "Aalborg", url: "https://aalborgforsyning.dk/services/forbrug/watts-on/", status: "confirmed", backend: "wattson" },
    { id: "fjernvarme-fyn", name: "Fjernvarme Fyn", city: "Odense / Fyn", url: "https://www.fjernvarmefyn.dk/spar-paa-energien/overblik/watts-on-app/", status: "confirmed", backend: "wattson" },
    { id: "hillerod-forsyning", name: "Hillerød Forsyning", city: "Hillerød", url: "https://hfors.dk/selvbetjening/se-forbrug-regninger/watts-on-din-forbrugsapp-til-vand-varme", status: "confirmed", backend: "wattson" },
    { id: "verdo-randers", name: "Verdo Varme (Randers)", city: "Randers", url: "https://selvbetjening.verdo.dk/", status: "confirmed", backend: "verdo" },
    { id: "verdo-herning", name: "Verdo Varme (Herning)", city: "Herning", url: "https://selvbetjening.verdo.dk/", status: "confirmed", backend: "verdo" },
    { id: "guldborgsund-forsyning", name: "Guldborgsund Forsyning", city: "Nykøbing F / Guldborgsund", url: "https://forsyningonline.dk/guldborgsund/login", status: "pending_test", backend: "forsyningonline" },
  ];

  const I18N = {
    da: {
      confirmed: "✅ Bekræftet",
      pending: "🧪 Afventer 1. test",
      confirmed_grp: "✅ Bekræftet (Confirmed Working)",
      pending_grp: "🧪 Afventer første test (Pending Initial Test)",
      login_btn: "🔑 Log ind på værk ↗",
      sync_btn: "🔄 Synkroniser",
      last_sync: "Sidst synkroniseret",
      never_synced: "Ikke synkroniseret endnu",
      kpi_ytd: "🔥 Forbrug",
      kpi_ret: "🌡️ Returtemperatur",
      kpi_cool: "❄️ Afkøling",
      kpi_fc: "📉 Prognose",
      kpi_bill: "💳 Regninger",
      kpi_stl: "⚖️ Restbeløb vs. aconto",
      outdoor: "Ude",
      avg_day: "kWh/dag",
      tip_hint: "Tryk eller hold musen over en søjle/prik for tal",
      no_daily: "Ingen daglige data endnu",
    },
    en: {
      confirmed: "✅ Confirmed",
      pending: "🧪 Pending test",
      confirmed_grp: "✅ Confirmed Working",
      pending_grp: "🧪 Pending Initial Test",
      login_btn: "🔑 Utility Login ↗",
      sync_btn: "🔄 Sync",
      last_sync: "Last synced",
      never_synced: "Not synced yet",
      kpi_ytd: "🔥 Consumption",
      kpi_ret: "🌡️ Return temp",
      kpi_cool: "❄️ Cooling",
      kpi_fc: "📉 Forecast",
      kpi_bill: "💳 Billing",
      kpi_stl: "⚖️ Balance vs. aconto",
      outdoor: "Outdoor",
      avg_day: "kWh/day",
      tip_hint: "Tap or hover a bar/point for details",
      no_daily: "No daily data yet",
    },
  };

  // Outdoor temperature source line (integration attribute temp_source /
  // outdoor_temp; location kind only, never coordinates). "" = nothing to show.
  const fmtIsoDay = (iso) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    return m ? `${Number(m[3])}. ${(MONTHS[Number(m[2]) - 1] || "").toLowerCase()} ${m[1]}` : "";
  };
  const outdoorTempText = (a, lang) => {
    const ot = (a && typeof a.outdoor_temp === "object" && a.outdoor_temp) || {};
    const src = (a && a.temp_source) || ot.source || "";
    if (!src) return "";
    const en = lang === "en";
    const sensor = ot.sensor_name || ot.entity_id || (en ? "HA sensor" : "HA-sensor");
    const loc = ot.open_meteo_location || ot.configured_location || "";
    const meteo = {
      home: en ? "Open-Meteo (HA home location)" : "Open-Meteo (HA-hjemmelokation)",
      utility: en ? "Open-Meteo (utility location)" : "Open-Meteo (værkets placering)",
      custom: en ? "Open-Meteo (custom location)" : "Open-Meteo (egen placering)",
    };
    const meteoBySrc = { open_meteo_home: meteo.home, open_meteo_utility: meteo.utility, open_meteo_custom: meteo.custom, open_meteo: "Open-Meteo" };
    const lbl = en ? "Outdoor temp" : "Udetemp";
    let txt;
    if (src === "ha_sensor") txt = `${lbl}: ${sensor}`;
    else if (src === "mixed") {
      const since = fmtIsoDay(ot.sensor_since);
      const before = meteo[loc] || "Open-Meteo";
      txt = en
        ? `${lbl}: ${sensor}${since ? ` from ${since}` : ""}; days without sensor statistics: ${before}`
        : `${lbl}: ${sensor}${since ? ` fra ${since}` : ""}; dage uden sensorstatistik: ${before}`;
    } else txt = `${lbl}: ${meteoBySrc[src] || "Open-Meteo"}`;
    if (src !== "ha_sensor" && src !== "mixed" && ot.entity_id && ot.sensor_status && ot.sensor_status !== "ok") {
      txt += en ? ` · ${sensor} has no long-term statistics yet` : ` · ${sensor} har endnu ingen langtidsstatistik`;
    }
    if (ot.pending) txt += en ? " · updates at next sync" : " · opdateres ved næste synkronisering";
    return txt;
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const _fmtInt = (n, lang = "da") => Number.isFinite(n)
    ? Math.round(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, lang === "en" ? "," : ".")
    : "–";
  const _fmtDec = (n, d = 1, lang = "da") => {
    if (!Number.isFinite(n)) return "–";
    const s = n.toFixed(d);
    return lang === "en" ? s : s.replace(".", ",");
  };
  const fmtInt = (n, lang = "da") => _fmtInt(n, lang);
  const fmtDec = (n, d = 1, lang = "da") => _fmtDec(n, d, lang);
  const escRegex = (s) => String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const pickYearMap = (obj, prefix, curYr) => {
    const curKey = `${prefix}${curYr}`;
    if (obj && obj[curKey] && typeof obj[curKey] === "object" && Object.keys(obj[curKey]).length > 0) {
      return { year: curYr, map: obj[curKey] };
    }
    if (!obj || typeof obj !== "object") return { year: curYr, map: {} };
    const re = new RegExp(`^${escRegex(prefix)}(\\d{4})$`);
    const yrs = Object.keys(obj)
      .map((k) => { const m = re.exec(k); return m ? Number(m[1]) : NaN; })
      .filter((y) => Number.isFinite(y) && obj[`${prefix}${y}`] && typeof obj[`${prefix}${y}`] === "object" && Object.keys(obj[`${prefix}${y}`]).length > 0)
      .sort((a, b) => b - a);
    if (yrs.length) return { year: yrs[0], map: obj[`${prefix}${yrs[0]}`] };
    return { year: curYr, map: {} };
  };
  const pickYearVal = (obj, curYr, prefix = "", suffix = "") => {
    if (!obj || typeof obj !== "object") return { year: curYr, value: undefined };
    const curKey = `${prefix}${curYr}${suffix}`;
    if (obj[curKey] !== undefined && obj[curKey] !== null) {
      return { year: curYr, value: obj[curKey] };
    }
    const re = new RegExp(`^${escRegex(prefix)}(\\d{4})${escRegex(suffix)}$`);
    const yrs = Object.keys(obj)
      .map((k) => { const m = re.exec(k); return m ? Number(m[1]) : NaN; })
      .filter((y) => Number.isFinite(y) && obj[`${prefix}${y}${suffix}`] !== undefined && obj[`${prefix}${y}${suffix}`] !== null)
      .sort((a, b) => b - a);
    if (yrs.length) return { year: yrs[0], value: obj[`${prefix}${yrs[0]}${suffix}`] };
    return { year: curYr, value: undefined };
  };
  const pickDisplayYear = (curYr, ann, mon, rt, coolObj, bl) => {
    const curS = String(curYr);
    if (
      (ann && ann[curS] !== undefined && ann[curS] !== null) ||
      (mon && mon[curS] && typeof mon[curS] === "object" && Object.keys(mon[curS]).length > 0)
    ) {
      return curYr;
    }
    const candidates = [];
    const pushYrs = (obj, prefix = "", suffix = "") => {
      if (!obj || typeof obj !== "object") return;
      const re = new RegExp(`^${escRegex(prefix)}(\\d{4})${escRegex(suffix)}$`);
      Object.keys(obj).forEach((k) => {
        const m = re.exec(k);
        if (!m) return;
        const val = obj[k];
        if (val === undefined || val === null) return;
        if (typeof val === "object" && Object.keys(val).length === 0) return;
        const y = Number(m[1]);
        if (Number.isFinite(y)) candidates.push(y);
      });
    };
    pushYrs(ann);
    pushYrs(mon);
    pushYrs(rt?.annual);
    pushYrs(rt, "monthly_");
    pushYrs(coolObj?.annual);
    pushYrs(coolObj, "monthly_");
    pushYrs(bl, "total_", "_kr");
    if (!candidates.length) return curYr;
    candidates.sort((a, b) => b - a);
    return candidates[0];
  };

  class KmdEasyEnergyCard extends HTMLElement {
    setConfig(config) {
      const prevEntity = this._config?.entity || null;
      const nextEntity = config?.entity || null;
      this._config = {
        language: "da",
        show_sync_bar: true,
        layout: "full",
        ...config,
      };
      this._resolvedEntityId = null;
      this._lastSig = null;
      if (prevEntity !== nextEntity) {
        this._unsubscribeMitid();
      }
      this._setupOpen = false;
      this._selectedUtilId = null;
      this._pendingSetupFocus = null;
      this._setupReturnFocusId = null;
      this._syncSetupEscListener(false);
      [
        "_wizPortalUrl", "_wizLocation", "_wizBonus", "_wizPenalty", "_wizForward", "_wizDisableMotiv",
        "_wizPrice", "_wizMotivPct", "_wizFixedM2", "_wizAreaM2", "_wizFixedYear",
        "_wizAcontoYear", "_wizEfPrice", "_wizEfBonus", "_wizEfPenalty", "_wizEfMotivPct", "_wizEfDisableMotiv",
        "_wizEfForward", "_wizEfFixedM2", "_wizEfAreaM2", "_wizEfFixedYear", "_wizEfAcontoYear",
        "_wizNotify", "_wizNotifyCustom", "_wizMitidUser",
      ].forEach((k) => { this[k] = undefined; });
      if (this._qrTimer) { clearInterval(this._qrTimer); this._qrTimer = null; }
      this._mitidQr = "";
      this._mitidQrFrames = [];
      this._mitidQrIdx = 0;
      this._mitidOtp = "";
      this._mitidErr = "";
      this._startingSync = false;
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      if (typeof this.setAttribute === "function") this.setAttribute("data-kmd-card-version", VER);
      if (prevEntity !== nextEntity && this._hass && this.isConnected !== false) {
        this._subscribeMitid(this._hass);
      }
      this._render();
    }

    _resolveEntity() {
      const states = this._hass?.states || {};
      if (this._config?.entity) {
        this._resolvedEntityId = null;
        return states[this._config.entity] || null;
      }
      if (this._resolvedEntityId && states[this._resolvedEntityId]) return states[this._resolvedEntityId];
      this._resolvedEntityId = null;
      const all = Object.values(states);
      const isOverview = (s) =>
        typeof s?.entity_id === "string" &&
        s.entity_id.startsWith("sensor.") &&
        Boolean(
          s.attributes?.utility_id ||
          (s.attributes?.portal_url && (s.attributes?.daily || s.attributes?.monthly || s.attributes?.cost_estimate || s.attributes?.backend))
        );
      const overview =
        all.find((s) => isOverview(s) && (s.entity_id.endsWith("_overview") || s.entity_id.endsWith("_overblik"))) ||
        all.find(isOverview) ||
        states["sensor.kredslob_varme"] ||
        null;
      if (overview) {
        this._resolvedEntityId = overview.entity_id;
        return overview;
      }
      return null;
    }

    _setTimeout(fn, ms) {
      if (!this._pendingTimers) this._pendingTimers = new Set();
      const id = setTimeout(() => {
        if (this._pendingTimers) this._pendingTimers.delete(id);
        fn();
      }, ms);
      this._pendingTimers.add(id);
      return id;
    }

    _clearPendingTimers() {
      if (!this._pendingTimers) return;
      this._pendingTimers.forEach((id) => clearTimeout(id));
      this._pendingTimers.clear();
    }

    async _callAdminCommand(cmd, payload) {
      if (!this._hass) return;
      const wsType = `kmd_easy_energy/${cmd}`;
      if (payload?.entry_id && typeof this._hass.callWS === "function") {
        try {
          await this._hass.callWS({ type: wsType, ...payload });
          return;
        } catch (err) {
          if (err?.code !== "unknown_command") throw err;
        }
        if (this.isConnected === false) return;
      }
      if (typeof this._hass?.callService === "function") {
        await this._hass.callService("kmd_easy_energy", cmd, payload);
      }
    }

    _openMoreInfo(entityId) {
      if (!entityId || typeof this.dispatchEvent !== "function" || typeof CustomEvent !== "function") return;
      this.dispatchEvent(new CustomEvent("hass-more-info", {
        bubbles: true,
        composed: true,
        detail: { entityId },
      }));
    }

    _findRelatedEntity(st, suffixes) {
      if (!st?.entity_id) return "";
      const states = this._hass?.states || {};
      const base = st.entity_id.replace(/_(overview|overblik|varme)$/, "");
      for (const suf of suffixes) {
        const cand = `${base}_${suf}`;
        if (states[cand]) return cand;
      }
      return st.entity_id;
    }

    _syncSetupEscListener(active) {
      if (typeof window === "undefined") return;
      if (active) {
        if (!this._onSetupEscKey && typeof window.addEventListener === "function") {
          this._onSetupEscKey = (ev) => {
            if (ev?.key === "Escape" && this._setupOpen) {
              ev.preventDefault?.();
              this._setupOpen = false;
              this._pendingSetupFocus = "return";
              this._syncSetupEscListener(false);
              this._render();
            }
          };
          window.addEventListener("keydown", this._onSetupEscKey);
        }
      } else if (this._onSetupEscKey && typeof window.removeEventListener === "function") {
        window.removeEventListener("keydown", this._onSetupEscKey);
        this._onSetupEscKey = null;
      }
    }

    _unsubscribeMitid() {
      this._mitidSubSeq = (this._mitidSubSeq || 0) + 1;
      const unsub = this._unsubMitid;
      this._unsubMitid = null;
      this._mitidSubEntryId = undefined;
      if (typeof unsub === "function") unsub();
      else if (unsub && typeof unsub.then === "function") unsub.then((fn) => fn && fn()).catch(() => {});
    }

    // Live MitID challenge (4-digit OTP or both animated QR frames) via the
    // integration's own websocket subscription "kmd_easy_energy/mitid/subscribe".
    // Works for non-admin users (wall tablets) and never touches the event bus /
    // recorder. The bus event kmd_easy_energy_mitid_challenge only carries status.
    _subscribeMitid(hass) {
      if (this.isConnected === false || !hass?.connection?.subscribeMessage) return;
      const st = this._resolveEntity();
      const targetEntryId = st?.attributes?.entry_id ? String(st.attributes.entry_id).trim() : "";
      if (!targetEntryId) return;
      if (this._unsubMitid) {
        if (this._mitidSubEntryId === targetEntryId) return;
        this._unsubscribeMitid();
      }
      const seq = (this._mitidSubSeq = (this._mitidSubSeq || 0) + 1);
      const onMsg = (d) => {
        if (this.isConnected === false || this._mitidSubSeq !== seq) return;
        d = d || {};
        const curSt = this._resolveEntity();
        const entryId = curSt?.attributes?.entry_id;
        const utilId = curSt?.attributes?.utility_id || this._config?.utility_id;
        if (d.entry_id && entryId && d.entry_id !== entryId) return;
        if (!d.entry_id && d.utility_id && utilId && d.utility_id !== utilId) return;
        const frames = Array.isArray(d.qr_frames) ? d.qr_frames.filter(Boolean) : [];
        const existingImg = this.shadowRoot && this.shadowRoot.getElementById("mitidQrImg");
        if (existingImg && !d.otp_code && frames.length > 0) {
          // Rotate QR frames in place without rebuilding the Shadow DOM or
          // desynchronizing the 1-second frame alternation timer.
          this._mitidOtp = "";
          this._mitidQrFrames = frames;
          this._mitidQr = frames[0];
          this._mitidQrIdx = 0;
          this._prewarmQr(frames);
          existingImg.src = this._qrDataUrl(frames[0]);
          if (this._qrTimer) { clearInterval(this._qrTimer); this._qrTimer = null; }
          this._syncQrAnimation();
          return;
        }
        if (this._qrTimer) { clearInterval(this._qrTimer); this._qrTimer = null; }
        this._mitidOtp = d.otp_code || "";
        this._mitidQrFrames = frames;
        this._mitidQr = frames[0] || "";
        this._mitidQrIdx = 0;
        if (frames.length > 0) this._prewarmQr(frames);
        this._lastSig = null;
        this._render();
        this._syncQrAnimation();
      };
      const subPayload = { type: "kmd_easy_energy/mitid/subscribe", entry_id: targetEntryId };
      this._mitidSubEntryId = targetEntryId;
      const p = hass.connection.subscribeMessage(onMsg, subPayload);
      if (this.isConnected === false || this._mitidSubSeq !== seq) {
        if (typeof p === "function") p();
        else if (p && typeof p.then === "function") p.then((fn) => fn && fn()).catch(() => {});
        return;
      }
      this._unsubMitid = p;
      if (p && typeof p.catch === "function") {
        p.catch((err) => {
          console.warn("kmd-easy-energy-card: MitID live subscription failed", err);
          if (this._mitidSubSeq === seq) {
            this._unsubMitid = null;
            this._mitidSubEntryId = undefined;
          }
        });
      }
    }

    // MitID's QR is animated: two frames (each half of the channel binding) that
    // the MitID app must both see. Alternate them every second by swapping only
    // the <img> src, so the card is not re-rendered on every frame.
    _syncQrAnimation() {
      const frames = this._mitidQrFrames || [];
      if (this.isConnected === false || frames.length < 2) {
        if (this._qrTimer) { clearInterval(this._qrTimer); this._qrTimer = null; }
        return;
      }
      if (this._qrTimer) return;
      this._qrTimer = setInterval(() => {
        if (this.isConnected === false) {
          clearInterval(this._qrTimer);
          this._qrTimer = null;
          return;
        }
        const fr = this._mitidQrFrames || [];
        if (fr.length < 2) { clearInterval(this._qrTimer); this._qrTimer = null; return; }
        this._mitidQrIdx = ((this._mitidQrIdx || 0) + 1) % fr.length;
        const img = this.shadowRoot && this.shadowRoot.getElementById("mitidQrImg");
        if (img) img.src = this._qrDataUrl(fr[this._mitidQrIdx]);
      }, 1000);
    }

    _qrDataUrl(svg) {
      return `data:image/svg+xml;utf8,${encodeURIComponent(svg || "")}`;
    }

    _prewarmQr(frames) {
      if (typeof Image !== "function" || !Array.isArray(frames)) return;
      this._qrPrewarm = frames.map((f) => {
        const im = new Image();
        im.src = this._qrDataUrl(f);
        return im;
      });
    }

    _isDesktopWide() {
      return (this.clientWidth || (typeof window !== "undefined" && window.innerWidth) || 1280) >= 768;
    }

    connectedCallback() {
      if (this.isConnected !== false) {
        if (this._hass) this._subscribeMitid(this._hass);
        if ((this._mitidQrFrames || []).length >= 2) this._syncQrAnimation();
        if (this._setupOpen) this._syncSetupEscListener(true);
      }
      const checkWidth = () => {
        const wide = this._isDesktopWide();
        if (this._lastDesktopWide !== undefined && wide !== this._lastDesktopWide) {
          this._render();
        }
      };
      if (typeof ResizeObserver === "function" && !this._ro) {
        this._ro = new ResizeObserver(checkWidth);
        this._ro.observe(this);
      } else if (typeof window !== "undefined" && typeof window.addEventListener === "function" && !this._onResize) {
        this._onResize = checkWidth;
        window.addEventListener("resize", this._onResize);
      }
    }

    disconnectedCallback() {
      this._unsubscribeMitid();
      this._syncSetupEscListener(false);
      if (this._qrTimer) { clearInterval(this._qrTimer); this._qrTimer = null; }
      this._clearPendingTimers();
      if (this._ro) { this._ro.disconnect(); this._ro = null; }
      if (this._onResize && typeof window !== "undefined" && typeof window.removeEventListener === "function") {
        window.removeEventListener("resize", this._onResize);
        this._onResize = null;
      }
    }

    _hintStorageKey(entryId, utilId) {
      return `kmd_easy_energy_dismissed_hints_${entryId || utilId || "default"}`;
    }

    _getDismissedHints(entryId, utilId) {
      const storageKey = this._hintStorageKey(entryId, utilId);
      const mem = (this._dismissedHintsByKey && this._dismissedHintsByKey[storageKey]) || [];
      const set = new Set(Array.isArray(mem) ? mem : []);
      try {
        if (typeof localStorage !== "undefined" && localStorage && typeof localStorage.getItem === "function") {
          const raw = localStorage.getItem(storageKey);
          if (raw) {
            const parsed = JSON.parse(raw);
            if (Array.isArray(parsed)) parsed.forEach((k) => set.add(String(k)));
          }
        }
      } catch (_) { /* ignore storage errors */ }
      return set;
    }

    _dismissHint(entryId, utilId, hintKey) {
      if (!hintKey) return;
      const storageKey = this._hintStorageKey(entryId, utilId);
      const set = this._getDismissedHints(entryId, utilId);
      set.add(String(hintKey));
      this._dismissedHintsByKey = this._dismissedHintsByKey || {};
      this._dismissedHintsByKey[storageKey] = [...set];
      try {
        if (typeof localStorage !== "undefined" && localStorage && typeof localStorage.setItem === "function") {
          localStorage.setItem(storageKey, JSON.stringify([...set]));
        }
      } catch (_) { /* ignore storage errors */ }
    }

    set hass(hass) {
      this._hass = hass;
      const isDark = Boolean(hass?.themes?.darkMode);
      if (typeof this.toggleAttribute === "function") this.toggleAttribute("dark", isDark);
      const st = this._resolveEntity();
      if (this.isConnected !== false) this._subscribeMitid(hass);
      const statusEnt = this._config?.status_entity;
      const syncSt = statusEnt ? (hass?.states?.[statusEnt]?.state || "") : "";
      const capsSig = Array.isArray(st?.attributes?.capabilities) ? st.attributes.capabilities.join(",") : "";
      const bm = st?.attributes?.benchmark || {};
      const bmSig = `${bm.year ?? ""}:${bm.normtal_kwh_per_m2 ?? bm.normtal_m3_per_m2 ?? ""}:${bm.realiseret_kwh_per_m2 ?? bm.realiseret_m3_per_m2 ?? ""}:${Boolean(bm.insufficient_data)}`;
      const motivSig = `${st?.attributes?.cost_estimate?.est_annual_bonus_penalty_kr ?? st?.attributes?.est_annual_bonus_penalty_kr ?? ""}:${st?.attributes?.cost_estimate?.margin_to_threshold_c ?? st?.attributes?.margin_to_threshold_c ?? ""}`;
      const sig = st
        ? `${st.entity_id}|${st.state}|${isDark}|${Boolean(hass?.user?.is_admin)}|${this._config?.layout || "full"}|${st.attributes?.updated || ""}|${st.attributes?.hourly?.days_averaged || ""}|${st.attributes?.daily?.latest_complete}|${st.attributes?.last_sync || ""}|${st.attributes?.sync_reminder}|${st.attributes?.days_since_sync}|${st.attributes?.initial_setup_complete}|${st.attributes?.utility_id || ""}|${st.attributes?.entry_id || ""}|${st.attributes?.sync_state || ""}|${st.attributes?.sync_message || ""}|${st.attributes?.energy_price_dkk_per_kwh ?? ""}|${st.attributes?.tariff?.price_dkk_per_kwh ?? ""}|${st.attributes?.tariff?.annual_fixed_fee_dkk ?? ""}|${st.attributes?.tariff?.aconto_dkk_per_year ?? ""}|${st.attributes?.cost_estimate?.excludes_fixed_fees ?? ""}|${st.attributes?.cost_estimate?.forecast_annual_dkk ?? ""}|${st.attributes?.billing?.last_bill_date ?? ""}|${st.attributes?.billing?.saldo_kr ?? ""}|${st.attributes?.cooling?.latest ?? ""}|${st.attributes?.latest_reading?.date || ""}|${st.attributes?.latest_reading?.temp_forward ?? ""}|${st.attributes?.latest_reading?.m3 ?? ""}|${st.attributes?.daily_m3?.total ?? ""}|${st.attributes?.insights?.daily_temp_corr?.days ?? ""}|${st.attributes?.settlement?.remaining_dkk ?? ""}|${st.attributes?.settlement?.source ?? ""}|${st.attributes?.settlement?.early_period ?? ""}|${st.attributes?.settlement?.blocked_reason ?? ""}|${st.attributes?.forward_temp ?? ""}|${st.attributes?.penalty_temp ?? ""}|${st.attributes?.forecast?.expected_kwh ?? ""}|${st.attributes?.forecast?.source ?? ""}|${st.attributes?.temp_source || ""}|${st.attributes?.outdoor_temp?.pending ?? ""}|${bmSig}|${motivSig}|${capsSig}|${this._mitidOtp || ""}|${Boolean(this._mitidQr)}|${syncSt}`
        : `none|${isDark}|${this._config?.layout || "full"}`;
      if (sig === this._lastSig) return;
      this._lastSig = sig;
      this._render();
    }

    getCardSize() { return this._config?.layout === "compact" ? 5 : 12; }
    getGridOptions() { return { columns: "full", rows: "auto", min_columns: this._config?.layout === "compact" ? 4 : 6 }; }
    static getConfigElement() { return document.createElement("kmd-easy-energy-card-editor"); }
    static getStubConfig() {
      return { language: "da", show_sync_bar: true };
    }

    _renderMonthlySvg(mCur, mPrev, mTemp, curYr, prevYr, t, mCost = {}) {
      const _lang = this._config?.language === "en" ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const W = 540, H = 235, pad = { l: 48, r: 38, t: 26, b: 32 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const vals = MONTHS.flatMap((m) => [mCur[m], mPrev[m]]).filter((v) => typeof v === "number");
      const maxKwh = Math.max(3000, ...vals, 1);
      const tempOf = (yr, i) => mTemp[`${yr}-${String(i + 1).padStart(2, "0")}`];
      const temps = MONTHS.flatMap((_, i) => [tempOf(curYr, i), tempOf(prevYr, i)]).filter((v) => typeof v === "number");
      const hasMonthlyTemps = temps.length > 0;
      const minT = Math.min(-2, ...temps), maxT = Math.max(20, ...temps);
      const xStep = cw / 12;
      const yKwh = (v) => pad.t + ch - (v / maxKwh) * ch;
      const yTmp = (v) => pad.t + ch - ((v - minT) / Math.max(1, maxT - minT)) * ch;

      let grid = `<text x="${pad.l - 6}" y="13" text-anchor="end" class="ax-unit">kWh</text>${hasMonthlyTemps ? `<text x="${W - pad.r + 6}" y="13" text-anchor="start" class="ax-unit">°C</text>` : ""}`;
      for (let i = 0; i <= 4; i++) {
        const kv = Math.round((maxKwh / 4) * i);
        const y = yKwh(kv);
        grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="rgba(148,163,184,0.22)" stroke-dasharray="3,3"/>`;
        grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="ax">${fmtInt(kv)}</text>`;
      }
      if (hasMonthlyTemps) {
        [0, 10, 20].forEach((tv) => {
          if (tv >= minT && tv <= maxT) {
            const y = yTmp(tv);
            grid += `<text x="${W - pad.r + 6}" y="${y + 4}" text-anchor="start" class="ax-t">${tv}°</text>`;
          }
        });
      }

      let bars = "";
      const pts = [];
      const ptsPrev = [];
      MONTHS.forEach((m, i) => {
        const cx = pad.l + xStep * (i + 0.5);
        const vPrev = mPrev[m];
        const vCur = mCur[m];
        const tCur = tempOf(curYr, i);
        const tPrev = tempOf(prevYr, i);
        const tempTip = [[curYr, tCur], [prevYr, tPrev]]
          .filter(([, v]) => typeof v === "number")
          .map(([yr, v]) => ` · ${t.outdoor} ${yr} ${fmtDec(v)}°C`)
          .join("");
        const bw = Math.min(15, xStep * 0.34);

        if (typeof vPrev === "number") {
          const y = yKwh(vPrev);
          bars += `<rect x="${cx - bw - 1}" y="${y}" width="${bw}" height="${Math.max(1, pad.t + ch - y)}" rx="3" fill="rgba(148,163,184,0.45)" tabindex="0" data-tip="${m}: ${prevYr} = ${fmtInt(vPrev)} kWh${typeof vCur === 'number' ? ` · ${curYr} = ${fmtInt(vCur)} kWh` : ''}${tempTip}"/>`;
        }
        if (typeof vCur === "number") {
          const y = yKwh(vCur);
          const costTip = typeof mCost[m] === "number" ? ` · ~${fmtInt(mCost[m])} kr.` : "";
          bars += `<rect x="${cx + 1}" y="${y}" width="${bw}" height="${Math.max(1, pad.t + ch - y)}" rx="3" fill="url(#gHeat)" tabindex="0" data-tip="${m}: ${curYr} = ${fmtInt(vCur)} kWh${costTip}${typeof vPrev === 'number' ? ` (${prevYr}: ${fmtInt(vPrev)} kWh)` : ''}${tempTip}"/>`;
        }
        if (typeof tCur === "number") {
          pts.push([cx, yTmp(tCur), `${m} ${curYr} ${t.outdoor.toLowerCase()}: ${fmtDec(tCur)} °C${typeof tPrev === "number" ? ` (${prevYr}: ${fmtDec(tPrev)} °C)` : ""}`]);
        }
        if (typeof tPrev === "number") ptsPrev.push([cx, yTmp(tPrev)]);
        bars += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="ax">${m}</text>`;
      });

      let line = "";
      const toPath = (arr) => arr.map((p, idx) => `${idx === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
      if (ptsPrev.length > 1) {
        line += `<path class="temp-prev" d="${toPath(ptsPrev)}" fill="none" stroke-width="1.8" stroke-dasharray="5,4" stroke-linecap="round" stroke-linejoin="round"/>`;
      }
      if (pts.length > 1) {
        line += `<path d="${toPath(pts)}" fill="none" stroke="#38bdf8" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>`;
        pts.forEach(([x, y, tip]) => {
          line += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.6" fill="#0ea5e9" stroke="var(--_card-bg, #fff)" stroke-width="1.4" tabindex="0" data-tip="${esc(tip)}"/>`;
        });
      }
      return `<svg viewBox="0 0 ${W} ${H}" class="svg"><defs><linearGradient id="gHeat" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#f97316"/><stop offset="100%" stop-color="#ef4444"/></linearGradient></defs>${grid}${bars}${line}</svg>`;
    }

    _renderReturnTempSvg(rtMonthly, bonusT, penaltyT, curYr, expMonthly = {}, allowBonus = true, isEn = false, noThresholds = false) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const W = 540, H = 225, pad = { l: 42, r: 14, t: 28, b: 32 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const expVals = noThresholds ? [] : MONTHS.map((m) => expMonthly?.[m]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const useExpCurve = !noThresholds && expVals.length >= 2;
      const hasAnyExp = !noThresholds && expVals.length >= 1;
      const barVals = MONTHS.map((m) => rtMonthly?.[m]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const allVals = noThresholds
        ? [...barVals].filter((v) => Number.isFinite(v) && v > 0)
        : [...barVals, ...expVals, ...(allowBonus ? [bonusT] : []), penaltyT].filter((v) => Number.isFinite(v) && v > 0);
      const minY = Math.min(20, allVals.length ? Math.floor(Math.min(...allVals) - 2) : 20);
      const maxY = Math.max(44, allVals.length ? Math.ceil(Math.max(...allVals) + 3) : 44);
      const yPos = (v) => pad.t + ch - ((v - minY) / (maxY - minY)) * ch;
      const xStep = cw / 12;

      let grid = "";
      const refLines = noThresholds
        ? [25, 35, 45]
        : (useExpCurve
          ? [25, 35]
          : [25, ...(allowBonus ? [bonusT] : []), 35, penaltyT].filter((v, i, a) => Number.isFinite(v) && v > 0 && a.indexOf(v) === i));
      refLines.forEach((tv) => {
        const y = yPos(tv);
        const isBonusLine = !noThresholds && !useExpCurve && allowBonus && tv === bonusT;
        const isPenaltyLine = !noThresholds && !useExpCurve && tv === penaltyT;
        const col = isBonusLine ? "#22c55e" : (isPenaltyLine ? "#ef4444" : "rgba(148,163,184,0.22)");
        const dash = (isBonusLine || isPenaltyLine) ? "5,4" : "3,3";
        const sw = (isBonusLine || isPenaltyLine) ? "1.6" : "1";
        const cls = isBonusLine ? "ax-bonus" : (isPenaltyLine ? "ax-penalty" : "ax");
        grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="${col}" stroke-width="${sw}" stroke-dasharray="${dash}"/>`;
        grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="${cls}">${tv}°</text>`;
      });

      let bars = "";
      const expPts = [];
      MONTHS.forEach((m, i) => {
        const cx = pad.l + xStep * (i + 0.5);
        const v = rtMonthly[m];
        const mExp = (hasAnyExp && typeof expMonthly?.[m] === "number" && Number.isFinite(expMonthly[m]) && expMonthly[m] > 0)
          ? expMonthly[m]
          : null;
        const effB = mExp !== null ? mExp : bonusT;
        const effP = mExp !== null ? mExp : penaltyT;
        if (typeof v === "number") {
          const y = yPos(Math.min(maxY, Math.max(minY, v)));
          const col = noThresholds
            ? "#0ea5e9"
            : (!allowBonus
              ? (v <= effP ? "#22c55e" : "#ef4444")
              : (v < effB ? "#22c55e" : (v <= effP ? "#f59e0b" : "#ef4444")));
          const bw = Math.min(24, xStep * 0.58);
          const tip = noThresholds
            ? `${m} ${curYr}: ${fmtDec(v)} °C`
            : (mExp !== null
              ? (!allowBonus
                ? (isEn
                  ? `${m} ${curYr}: ${fmtDec(v)} °C · limit ≤${fmtDec(mExp)} °C (${v <= effP ? "OK — no surcharge" : "Surcharge!"})`
                  : `${m} ${curYr}: ${fmtDec(v)} °C · krav ≤${fmtDec(mExp)} °C (${v <= effP ? "OK — intet gebyr" : "Gebyr!"})`)
                : (isEn
                  ? `${m} ${curYr}: ${fmtDec(v)} °C · limit ${fmtDec(mExp)} °C (${v < effB ? "Bonus!" : v <= effP ? "On target" : "Surcharge!"})`
                  : `${m} ${curYr}: ${fmtDec(v)} °C · krav ${fmtDec(mExp)} °C (${v < effB ? "Bonus!" : v <= effP ? "På krav" : "Gebyr!"})`))
              : (!allowBonus
                ? (isEn
                  ? `${m} ${curYr}: ${fmtDec(v)} °C · limit ≤${fmtDec(penaltyT)} °C (${v <= penaltyT ? "OK — no surcharge" : "Surcharge!"})`
                  : `${m} ${curYr}: ${fmtDec(v)} °C · krav ≤${fmtDec(penaltyT)} °C (${v <= penaltyT ? "OK — intet gebyr" : "Gebyr!"})`)
                : (isEn
                  ? `${m} ${curYr}: ${fmtDec(v)} °C (${v < bonusT ? "Bonus!" : v <= penaltyT ? "Neutral" : "Surcharge!"})`
                  : `${m} ${curYr}: ${fmtDec(v)} °C (${v < bonusT ? "Bonus!" : v <= penaltyT ? "Neutral" : "Gebyr!"})`)));
          bars += `<rect x="${cx - bw / 2}" y="${y}" width="${bw}" height="${Math.max(2, pad.t + ch - y)}" rx="5" fill="${col}" fill-opacity="0.88" tabindex="0" data-tip="${esc(tip)}"/>`;
          bars += `<text x="${cx}" y="${y - 7}" text-anchor="middle" class="val val-sm">${fmtDec(v)}</text>`;
        }
        if (mExp !== null) {
          expPts.push([cx, yPos(Math.min(maxY, Math.max(minY, mExp))), m, mExp]);
        }
        bars += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="ax">${m}</text>`;
      });
      let expLine = "";
      if (expPts.length >= 2) {
        const d = expPts.map((p, idx) => `${idx === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        expLine = `<path d="${d}" fill="none" stroke="#38bdf8" stroke-width="2.2" stroke-dasharray="5,3" stroke-linecap="round" stroke-linejoin="round" data-role="expected-return-curve"/>`;
      }
      if (expPts.length >= 1) {
        expPts.forEach(([x, y, m, mExp]) => {
          const expDotTip = isEn ? `Expected return ${m} ${curYr}: ${fmtDec(mExp)} °C` : `Forventet retur ${m} ${curYr}: ${fmtDec(mExp)} °C`;
          expLine += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.6" fill="#0ea5e9" stroke="var(--_card-bg, #fff)" stroke-width="1.2" tabindex="0" data-tip="${esc(expDotTip)}"/>`;
        });
      }
      return `<svg viewBox="0 0 ${W} ${H}" class="svg">${grid}${bars}${expLine}</svg>`;
    }

    _renderCoolingSvg(coolMonthly, lowLimit, highLimit, curYr, isEn = false) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const W = 540, H = 225, pad = { l: 42, r: 14, t: 28, b: 32 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const barVals = MONTHS.map((m) => coolMonthly?.[m]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const limits = [lowLimit, highLimit].filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const allVals = [...barVals, ...limits];
      const minY = Math.min(10, allVals.length ? Math.floor(Math.min(...allVals) - 2) : 10);
      const maxY = Math.max(40, allVals.length ? Math.ceil(Math.max(...allVals) + 3) : 40);
      const yPos = (v) => pad.t + ch - ((v - minY) / Math.max(1, maxY - minY)) * ch;
      const xStep = cw / 12;

      let grid = "";
      const refVals = [15, 25, 35, ...limits].filter((v, i, a) => Number.isFinite(v) && v > 0 && a.indexOf(v) === i);
      refVals.forEach((tv) => {
        const y = yPos(tv);
        const isLow = lowLimit !== null && tv === lowLimit;
        const isHigh = highLimit !== null && tv === highLimit;
        const col = isLow ? "#ef4444" : (isHigh ? "#22c55e" : "rgba(148,163,184,0.22)");
        const dash = (isLow || isHigh) ? "5,4" : "3,3";
        const sw = (isLow || isHigh) ? "1.6" : "1";
        const cls = isLow ? "ax-penalty" : (isHigh ? "ax-bonus" : "ax");
        grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="${col}" stroke-width="${sw}" stroke-dasharray="${dash}"/>`;
        grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="${cls}">${tv}°</text>`;
      });

      let bars = "";
      MONTHS.forEach((m, i) => {
        const cx = pad.l + xStep * (i + 0.5);
        const v = coolMonthly?.[m];
        if (typeof v === "number" && Number.isFinite(v) && v > 0) {
          const y = yPos(Math.min(maxY, Math.max(minY, v)));
          let col = "#22c55e";
          let statusTxt = isEn ? "OK" : "OK";
          if (lowLimit !== null && v < lowLimit) {
            col = "#ef4444";
            statusTxt = isEn ? `Below target (<${lowLimit} °C)` : `Under mål (<${lowLimit} °C)`;
          } else if (highLimit !== null && v < highLimit && lowLimit !== null) {
            col = "#f59e0b";
            statusTxt = isEn ? `In target (${lowLimit}–${highLimit} °C)` : `I mål (${lowLimit}–${highLimit} °C)`;
          } else if (highLimit !== null && v >= highLimit) {
            col = "#22c55e";
            statusTxt = isEn ? `Strong cooling (≥${highLimit} °C)` : `God afkøling (≥${highLimit} °C)`;
          }
          const bw = Math.min(24, xStep * 0.58);
          const tip = `${m} ${curYr}: ${fmtDec(v)} °C · ${statusTxt}`;
          bars += `<rect x="${cx - bw / 2}" y="${y}" width="${bw}" height="${Math.max(2, pad.t + ch - y)}" rx="5" fill="${col}" fill-opacity="0.88" tabindex="0" data-tip="${esc(tip)}"/>`;
          bars += `<text x="${cx}" y="${y - 7}" text-anchor="middle" class="val val-sm">${fmtDec(v)}</text>`;
        }
        bars += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="ax">${m}</text>`;
      });
      return `<svg viewBox="0 0 ${W} ${H}" class="svg">${grid}${bars}</svg>`;
    }

    _renderHourlyAvgSvg(hourly, bonusT, peakInfo, isEn = false) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const kwh = Array.isArray(hourly?.kwh) ? hourly.kwh : [];
      const rt = Array.isArray(hourly?.ret_temp) ? hourly.ret_temp : [];
      const W = 540, H = 230, pad = { l: 40, r: 42, t: 28, b: 32 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const validK = kwh.filter((v) => typeof v === "number" && Number.isFinite(v));
      const rawMaxK = validK.length ? Math.max(...validK) * 1.18 : 3.2;
      const maxK = Math.max(rawMaxK < 1.5 ? 1.5 : 3.2, rawMaxK);
      const validT = rt.filter((v) => typeof v === "number" && Number.isFinite(v));
      const hasTemp = validT.length > 0;
      const hasRefT = typeof bonusT === "number" && Number.isFinite(bonusT) && bonusT > 0;
      const minT = Math.min(25, ...validT, ...(hasRefT ? [bonusT - 2] : []));
      const maxT = Math.max(36, ...validT, ...(hasRefT ? [bonusT + 4] : []));
      const xStep = cw / 24;
      const yK = (v) => pad.t + ch - (v / maxK) * ch;
      const yT = (t) => pad.t + ch - ((t - minT) / Math.max(1, maxT - minT)) * ch;

      let grid = `<text x="${pad.l - 6}" y="13" text-anchor="end" class="ax-unit">kWh</text>${hasTemp ? `<text x="${W - pad.r + 6}" y="13" text-anchor="start" class="ax-unit">°C</text>` : ""}`;
      const kStep = maxK <= 1.8 ? 0.5 : (maxK <= 5 ? 1 : niceStep(maxK, 4));
      for (let kv = kStep; kv <= maxK + 1e-6; kv += kStep) {
        const y = yK(kv);
        if (y >= pad.t - 2) {
          grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="rgba(148,163,184,0.20)" stroke-dasharray="3,3"/>`;
          grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="ax">${kStep < 1 ? fmtDec(kv, 1) : Math.round(kv)}</text>`;
        }
      }
      if (hasTemp) {
        if (hasRefT && bonusT >= minT && bonusT <= maxT) {
          grid += `<line x1="${pad.l}" y1="${yT(bonusT)}" x2="${W - pad.r}" y2="${yT(bonusT)}" stroke="rgba(34,197,94,0.65)" stroke-dasharray="4,4"/>`;
          grid += `<text x="${W - pad.r + 6}" y="${yT(bonusT) + 4}" class="ax-bonus">${bonusT}°</text>`;
        }
        [Math.round(minT), Math.round(maxT)].forEach((tv) => {
          if (!hasRefT || Math.abs(tv - bonusT) >= 3) {
            grid += `<text x="${W - pad.r + 6}" y="${yT(tv) + 4}" class="ax-t">${tv}°</text>`;
          }
        });
      }

      const info = peakInfo || identifyPeakHours(kwh);
      let bars = "";
      const pts = [];
      for (let h = 0; h < 24; h++) {
        const cx = pad.l + xStep * (h + 0.5);
        const kv = kwh[h];
        const tv = rt[h];
        if (typeof kv === "number") {
          const y = yK(kv);
          const isPeak = info.peaks.has(h);
          const bw = Math.min(15, xStep * 0.64);
          const hTip = isEn
            ? `${String(h).padStart(2, "0")}:00 avg: ${fmtDec(kv, 2)} kWh${isPeak ? " (Peak hour)" : ""}${typeof tv === "number" ? ` · Return ${fmtDec(tv)} °C` : ""}`
            : `Kl. ${String(h).padStart(2, "0")}:00 snit: ${fmtDec(kv, 2)} kWh${isPeak ? " (Spidstime)" : ""}${typeof tv === "number" ? ` · Retur ${fmtDec(tv)} °C` : ""}`;
          bars += `<rect x="${cx - bw / 2}" y="${y}" width="${bw}" height="${Math.max(2, pad.t + ch - y)}" rx="3.5" fill="${isPeak ? '#ec4899' : '#f59e0b'}" fill-opacity="${isPeak ? '0.94' : '0.72'}" tabindex="0" data-tip="${esc(hTip)}"/>`;
          if (h === info.maxIdx && info.peaks.has(h)) {
            bars += `<text x="${cx}" y="${Math.max(pad.t - 4, y - 6)}" text-anchor="middle" class="val">${fmtDec(kv, 2)}</text>`;
          }
        }
        if (typeof tv === "number") {
          const rtTip = isEn
            ? `${String(h).padStart(2, "0")}:00 avg return: ${fmtDec(tv)} °C`
            : `Kl. ${String(h).padStart(2, "0")}:00 snit retur: ${fmtDec(tv)} °C`;
          pts.push([cx, yT(Math.min(maxT, Math.max(minT, tv))), rtTip]);
        }
        if (h % 3 === 0) bars += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="ax">${String(h).padStart(2, "0")}</text>`;
      }

      let line = "";
      if (pts.length > 1) {
        const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        line = `<path d="${d}" fill="none" stroke="#38bdf8" stroke-width="2.4" stroke-linejoin="round"/>`;
        pts.forEach(([x, y, tip]) => {
          line += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.4" fill="#0ea5e9" stroke="var(--_card-bg, #fff)" stroke-width="1" tabindex="0" data-tip="${esc(tip)}"/>`;
        });
      }
      return `<svg viewBox="0 0 ${W} ${H}" class="svg">${grid}${bars}${line}</svg>`;
    }

    _computeMtdYtdBars(ann, mPrev, dy, curYr, prevYr, isEn = false) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const days = dy?.days || {};
      const entries = Object.keys(days).map((k) => [parseInt(k, 10), days[k]]).filter(([d, v]) => !Number.isNaN(d) && typeof v === "number" && Number.isFinite(v)).sort((a, b) => a[0] - b[0]);
      const hasTrailingPartial = entries.length > 2 && (dy?.latest_complete === false || entries[entries.length - 1][1] < 10);
      const trailingPartialVal = hasTrailingPartial ? Number(entries[entries.length - 1][1] || 0) : 0;
      const cleanDays = hasTrailingPartial ? entries.slice(0, -1) : entries;
      const mtdAvg = cleanDays.length ? cleanDays.reduce((s, x) => s + x[1], 0) / cleanDays.length : Number(dy?.gennemsnit || 0);

      const now = new Date();
      const latestDayNum = cleanDays.length ? cleanDays[cleanDays.length - 1][0] : now.getDate();
      let mIdx = now.getMonth();
      if (typeof dy?.latest_date === "string" && dy.latest_date.startsWith(`${curYr}-`)) {
        const parsedMo = parseInt(dy.latest_date.slice(5, 7), 10);
        if (parsedMo >= 1 && parsedMo <= 12) mIdx = parsedMo - 1;
      }
      let daysElapsed = latestDayNum;
      for (let i = 0; i < mIdx; i++) daysElapsed += daysInMonth(i, curYr);
      const ytdTotal = Math.max(0, Number(ann[String(curYr)] || 0) - trailingPartialVal);
      const ytdAvg = daysElapsed > 0 ? ytdTotal / daysElapsed : 0;

      const curMonthName = MONTHS[mIdx] || "Nov";
      const prevYearSameMonthTotal = Number(mPrev[curMonthName] || 0);
      const prevYearSameMonthAvg = prevYearSameMonthTotal > 0 ? prevYearSameMonthTotal / daysInMonth(mIdx, prevYr) : 0;
      const prevYrDays = isLeapYear(prevYr) ? 366 : 365;
      const prevYrAvg = Number(ann[String(prevYr)] || 0) / prevYrDays;
      const dayUnit = isEn ? "days" : "dage";

      return [
        { lbl: `${curMonthName} MTD`, sub: `${cleanDays.length} ${dayUnit}`, val: mtdAvg, col: "#f97316" },
        { lbl: `${curMonthName} ${prevYr}`, sub: `${fmtInt(prevYearSameMonthTotal)} kWh`, val: prevYearSameMonthAvg, col: "#94a3b8" },
        { lbl: isEn ? `${curYr} YTD avg` : `${curYr} ÅTD snit`, sub: `${daysElapsed} ${dayUnit}`, val: ytdAvg, col: "#38bdf8" },
        { lbl: isEn ? `${prevYr} annual avg` : `${prevYr} årssnit`, sub: `${prevYrDays} ${dayUnit}`, val: prevYrAvg, col: "#64748b" },
      ].filter((b) => b.val > 0);
    }

    _cleanDailyEntries(daily) {
      const days = daily?.days || {};
      const entries = Object.keys(days)
        .map((k) => [parseInt(k, 10), days[k]])
        .filter(([d, v]) => !Number.isNaN(d) && typeof v === "number" && Number.isFinite(v))
        .sort((a, b) => a[0] - b[0]);
      return entries.filter(([, v], idx) => !(idx === entries.length - 1 && entries.length > 2 && (daily?.latest_complete === false || v < 10)));
    }

    _renderMtdVsYtdSvg(ann, mPrev, dy, curYr, prevYr, precomputedBars = null, isEn = false) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const barsData = precomputedBars || this._computeMtdYtdBars(ann, mPrev, dy, curYr, prevYr, isEn);

      const W = 540, H = 235, pad = { l: 44, r: 16, t: 30, b: 48 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const maxV = Math.max(60, ...barsData.map((b) => b.val * 1.18));
      const yPos = (v) => pad.t + ch - (v / maxV) * ch;
      const xStep = cw / Math.max(1, barsData.length);

      let grid = `<text x="${pad.l - 6}" y="13" text-anchor="end" class="ax-unit">kWh/d</text>`;
      const step = niceStep(maxV, 3);
      for (let kv = step; kv <= maxV; kv += step) {
        const y = yPos(kv);
        grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="rgba(148,163,184,0.20)" stroke-dasharray="3,3"/>`;
        grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="ax">${Math.round(kv)}</text>`;
      }

      let bars = "";
      barsData.forEach((b, i) => {
        const cx = pad.l + xStep * (i + 0.5);
        const y = yPos(b.val);
        const bw = Math.min(54, xStep * 0.52);
        bars += `<rect x="${cx - bw / 2}" y="${y}" width="${bw}" height="${Math.max(2, pad.t + ch - y)}" rx="7" fill="${b.col}" fill-opacity="0.88" tabindex="0" data-tip="${esc(`${b.lbl}: ${fmtDec(b.val)} ${isEn ? "kWh/day" : "kWh/dag"} (${b.sub})`)}"/>`;
        bars += `<text x="${cx}" y="${y - 8}" text-anchor="middle" class="val val-lg">${fmtDec(b.val)} kWh/d</text>`;
        bars += `<text x="${cx}" y="${H - 22}" text-anchor="middle" class="ax">${esc(b.lbl)}</text>`;
        bars += `<text x="${cx}" y="${H - 6}" text-anchor="middle" class="ax-sub">${esc(b.sub)}</text>`;
      });
      return `<svg viewBox="0 0 ${W} ${H}" class="svg">${grid}${bars}</svg>`;
    }

    _renderDailySvg(daily, dailyTemp, t, wide = false, precomputedClean = null, isEforsyning = false, isEn = false, dailyM3Days = null) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const clean = precomputedClean || this._cleanDailyEntries(daily);
      if (clean.length === 0) return `<div class="empty">${esc(t.no_daily)}</div>`;

      const ymPrefix = (daily?.latest_date || new Date().toISOString().slice(0, 7)).slice(0, 7);
      const hasValidYm = /^\d{4}-\d{2}$/.test(ymPrefix);
      const ymYear = hasValidYm ? Number(ymPrefix.slice(0, 4)) : 0;
      const ymMonthIdx = hasValidYm ? Number(ymPrefix.slice(5, 7)) - 1 : 0;
      const W = wide ? 960 : 540, H = 220, pad = { l: 42, r: 40, t: 26, b: 32 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const expDays = (daily && typeof daily.expected_days === "object" && daily.expected_days) || {};
      const expVals = clean.map(([d]) => expDays[String(d)]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const hasExpectedCurve = expVals.length >= 2;
      const topK = Math.max(70, ...clean.map((x) => x[1] * 1.08), ...expVals.map((v) => v * 1.08));
      const tVals = clean.map(([d]) => dailyTemp[`${ymPrefix}-${String(d).padStart(2, "0")}`]).filter((v) => typeof v === "number");
      const hasDailyTemps = tVals.length > 0;
      const minT = Math.floor(Math.min(0, ...tVals));
      const maxT = Math.ceil(Math.max(12, ...tVals));
      const xStep = cw / clean.length;
      const yK = (v) => pad.t + ch - (v / topK) * ch;
      const yT = (v) => pad.t + ch - ((v - minT) / Math.max(1, maxT - minT)) * ch;

      let grid = `<text x="${pad.l - 6}" y="13" text-anchor="end" class="ax-unit">kWh</text>${hasDailyTemps ? `<text x="${W - pad.r + 6}" y="13" text-anchor="start" class="ax-unit">°C</text>` : ""}`;
      const kStep = niceStep(topK, 3);
      for (let kv = kStep; kv <= topK; kv += kStep) {
        const y = yK(kv);
        grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="rgba(148,163,184,0.20)" stroke-dasharray="3,3"/>`;
        grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="ax">${Math.round(kv)}</text>`;
      }
      if (tVals.length > 0) {
        const midT = Math.round((minT + maxT) / 2);
        [minT, midT, maxT].filter((v, i, a) => a.indexOf(v) === i).forEach((tv) => {
          const y = yT(tv);
          grid += `<text x="${W - pad.r + 6}" y="${y + 4}" text-anchor="start" class="ax-t">${tv}°</text>`;
        });
      }

      const labelStep = (!wide && clean.length > 15) ? 2 : (clean.length > 31 ? 2 : 1);
      let bars = "";
      const pts = [];
      const expPts = [];
      clean.forEach(([d, v], idx) => {
        const cx = pad.l + xStep * (idx + 0.5);
        const y = yK(v);
        const bw = Math.min(wide ? 22 : 20, xStep * 0.64);
        const dt = dailyTemp[`${ymPrefix}-${String(d).padStart(2, "0")}`];
        const ev = expDays[String(d)];
        const m3v = dailyM3Days && typeof dailyM3Days[String(d)] === "number" && Number.isFinite(dailyM3Days[String(d)]) ? dailyM3Days[String(d)] : null;
        let rdNote = "";
        if (isEforsyning && hasValidYm) {
          const rd = new Date(Date.UTC(ymYear, ymMonthIdx, Number(d) + 1));
          rdNote = ` · ${isEn ? "read" : "aflæst"} ${rd.getUTCDate()}/${rd.getUTCMonth() + 1}`;
        }
        const expNote = (typeof ev === "number" && ev > 0) ? ` (${isEn ? "exp." : "forv."} ${fmtDec(ev, 1)} kWh)` : "";
        const m3Note = m3v !== null ? ` · ${fmtDec(m3v, 2)} m³` : "";
        bars += `<rect x="${cx - bw / 2}" y="${y}" width="${bw}" height="${Math.max(2, pad.t + ch - y)}" rx="3.5" fill="url(#gDay)" tabindex="0" data-tip="${esc(`${d}.: ${v} kWh${expNote}${m3Note}${typeof dt === 'number' ? ` · ${t.outdoor} ${fmtDec(dt)} °C` : ''}${rdNote}`)}"/>`;
        if (idx % labelStep === 0 || idx === clean.length - 1 && (clean.length - 1) % labelStep === 0) {
          bars += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="ax">${d}.</text>`;
        }
        if (typeof dt === "number") pts.push([cx, yT(dt), `${d}. ${t.outdoor.toLowerCase()}: ${fmtDec(dt)} °C`]);
        if (hasExpectedCurve && typeof ev === "number" && Number.isFinite(ev) && ev > 0) {
          expPts.push([cx, yK(ev), `${d}. ${isEn ? "expected" : "forventet"}: ${fmtDec(ev, 1)} kWh`]);
        }
      });

      let expLine = "";
      if (expPts.length >= 2) {
        const expPath = expPts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        expLine = `<path d="${expPath}" fill="none" stroke="#22c55e" stroke-width="2.1" stroke-dasharray="5,3" stroke-linecap="round" stroke-linejoin="round" data-role="expected-kwh-curve"/>`;
        expPts.forEach(([x, y, tip]) => {
          expLine += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.8" fill="#16a34a" stroke="var(--_card-bg, #fff)" stroke-width="1" tabindex="0" data-tip="${esc(tip)}"/>`;
        });
      }

      let line = "";
      if (pts.length > 1) {
        const path = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        line = `<path d="${path}" fill="none" stroke="#38bdf8" stroke-width="2.3"/>`;
        pts.forEach(([x, y, tip]) => {
          line += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="#0ea5e9" stroke="var(--_card-bg, #fff)" stroke-width="1" tabindex="0" data-tip="${esc(tip)}"/>`;
        });
      }
      return `<svg viewBox="0 0 ${W} ${H}" class="svg"><defs><linearGradient id="gDay" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#fb923c"/><stop offset="100%" stop-color="#f59e0b"/></linearGradient></defs>${grid}${bars}${expLine}${line}</svg>`;
    }

    _renderTempProfileSvg(fwdMap, retMap, expMap, keys, mode, curYr, isEn) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const W = 540, H = 230, pad = { l: 42, r: 16, t: 28, b: 32 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const allVals = [];
      keys.forEach((k) => {
        [fwdMap?.[k], retMap?.[k], expMap?.[k]].forEach((v) => {
          if (typeof v === "number" && Number.isFinite(v) && v > 0) allVals.push(v);
        });
      });
      if (allVals.length < 2) return "";
      const minY = Math.max(0, Math.floor(Math.min(20, ...allVals) - 3));
      const maxY = Math.ceil(Math.max(70, ...allVals) + 4);
      const yPos = (v) => pad.t + ch - ((v - minY) / Math.max(1, maxY - minY)) * ch;
      const xStep = cw / Math.max(1, keys.length);

      let grid = `<text x="${pad.l - 6}" y="13" text-anchor="end" class="ax-unit">°C</text>`;
      const step = niceStep(maxY - minY, 4);
      const firstTick = Math.ceil(minY / step) * step;
      for (let tv = firstTick; tv <= maxY; tv += step) {
        const y = yPos(tv);
        grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="rgba(148,163,184,0.22)" stroke-dasharray="3,3"/>`;
        grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="ax">${Math.round(tv)}°</text>`;
      }

      const pairedPts = [];
      const expPts = [];
      const labelStep = mode === "daily" && keys.length > 15 ? 2 : 1;
      let labels = "";
      keys.forEach((k, idx) => {
        const cx = pad.l + xStep * (idx + 0.5);
        const f = fwdMap?.[k];
        const r = retMap?.[k];
        const e = expMap?.[k];
        const lbl = mode === "daily" ? `${k}.` : `${k} ${curYr}`;
        if (idx % labelStep === 0 || (mode === "daily" && idx === keys.length - 1 && (keys.length - 1) % labelStep === 0)) {
          labels += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="ax">${esc(mode === "daily" ? `${k}.` : k)}</text>`;
        }
        if (typeof f === "number" && Number.isFinite(f) && f > 0 && typeof r === "number" && Number.isFinite(r) && r > 0) {
          const dt = f - r;
          const expTxt = (typeof e === "number" && Number.isFinite(e) && e > 0)
            ? ` · ${isEn ? "Exp. ret." : "Forv. retur"} ${fmtDec(e)} °C`
            : "";
          const tip = isEn
            ? `${lbl}: Forward ${fmtDec(f)} °C · Return ${fmtDec(r)} °C · Cooling ΔT ${fmtDec(dt)} °C${expTxt}`
            : `${lbl}: Fremløb ${fmtDec(f)} °C · Retur ${fmtDec(r)} °C · Afkøling ΔT ${fmtDec(dt)} °C${expTxt}`;
          pairedPts.push({ cx, yF: yPos(f), yR: yPos(r), f, r, dt, tip });
        }
        if (typeof e === "number" && Number.isFinite(e) && e > 0) {
          expPts.push([cx, yPos(e), `${lbl}: ${isEn ? "Expected return" : "Forventet retur"} ${fmtDec(e)} °C`]);
        }
      });

      let band = "";
      let fwdLine = "";
      let retLine = "";
      if (pairedPts.length >= 2) {
        const fwdD = pairedPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.cx.toFixed(1)},${p.yF.toFixed(1)}`).join(" ");
        const retD = pairedPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.cx.toFixed(1)},${p.yR.toFixed(1)}`).join(" ");
        const polyPts = [
          ...pairedPts.map((p) => `${p.cx.toFixed(1)},${p.yF.toFixed(1)}`),
          ...pairedPts.slice().reverse().map((p) => `${p.cx.toFixed(1)},${p.yR.toFixed(1)}`),
        ].join(" ");
        band = `<polygon points="${polyPts}" fill="url(#gDeltaT)"/>`;
        fwdLine = `<path d="${fwdD}" fill="none" stroke="#ef4444" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" data-role="forward-temp-line"/>`;
        retLine = `<path d="${retD}" fill="none" stroke="#0ea5e9" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" data-role="return-temp-line"/>`;
      }
      let expLine = "";
      if (expPts.length >= 2) {
        const expD = expPts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        expLine = `<path d="${expD}" fill="none" stroke="#22c55e" stroke-width="1.9" stroke-dasharray="5,3" stroke-linecap="round" stroke-linejoin="round"/>`;
      }

      let dots = "";
      pairedPts.forEach((p, idx) => {
        dots += `<circle cx="${p.cx.toFixed(1)}" cy="${p.yF.toFixed(1)}" r="3.5" fill="#ef4444" stroke="var(--_card-bg, #fff)" stroke-width="1.2" tabindex="0" data-tip="${esc(p.tip)}"/>`;
        dots += `<circle cx="${p.cx.toFixed(1)}" cy="${p.yR.toFixed(1)}" r="3.5" fill="#0ea5e9" stroke="var(--_card-bg, #fff)" stroke-width="1.2" tabindex="0" data-tip="${esc(p.tip)}"/>`;
        if (idx === pairedPts.length - 1 && p.dt > 0) {
          const midY = (p.yF + p.yR) / 2 + 4;
          const badgeX = Math.min(W - pad.r - 4, p.cx - 4);
          dots += `<text x="${badgeX.toFixed(1)}" y="${midY.toFixed(1)}" text-anchor="end" class="val val-sm">ΔT ${fmtDec(p.dt)}°</text>`;
        }
      });
      expPts.forEach(([x, y, tip]) => {
        dots += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.6" fill="#22c55e" stroke="var(--_card-bg, #fff)" stroke-width="1" tabindex="0" data-tip="${esc(tip)}"/>`;
      });
      return `<svg viewBox="0 0 ${W} ${H}" class="svg"><defs><linearGradient id="gDeltaT" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#ef4444" stop-opacity="0.22"/><stop offset="100%" stop-color="#0ea5e9" stop-opacity="0.10"/></linearGradient></defs>${grid}${band}${expLine}${fwdLine}${retLine}${dots}${labels}</svg>`;
    }

    _renderDailyVolumeSvg(cleanM3Entries, m3Obj, coolDailyDays, daily, isEforsyning, isEn) {
      const _lang = isEn ? "en" : "da";
      const fmtInt = (n) => _fmtInt(n, _lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      if (!cleanM3Entries || cleanM3Entries.length < 2) return "";
      const ymPrefix = (m3Obj?.latest_date || daily?.latest_date || new Date().toISOString().slice(0, 7)).slice(0, 7);
      const hasValidYm = /^\d{4}-\d{2}$/.test(ymPrefix);
      const ymYear = hasValidYm ? Number(ymPrefix.slice(0, 4)) : 0;
      const ymMonthIdx = hasValidYm ? Number(ymPrefix.slice(5, 7)) - 1 : 0;

      const expM3Days = (m3Obj && typeof m3Obj.expected_days === "object" && m3Obj.expected_days) || {};
      const expVals = cleanM3Entries.map(([d]) => expM3Days[String(d)]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const hasExpM3 = expVals.length >= 2;
      const coolVals = cleanM3Entries.map(([d]) => coolDailyDays?.[String(d)]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const hasDailyCool = coolVals.length >= 2;

      const W = 540, H = 220, pad = { l: 42, r: hasDailyCool ? 38 : 16, t: 26, b: 32 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;
      const topM3 = Math.max(0.5, ...cleanM3Entries.map((x) => x[1] * 1.15), ...expVals.map((v) => v * 1.15));
      const minC = hasDailyCool ? Math.floor(Math.min(15, ...coolVals) - 2) : 15;
      const maxC = hasDailyCool ? Math.ceil(Math.max(40, ...coolVals) + 2) : 45;
      const xStep = cw / cleanM3Entries.length;
      const yM3 = (v) => pad.t + ch - (v / topM3) * ch;
      const yC = (v) => pad.t + ch - ((v - minC) / Math.max(1, maxC - minC)) * ch;

      let grid = `<text x="${pad.l - 6}" y="13" text-anchor="end" class="ax-unit">m³</text>${hasDailyCool ? `<text x="${W - pad.r + 6}" y="13" text-anchor="start" class="ax-unit">ΔT °C</text>` : ""}`;
      const m3Step = topM3 <= 1.2 ? 0.3 : (topM3 <= 2.5 ? 0.5 : niceStep(topM3, 3));
      for (let mv = m3Step; mv <= topM3 + 1e-6; mv += m3Step) {
        const y = yM3(mv);
        if (y >= pad.t - 2) {
          grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="rgba(148,163,184,0.20)" stroke-dasharray="3,3"/>`;
          grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="ax">${fmtDec(mv, m3Step < 1 ? 1 : 0)}</text>`;
        }
      }
      if (hasDailyCool) {
        const midC = Math.round((minC + maxC) / 2);
        [minC, midC, maxC].filter((v, i, a) => a.indexOf(v) === i).forEach((cv) => {
          grid += `<text x="${W - pad.r + 6}" y="${yC(cv) + 4}" text-anchor="start" class="ax-bonus">${cv}°</text>`;
        });
      }

      const labelStep = cleanM3Entries.length > 15 ? 2 : 1;
      let bars = "";
      const expPts = [];
      const coolPts = [];
      cleanM3Entries.forEach(([d, v], idx) => {
        const cx = pad.l + xStep * (idx + 0.5);
        const y = yM3(v);
        const bw = Math.min(20, xStep * 0.64);
        const ev = expM3Days[String(d)];
        const cv = coolDailyDays?.[String(d)];
        let rdNote = "";
        if (isEforsyning && hasValidYm) {
          const rd = new Date(Date.UTC(ymYear, ymMonthIdx, Number(d) + 1));
          rdNote = ` · ${isEn ? "read" : "aflæst"} ${rd.getUTCDate()}/${rd.getUTCMonth() + 1}`;
        }
        const expNote = (typeof ev === "number" && ev > 0) ? ` (${isEn ? "exp." : "forv."} ${fmtDec(ev, 2)} m³)` : "";
        const coolNote = (typeof cv === "number" && cv > 0) ? ` · ΔT ${fmtDec(cv, 1)} °C` : "";
        bars += `<rect x="${cx - bw / 2}" y="${y}" width="${bw}" height="${Math.max(2, pad.t + ch - y)}" rx="3.5" fill="url(#gVol)" tabindex="0" data-tip="${esc(`${d}.: ${fmtDec(v, 2)} m³${expNote}${coolNote}${rdNote}`)}"/>`;
        if (idx % labelStep === 0 || (idx === cleanM3Entries.length - 1 && (cleanM3Entries.length - 1) % labelStep === 0)) {
          bars += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="ax">${d}.</text>`;
        }
        if (hasExpM3 && typeof ev === "number" && Number.isFinite(ev) && ev > 0) {
          expPts.push([cx, yM3(ev), `${d}. ${isEn ? "expected" : "forventet"}: ${fmtDec(ev, 2)} m³`]);
        }
        if (hasDailyCool && typeof cv === "number" && Number.isFinite(cv) && cv > 0) {
          coolPts.push([cx, yC(cv), `${d}. ΔT: ${fmtDec(cv, 1)} °C`]);
        }
      });

      let expLine = "";
      if (expPts.length >= 2) {
        const d = expPts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        expLine = `<path d="${d}" fill="none" stroke="#f59e0b" stroke-width="2.1" stroke-dasharray="5,3" stroke-linecap="round" stroke-linejoin="round" data-role="expected-m3-curve"/>`;
        expPts.forEach(([x, y, tip]) => {
          expLine += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.8" fill="#d97706" stroke="var(--_card-bg, #fff)" stroke-width="1" tabindex="0" data-tip="${esc(tip)}"/>`;
        });
      }
      let coolLine = "";
      if (coolPts.length >= 2) {
        const d = coolPts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        coolLine = `<path d="${d}" fill="none" stroke="#10b981" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>`;
        coolPts.forEach(([x, y, tip]) => {
          coolLine += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.2" fill="#10b981" stroke="var(--_card-bg, #fff)" stroke-width="1" tabindex="0" data-tip="${esc(tip)}"/>`;
        });
      }
      return `<svg viewBox="0 0 ${W} ${H}" class="svg"><defs><linearGradient id="gVol" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#06b6d4"/><stop offset="100%" stop-color="#0284c7"/></linearGradient></defs>${grid}${bars}${expLine}${coolLine}</svg>`;
    }

    _renderTempCorrelationSvg(corr, isEn) {
      const _lang = isEn ? "en" : "da";
      const fmtDec = (n, d = 1) => _fmtDec(n, d, _lang);
      const pts = Array.isArray(corr?.points) ? corr.points : [];
      if (pts.length < 10) return "";
      const fitLine = Array.isArray(corr?.fit_line) ? corr.fit_line : [];
      const W = 540, H = 230, pad = { l: 46, r: 18, t: 26, b: 36 };
      const cw = W - pad.l - pad.r, ch = H - pad.t - pad.b;

      const xs = pts.map((p) => Number(p[1])).filter(Number.isFinite);
      const ys = pts.map((p) => Number(p[2])).filter(Number.isFinite);
      if (!xs.length || !ys.length) return "";
      let minX = Math.floor(Math.min(...xs) - 1);
      let maxX = Math.ceil(Math.max(...xs) + 1);
      if (maxX - minX < 4) {
        minX -= 2;
        maxX += 2;
      }
      const fitInRangeYs = [];
      for (let i = 0; i < fitLine.length; i++) {
        const x = Number(fitLine[i]?.[0]);
        const y = Number(fitLine[i]?.[1]);
        if (Number.isFinite(x) && Number.isFinite(y) && x >= minX && x <= maxX) fitInRangeYs.push(y);
        if (i < fitLine.length - 1) {
          const x2 = Number(fitLine[i + 1]?.[0]);
          const y2 = Number(fitLine[i + 1]?.[1]);
          if (Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(x2) && Number.isFinite(y2) && Math.abs(x2 - x) > 1e-9) {
            for (const bx of [minX, maxX]) {
              const t = (bx - x) / (x2 - x);
              if (t >= 0 && t <= 1) fitInRangeYs.push(y + t * (y2 - y));
            }
          }
        }
      }
      const maxY = Math.max(20, ...ys.map((v) => v * 1.12), ...fitInRangeYs.filter((v) => v >= 0).map((v) => v * 1.08));
      const xPos = (t) => pad.l + ((t - minX) / Math.max(1, maxX - minX)) * cw;
      const yPos = (k) => pad.t + ch - (k / maxY) * ch;
      const clipSeg = (x0, y0, x1, y1, xmin, xmax, ymin, ymax) => {
        const dx = x1 - x0, dy = y1 - y0;
        let t0 = 0, t1 = 1;
        const checks = [[-dx, x0 - xmin], [dx, xmax - x0], [-dy, y0 - ymin], [dy, ymax - y0]];
        for (const [p, q] of checks) {
          if (Math.abs(p) < 1e-12) { if (q < 0) return null; }
          else {
            const r = q / p;
            if (p < 0) { if (r > t1) return null; if (r > t0) t0 = r; }
            else { if (r < t0) return null; if (r < t1) t1 = r; }
          }
        }
        return [x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy];
      };

      let grid = `<text x="${pad.l - 6}" y="13" text-anchor="end" class="ax-unit">kWh</text><text x="${W - pad.r}" y="${H - 4}" text-anchor="end" class="ax-unit">${isEn ? "Outdoor °C" : "Udetemp °C"}</text>`;
      const yStep = niceStep(maxY, 4);
      for (let kv = yStep; kv <= maxY; kv += yStep) {
        const y = yPos(kv);
        grid += `<line x1="${pad.l}" y1="${y}" x2="${W - pad.r}" y2="${y}" stroke="rgba(148,163,184,0.22)" stroke-dasharray="3,3"/>`;
        grid += `<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" class="ax">${Math.round(kv)}</text>`;
      }
      const xStep = niceStep(maxX - minX, 4);
      const firstX = Math.ceil(minX / xStep) * xStep;
      for (let tv = firstX; tv <= maxX; tv += xStep) {
        const x = xPos(tv);
        grid += `<line x1="${x}" y1="${pad.t}" x2="${x}" y2="${pad.t + ch}" stroke="rgba(148,163,184,0.14)" stroke-dasharray="3,3"/>`;
        grid += `<text x="${x}" y="${H - 12}" text-anchor="middle" class="ax">${Math.round(tv)}°</text>`;
      }
      if (17 > minX && 17 < maxX) {
        const x17 = xPos(17);
        grid += `<line x1="${x17}" y1="${pad.t}" x2="${x17}" y2="${pad.t + ch}" stroke="rgba(148,163,184,0.35)" stroke-dasharray="2,3"/>`;
      }

      let trend = "";
      if (corr.reliable && fitLine.length >= 2) {
        const parts = [];
        for (let i = 0; i < fitLine.length - 1; i++) {
          const x0 = Number(fitLine[i]?.[0]), y0 = Number(fitLine[i]?.[1]);
          const x1 = Number(fitLine[i + 1]?.[0]), y1 = Number(fitLine[i + 1]?.[1]);
          if (![x0, y0, x1, y1].every(Number.isFinite)) continue;
          const clipped = clipSeg(x0, y0, x1, y1, minX, maxX, 0, maxY);
          if (clipped) {
            parts.push(`M${xPos(clipped[0]).toFixed(1)},${yPos(clipped[1]).toFixed(1)} L${xPos(clipped[2]).toFixed(1)},${yPos(clipped[3]).toFixed(1)}`);
          }
        }
        if (parts.length) {
          trend = `<defs><clipPath id="kmdTempCorrClip"><rect x="${pad.l}" y="${pad.t}" width="${cw}" height="${ch}"/></clipPath></defs><path d="${parts.join(" ")}" fill="none" stroke="#f97316" stroke-width="2.5" stroke-dasharray="6,4" stroke-linecap="round" clip-path="url(#kmdTempCorrClip)" data-role="temp-corr-line"/>`;
        }
      }
      const evalFit = (t) => {
        if (!corr.reliable || fitLine.length < 2) return null;
        for (let i = 0; i < fitLine.length - 1; i++) {
          const [t0, y0] = fitLine[i];
          const [t1, y1] = fitLine[i + 1];
          if ((t >= t0 && t <= t1) || i === fitLine.length - 2) {
            if (Math.abs(t1 - t0) < 1e-6) return y0;
            return Math.max(0, y0 + ((t - t0) / (t1 - t0)) * (y1 - y0));
          }
        }
        return null;
      };

      let dots = "";
      pts.forEach((pt, idx) => {
        const [dIso, tcRaw, kvRaw] = pt;
        const tc = Number(tcRaw);
        const kv = Number(kvRaw);
        if (!Number.isFinite(tc) || !Number.isFinite(kv)) return;
        const isLast = idx === pts.length - 1;
        const exp = evalFit(tc);
        const dLbl = fmtIsoDay(dIso) || dIso;
        const expTxt = exp !== null ? ` (${isEn ? "exp." : "forv."} ~${fmtDec(exp, 1)} kWh)` : "";
        const lastTxt = isLast ? ` (${isEn ? "latest" : "seneste"})` : "";
        const tip = `${dLbl}${lastTxt}: ${fmtDec(tc, 1)} °C · ${fmtDec(kv, 1)} kWh${expTxt}`;
        dots += isLast
          ? `<circle cx="${xPos(tc).toFixed(1)}" cy="${yPos(kv).toFixed(1)}" r="5.5" fill="#f97316" stroke="var(--_card-bg, #fff)" stroke-width="1.8" tabindex="0" data-tip="${esc(tip)}"/>`
          : `<circle cx="${xPos(tc).toFixed(1)}" cy="${yPos(kv).toFixed(1)}" r="3.8" fill="#38bdf8" fill-opacity="0.82" stroke="var(--_card-bg, #fff)" stroke-width="0.9" tabindex="0" data-tip="${esc(tip)}"/>`;
      });
      return `<svg viewBox="0 0 ${W} ${H}" class="svg">${grid}${trend}${dots}</svg>`;
    }

    _render() {
      if (!this.shadowRoot) return;
      const cfg = this._config || {};
      const lang = cfg.language === "en" ? "en" : "da";
      const isEn = lang === "en";
      const fmtInt = (n) => _fmtInt(n, lang);
      const fmtDec = (n, d = 1) => _fmtDec(n, d, lang);
      const isCompact = cfg.layout === "compact";
      const t = I18N[lang];
      const st = this._resolveEntity();
      const a = st?.attributes || {};
      const now = new Date();
      const calYr = now.getFullYear();
      const bonusT = Number(cfg.bonus_temp ?? a.bonus_temp ?? 30);
      const penaltyT = Number(cfg.penalty_temp ?? a.penalty_temp ?? 40);
      const tariffObj = a.tariff || {};
      const hasExplicitCfgThresholds = (cfg.bonus_temp != null && Number(cfg.bonus_temp) > 0)
        || (cfg.penalty_temp != null && Number(cfg.penalty_temp) > 0);
      const motivationDisabled = tariffObj.disable_motivation === true
        || (
          !hasExplicitCfgThresholds
          && Object.prototype.hasOwnProperty.call(tariffObj, "motivation_mode")
          && tariffObj.motivation_mode == null
          && a.bonus_temp == null
          && a.penalty_temp == null
        );
      const allowBonus = motivationDisabled
        ? false
        : ((cfg.bonus_temp != null && Number(cfg.bonus_temp) > 0)
          ? true
          : (tariffObj.motivation_bonus !== false && bonusT > 0));
      const hasDynamicCurve = Array.isArray(tariffObj.expected_return_by_forward_temp) && tariffObj.expected_return_by_forward_temp.length >= 2;
      const fwdTemp = typeof a.forward_temp === "number" && a.forward_temp > 0 ? a.forward_temp : null;
      const fwdSrc = a.forward_temp_source || tariffObj.forward_temp_source || null;
      const curPrice = a.energy_price_dkk_per_kwh ?? tariffObj.price_dkk_per_kwh ?? "";
      const curMotivPct = tariffObj.motivation_pct_per_k ?? "";
      const curFixedM2 = tariffObj.fixed_fee_dkk_per_m2_year ?? "";
      const curAreaM2 = tariffObj.heated_area_m2 ?? "";
      const curAreaSrc = tariffObj.heated_area_source || null;
      const curFixedFeeSrc = tariffObj.fixed_fee_source || null;
      const curFixedYear = tariffObj.fixed_fee_dkk_per_year ?? "";
      const curAcontoYear = tariffObj.aconto_dkk_per_year ?? "";
      const rawSuggestedFixed = tariffObj.suggested_fixed_fee_dkk_per_year;
      const suggestedFixedYear = (
        typeof rawSuggestedFixed === "number" && Number.isFinite(rawSuggestedFixed) && rawSuggestedFixed > 0
      ) ? rawSuggestedFixed : null;
      const stdFixedTxt = suggestedFixedYear !== null
        ? fmtDec(suggestedFixedYear, suggestedFixedYear % 1 === 0 ? 0 : 2)
        : null;
      const efExpectedRt = typeof a.expected_return_temp === "number" ? a.expected_return_temp : null;
      const singleReturnTarget = !allowBonus || Math.abs(bonusT - penaltyT) < 0.05;

      const ann = a.annual || {};
      const mon = a.monthly || {};
      const dy = a.daily || {};
      const hr = a.hourly || {};
      const rt = a.return_temp || {};
      const rtA = rt.annual || {};
      const coolObj = a.cooling || {};
      const coolA = coolObj.annual || {};
      const wx = a.weather || {};
      const ins = a.insights || {};
      const fc = a.forecast || {};
      const bl = a.billing || {};
      const stl = a.settlement || {};
      const costEst = a.cost_estimate || {};
      const bm = a.benchmark || {};

      // Year selection: never fall back to a hardcoded year (e.g. 2026) and never
      // mislabel previous-year figures as the new calendar year on Jan 1 rollover.
      const displayYr = pickDisplayYear(calYr, ann, mon, rt, coolObj, bl);
      const displayPrevYr = displayYr - 1;
      const curYr = displayYr;
      const prevYr = displayPrevYr;
      const mCur = mon[String(displayYr)] || {};
      const mPrev = mon[String(displayPrevYr)] || {};

      const rtMPick = pickYearMap(rt, "monthly_", displayYr);
      const rtM = rtMPick.map;
      let rtYr = rtMPick.year;
      const rtExpMPick = pickYearMap(rt, "expected_monthly_", rtYr);
      const rtExpM = (cfg.bonus_temp == null && cfg.penalty_temp == null && a.expected_return_auto !== false)
        ? rtExpMPick.map
        : {};
      const expMList = MONTHS.map((m) => rtExpM[m]).filter((v) => typeof v === "number" && v > 0);
      const hasExpMonthly = expMList.length > 0;
      const expMin = hasExpMonthly ? Math.min(...expMList) : null;
      const expMax = hasExpMonthly ? Math.max(...expMList) : null;
      const expRangeTxt = hasExpMonthly && Math.abs(expMax - expMin) >= 0.5
        ? `${fmtDec(expMin, 0)}–${fmtDec(expMax, 0)}°`
        : `${allowBonus ? bonusT : penaltyT}°`;

      // Capability-driven rendering: the integration reports which data the
      // backend actually delivered. Sections without data are hidden (no empty
      // charts, no "–" tiles). Old integrations without the attribute: show all.
      const capList = Array.isArray(a.capabilities) ? a.capabilities : null;
      const has = (c) => (capList ? capList.includes(c) : true);
      const backend = a.backend || "kmd";
      const isKmdBackend = backend === "kmd";
      const hasMitid = capList ? capList.includes("mitid") : backend === "kmd";
      const dataSource = a.data_source || ({ eforsyning: "E|Forsyning", wattson: "Watts On", webtools: "KMD EnergyKey / Webtools", verdo: "Verdo Selvbetjening", forsyningonline: "Forsyning Online" }[backend] || "KMD Easy Energy");
      const loginHow = backend === "wattson"
        ? (isEn ? "Login with your Watts On account (browser login, password is not stored)" : "Login med din Watts On-konto (browser-login, din adgangskode gemmes ikke)")
        : (backend === "webtools"
          ? (isEn ? "Login with username and password from Webtools (no MitID)" : "Login med brugernavn og adgangskode fra Webtools (ingen MitID)")
          : (backend === "verdo"
            ? (isEn ? "Login with email and password from Verdo Self-service (no MitID)" : "Login med e-mail og adgangskode fra Verdo Selvbetjening (ingen MitID)")
            : (backend === "forsyningonline"
              ? (isEn ? "Login with username and password from Forsyning Online (no MitID)" : "Login med brugernavn og adgangskode fra Forsyning Online (ingen MitID)")
              : (isEn ? "Login with consumer number/PIN or email/password" : "Login med forbrugernummer/webpinkode eller e-mail/adgangskode"))));
      const rawStateNum = st && st.state !== "unknown" && st.state !== "unavailable" && st.state !== "" && st.state !== null && st.state !== undefined
        ? Number(st.state)
        : NaN;
      const annCurPick = pickYearVal(ann, displayYr);
      const annCurRaw = annCurPick.value;
      const yCur = (typeof annCurRaw === "number" && Number.isFinite(annCurRaw) && annCurRaw > 0)
        ? annCurRaw
        : (Number.isFinite(rawStateNum) && rawStateNum > 0 ? rawStateNum : 0);
      const yPrev = Number(ann[String(displayPrevYr)] ?? 0);
      const rtMList = MONTHS.map((m) => rtM[m]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const rtAnnPick = pickYearVal(rtA, rtYr);
      const rtAnnVal = Number(rtAnnPick.value ?? 0);
      if (rtMList.length === 0 && rtAnnPick.value !== undefined) rtYr = rtAnnPick.year;
      const rtCur = (Number.isFinite(rtAnnVal) && rtAnnVal > 0)
        ? rtAnnVal
        : (rtMList.length ? rtMList.reduce((s, v) => s + v, 0) / rtMList.length : 0);
      const coolMPick = pickYearMap(coolObj, "monthly_", displayYr);
      const coolM = coolMPick.map;
      let coolYr = coolMPick.year;
      const coolMList = MONTHS.map((m) => coolM[m]).filter((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const coolAnnPick = pickYearVal(coolA, coolYr);
      const coolAnnVal = Number(coolAnnPick.value ?? coolObj.latest ?? 0);
      if (coolMList.length === 0 && coolAnnPick.value !== undefined) coolYr = coolAnnPick.year;
      const coolCur = (Number.isFinite(coolAnnVal) && coolAnnVal > 0)
        ? coolAnnVal
        : (coolMList.length ? coolMList.reduce((s, v) => s + v, 0) / coolMList.length : 0);
      const isCoolingMotivation = tariffObj.motivation_mode === "cooling";
      const tierMaxBelow = Array.isArray(tariffObj.cooling_tiers)
        ? tariffObj.cooling_tiers.reduce((mx, item) => {
            const bc = Number(item?.below_c);
            return Number.isFinite(bc) && bc > mx ? bc : mx;
          }, 0)
        : 0;
      const tariffCoolMin = isCoolingMotivation
        ? (Number(tariffObj.cooling_min_temp) > 0 ? Number(tariffObj.cooling_min_temp) : (tierMaxBelow > 0 ? tierMaxBelow : null))
        : null;
      const tariffCoolHigh = (isCoolingMotivation && tariffObj.motivation_bonus !== false && Number(tariffObj.cooling_bonus_temp) > 0)
        ? Number(tariffObj.cooling_bonus_temp)
        : null;
      const rawCoolLow = coolObj.low_limit ?? tariffCoolMin;
      const rawCoolHigh = coolObj.high_limit ?? tariffCoolHigh;
      const coolLow = (typeof rawCoolLow === "number" && Number.isFinite(rawCoolLow) && rawCoolLow > 0) ? rawCoolLow : null;
      const coolHigh = (typeof rawCoolHigh === "number" && Number.isFinite(rawCoolHigh) && rawCoolHigh > 0) ? rawCoolHigh : null;
      const estMotivKrRaw = costEst.est_annual_bonus_penalty_kr ?? a.est_annual_bonus_penalty_kr ?? a.motivation?.est_annual_bonus_penalty_kr;
      const estMotivKr = (typeof estMotivKrRaw === "number" && Number.isFinite(estMotivKrRaw)) ? estMotivKrRaw : null;
      const marginCRaw = costEst.margin_to_threshold_c ?? a.margin_to_threshold_c ?? rt.margin_to_threshold_c ?? coolObj.margin_to_threshold_c ?? a.motivation?.margin_to_threshold_c;
      const marginC = (typeof marginCRaw === "number" && Number.isFinite(marginCRaw)) ? marginCRaw : null;

      const bmIsM3 = bm.unit === "m³/m²" || bm.normtal_m3_per_m2 != null;
      const bmNormRaw = bmIsM3 ? bm.normtal_m3_per_m2 : bm.normtal_kwh_per_m2;
      const bmRealRaw = bmIsM3 ? bm.realiseret_m3_per_m2 : bm.realiseret_kwh_per_m2;
      const bmNorm = (typeof bmNormRaw === "number" && Number.isFinite(bmNormRaw) && bmNormRaw > 0) ? bmNormRaw : null;
      const bmReal = (typeof bmRealRaw === "number" && Number.isFinite(bmRealRaw) && bmRealRaw > 0) ? bmRealRaw : null;
      const bmUnit = bm.unit || (bmIsM3 ? "m³/m²" : "kWh/m²");

      const expK = Number(fc.expected_kwh ?? 0);
      const budK = Number(fc.budget_kwh ?? 0);
      const fcPct = budK > 0 ? Math.round(((expK - budK) / budK) * 100) : 0;
      const hddMap = ins.kwh_per_hdd || {};
      const hrArr = Array.isArray(hr.kwh) ? hr.kwh : [];
      const hasHourlyKwh = hrArr.some((v) => typeof v === "number" && Number.isFinite(v) && v > 0);
      const hasHourlyRetTemp = Array.isArray(hr.ret_temp) && hr.ret_temp.some((v) => typeof v === "number" && Number.isFinite(v));
      const peakInfo = identifyPeakHours(hrArr);
      const peakHourVal = peakInfo.maxVal || (hrArr.length ? Math.max(...hrArr) : 0);
      const peakHourIdx = peakInfo.maxIdx || (hrArr.length ? hrArr.indexOf(peakHourVal) : 0);
      const minHourVal = peakInfo.minPos || (hrArr.length ? Math.min(...hrArr) : 0);
      const peakLegendTxt = peakInfo.peaks.size > 1
        ? `Peak ${String(peakHourIdx).padStart(2, "0")}:00 (${fmtDec(peakHourVal, 2)} kWh) · ${peakInfo.peaks.size} ${isEn ? "peak hrs" : "spidstimer"}`
        : peakInfo.peaks.size === 1
          ? `Peak ${String(peakHourIdx).padStart(2, "0")}:00 (${fmtDec(peakHourVal, 2)} kWh)`
          : `${isEn ? "No sharp peak" : "Ingen markant spidstime"} (${isEn ? "max" : "maks"} ${fmtDec(peakHourVal, 2)} kWh)`;
      const peakOtherList = peakInfo.peakList.filter((h) => h !== peakHourIdx).map((h) => `${isEn ? "" : "kl. "}${String(h).padStart(2, "0")}:00`);
      const peakInsightSub = peakOtherList.length ? (isEn ? ` (and ${peakOtherList.join(", ")})` : ` (samt ${peakOtherList.join(", ")})`) : "";
      const baseDayKwh = Number(ins.baseload_kwh_mo ?? 0) / 30;
      const rtDist = rtCur > 0 ? rtCur - bonusT : 0;
      const hddEntries = Object.entries(hddMap);
      const hddSummary = hddEntries.length >= 2
        ? (isEn
          ? `${hddEntries[hddEntries.length - 1][0]} is at ${fmtDec(hddEntries[hddEntries.length - 1][1], 2)} kWh/HDD vs. ${fmtDec(hddEntries[hddEntries.length - 2][1], 2)} in ${hddEntries[hddEntries.length - 2][0]}:`
          : `${hddEntries[hddEntries.length - 1][0]} ligger på ${fmtDec(hddEntries[hddEntries.length - 1][1], 2)} kWh/HDD mod ${fmtDec(hddEntries[hddEntries.length - 2][1], 2)} i ${hddEntries[hddEntries.length - 2][0]}:`)
        : (isEn ? "Weather-normalized space heating per degree-day:" : "Vejrkorrigeret rumvarme-forbrug pr. graddag:");

      // Session-based sync: "Sidst synkroniseret" = last MitID sync (no background polling).
      const lastSyncRaw = a.last_sync || a.updated || "";
      const uDate = lastSyncRaw ? new Date(lastSyncRaw) : null;
      const validU = uDate && !Number.isNaN(uDate.getTime());
      const isToday = validU && uDate.toDateString() === now.toDateString();
      const hhmm = validU ? `${String(uDate.getHours()).padStart(2, "0")}:${String(uDate.getMinutes()).padStart(2, "0")}` : "";
      const retrievedLbl = isToday
        ? `${t.last_sync} ${isEn ? "today" : "i dag"} ${hhmm}`
        : validU
          ? `${t.last_sync} ${uDate.getDate()}. ${(MONTHS[uDate.getMonth()] || "").toLowerCase()} ${hhmm}`
          : t.never_synced;
      // Soft weekend reminder (computed by the integration; visual only, no push).
      const syncReminder = Boolean(a.sync_reminder);
      const syncReminderMsg = String(a.sync_reminder_message || "");
      const dayKeys = Object.keys(dy.days || {}).map((k) => parseInt(k, 10)).filter((n) => !Number.isNaN(n));
      const maxDay = dayKeys.length ? Math.max(...dayKeys) : null;
      const moLbl = (dy.month || "").split(" ")[0].slice(0, 3).toLowerCase();
      const isPartial = maxDay !== null && (
        dy.latest_complete === false ||
        (dy.latest_complete === undefined && Number(dy.gennemsnit) > 0 && Number(dy.days[String(maxDay)]) < Number(dy.gennemsnit) * 0.35)
      );
      const freshText = retrievedLbl + (maxDay !== null
        ? (isEn
          ? ` · Data thru ${maxDay} ${moLbl}${isPartial ? " (partial)" : ""}`
          : ` · Data t.o.m. ${maxDay}. ${moLbl}${isPartial ? " (delvis)" : ""}`)
        : "");

      const normPortal = (u) => String(u || "").trim().replace(/\/+$/, "").toLowerCase();
      const rawUtilId = this._selectedUtilId || cfg.utility_id || a.utility_id || "kredslob";
      const rawPortalUrl = cfg.portal_url || a.portal_url || "";
      const portalMatch = (rawUtilId === "eforsyning-custom" || rawUtilId === "webtools-custom" || rawUtilId === "custom") && rawPortalUrl
        ? UTILITIES.find((u) => u.url && normPortal(u.url) === normPortal(rawPortalUrl))
        : null;
      const activeUtilId = portalMatch ? portalMatch.id : rawUtilId;
      const activeUtil = UTILITIES.find((u) => u.id === activeUtilId)
        || (a.utility ? { id: activeUtilId, name: a.utility, city: a.location || "", url: a.portal_url || "", status: a.utility_status || "pending_test", backend } : UTILITIES[0]);
      const activePortalUrl = cfg.portal_url || a.portal_url || activeUtil.url;
      const locName = cfg.location || a.location || activeUtil.city || (isEn ? "Local" : "Lokal");
      const utilStatus = portalMatch
        ? portalMatch.status
        : (activeUtil?.id === activeUtilId && activeUtil?.status === "confirmed"
          ? "confirmed"
          : (a.utility_status || activeUtil.status));
      const statusBadge = utilStatus === "confirmed" ? t.confirmed : t.pending;

      // The MitID wizard only lists KMD utilities (E|Forsyning / Watts On are set up in HA's config flow).
      const kmdUtils = UTILITIES.filter((u) => (u.backend || "kmd") === "kmd");
      const confirmedOpts = kmdUtils.filter((u) => u.status === "confirmed")
        .map((u) => `<option value="${u.id}" ${u.id === activeUtilId ? "selected" : ""}>✅ ${esc(u.name)} (${esc(u.city)})</option>`).join("");
      const pendingOpts = kmdUtils.filter((u) => u.status !== "confirmed")
        .map((u) => `<option value="${u.id}" ${u.id === activeUtilId ? "selected" : ""}>🧪 ${esc(u.name)} (${esc(u.city)})</option>`).join("");

      const statusEnt = cfg.status_entity;
      const legacySyncMsg = statusEnt ? this._hass?.states?.[statusEnt]?.state : "";
      const nativeSyncMsg = a.sync_message || "";
      const syncMsg = nativeSyncMsg || (legacySyncMsg && legacySyncMsg !== "unknown" && legacySyncMsg !== "unavailable" ? legacySyncMsg : "");
      const hasSyncMsg = Boolean(syncMsg);
      const otpCode = this._mitidOtp || "";
      const qrSvg = this._mitidQr || "";
      const hasMitidUser = Boolean(a.has_mitid_username);
      const mitidMasked = a.mitid_username_masked || "";
      const notifySvc = String(this._wizNotify ?? (a.notify_service || "")).replace(/^notify\./, "").trim();
      const rawNotify = Object.keys(this._hass?.services?.notify || {})
        .filter((s) => !["persistent_notification", "send_message", "notify"].includes(s));
      const mobileNotify = rawNotify.filter((s) => s.startsWith("mobile_app_")).sort();
      const otherNotify = rawNotify.filter((s) => !s.startsWith("mobile_app_")).sort();
      const allNotifyIds = [...mobileNotify, ...otherNotify];
      const isCustomNotify = Boolean(this._wizNotifyCustom) || (Boolean(notifySvc) && !allNotifyIds.includes(notifySvc));
      const fmtMobileLabel = (s) => `📱 ${s.slice("mobile_app_".length).replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())} (${s})`;
      const mobileNotifyOpts = mobileNotify
        .map((s) => `<option value="${esc(s)}" ${!isCustomNotify && s === notifySvc ? "selected" : ""}>${esc(fmtMobileLabel(s))}</option>`).join("");
      const otherNotifyOpts = otherNotify
        .map((s) => `<option value="${esc(s)}" ${!isCustomNotify && s === notifySvc ? "selected" : ""}>🔔 ${esc(s)}</option>`).join("");
      const notifySelectHtml = `
        <select id="notifySel" aria-label="${isEn ? "Select notify service" : "Vælg notify-tjeneste"}">
          <option value="" ${!isCustomNotify && !notifySvc ? "selected" : ""}>${isEn ? "— No mobile push (HA notification only) —" : "— Ingen mobil-push (kun notifikation i HA) —"}</option>
          ${mobileNotifyOpts ? `<optgroup label="${isEn ? "📱 Phones (Home Assistant App)" : "📱 Telefoner (Home Assistant App)"}">${mobileNotifyOpts}</optgroup>` : ""}
          ${otherNotifyOpts ? `<optgroup label="${isEn ? "🔔 Other notify services" : "🔔 Øvrige notify-tjenester"}">${otherNotifyOpts}</optgroup>` : ""}
          <option value="__custom__" ${isCustomNotify ? "selected" : ""}>${isEn ? "✏️ Other (enter manually)…" : "✏️ Andet (indtast manuelt)…"}</option>
        </select>
        ${isCustomNotify ? `<input id="notifyInput" aria-label="${isEn ? "Custom notify service" : "Brugerdefineret notify-tjeneste"}" value="${esc(notifySvc)}" placeholder="${isEn ? "e.g. mobile_app_my_phone" : "f.eks. mobile_app_min_telefon"}" style="margin-top:6px" />` : ""}`;
      const hasData = Boolean(
        st && (Object.keys(ann).length > 0 || Object.keys(mon).length > 0 || Object.keys(dy.days || {}).length > 0)
      );
      const isAdmin = this._hass?.user?.is_admin !== false;
      const isInitialSetup = !hasData || a.initial_setup_complete === false;
      const showOnboarding = isInitialSetup || (isAdmin && Boolean(this._setupOpen));

      const latestReading = a.latest_reading || {};
      const dm3 = a.daily_m3 || {};
      const dailyCorr = ins.daily_temp_corr || null;

      const showYtdKpi = yCur > 0 || (typeof annCurRaw === "number" && Number.isFinite(annCurRaw) && annCurRaw >= 0);
      const showReturnTempKpi = has("temperatures") && rtCur > 0;
      const showCoolingKpi = has("cooling") && coolCur > 0;
      const showForecastKpi = has("forecast") && Number.isFinite(expK) && expK > 0;
      const billPick = pickYearVal(bl, displayYr, "total_", "_kr");
      const billTotalRaw = billPick.value;
      const billYr = billPick.year;
      const hasBillTotal = typeof billTotalRaw === "number" && Number.isFinite(billTotalRaw);
      const hasSaldo = typeof bl.saldo_kr === "number" && Number.isFinite(bl.saldo_kr);
      const showBillingKpi = has("billing") && (hasBillTotal || hasSaldo);
      const hasSettlementKpi = has("settlement") && typeof stl.remaining_dkk === "number" && Number.isFinite(stl.remaining_dkk);
      const showKpisRow = showYtdKpi || showReturnTempKpi || showCoolingKpi || showForecastKpi || showBillingKpi || hasSettlementKpi;

      const showMonthlyChart = has("monthly") && MONTHS.some((m) => typeof mCur[m] === "number" || typeof mPrev[m] === "number");
      const mCurHasTemp = MONTHS.some((_, i) => typeof (wx.monthly_temp || {})[`${curYr}-${String(i + 1).padStart(2, "0")}`] === "number");
      const mPrevTempCount = MONTHS.filter((_, i) => typeof (wx.monthly_temp || {})[`${prevYr}-${String(i + 1).padStart(2, "0")}`] === "number").length;
      const mPrevHasTemp = mPrevTempCount > 1;
      const showReturnTempChart = has("temperatures") && rtMList.length > 0;
      const showCoolingChart = has("cooling") && !showReturnTempChart && coolMList.length > 0;

      const rtFwdMPick = pickYearMap(rt, "forward_monthly_", rtYr);
      const rtFwdM = rtFwdMPick.map;
      const pairedTempMonths = MONTHS.filter((m) => typeof rtFwdM[m] === "number" && rtFwdM[m] > 0 && typeof rtM[m] === "number" && rtM[m] > 0);
      const partialDayNum = (dy?.latest_complete === false && dy?.latest_date)
        ? String(parseInt(String(dy.latest_date).slice(8, 10), 10))
        : null;
      const rtDailyFwd = rt.daily_forward || {};
      const rtDailyRet = rt.daily_return || {};
      const rtDailyExp = (cfg.bonus_temp == null && cfg.penalty_temp == null && a.expected_return_auto !== false)
        ? (rt.daily_expected || {})
        : {};
      const pairedTempDays = Object.keys(rtDailyFwd)
        .filter((d) => d !== partialDayNum && typeof rtDailyFwd[d] === "number" && rtDailyFwd[d] > 0 && typeof rtDailyRet[d] === "number" && rtDailyRet[d] > 0)
        .sort((aKey, bKey) => Number(aKey) - Number(bKey));
      const tempProfileMode = pairedTempMonths.length >= 2 ? "monthly" : (pairedTempDays.length >= 2 ? "daily" : null);
      const showTempProfileChart = has("forward_temp") && (has("temperatures") || has("cooling")) && tempProfileMode !== null;

      const showHourlyChart = has("hourly") && hasHourlyKwh;
      const dailyCleanEntries = has("daily") ? this._cleanDailyEntries(dy) : [];
      const showDailyChart = has("daily") && dailyCleanEntries.length > 0;
      const dailyHasExpected = showDailyChart && dailyCleanEntries.filter(([d]) => typeof dy?.expected_days?.[String(d)] === "number" && dy.expected_days[String(d)] > 0).length >= 2;
      const hasDailyMtd = dailyCleanEntries.length > 0 || (typeof dy?.gennemsnit === "number" && Number.isFinite(dy.gennemsnit) && dy.gennemsnit > 0);
      const mtdYtdBars = (has("daily") && hasDailyMtd) ? this._computeMtdYtdBars(ann, mPrev, dy, curYr, prevYr, isEn) : [];
      const showMtdYtdChart = has("daily") && hasDailyMtd && mtdYtdBars.length > 0;
      const dailyYmPrefix = (dy?.latest_date || new Date().toISOString().slice(0, 7)).slice(0, 7);
      const dCurHasTemp = dailyCleanEntries.some(([d]) => typeof (wx.daily_temp || {})[`${dailyYmPrefix}-${String(d).padStart(2, "0")}`] === "number");

      const dm3Days = dm3.days || {};
      const cleanM3Entries = has("volume")
        ? Object.keys(dm3Days)
            .filter((k) => k !== partialDayNum)
            .map((k) => [parseInt(k, 10), dm3Days[k]])
            .filter(([d, v]) => !Number.isNaN(d) && typeof v === "number" && Number.isFinite(v) && v >= 0)
            .sort((aKey, bKey) => aKey[0] - bKey[0])
        : [];
      const showDailyVolumeChart = has("volume") && cleanM3Entries.length >= 2 && cleanM3Entries.some(([, v]) => v > 0);
      const dailyVolHasExp = showDailyVolumeChart && cleanM3Entries.filter(([d]) => typeof dm3?.expected_days?.[String(d)] === "number" && dm3.expected_days[String(d)] > 0).length >= 2;
      const coolDailyDays = coolObj.daily_days || {};
      const dailyVolHasCool = showDailyVolumeChart && cleanM3Entries.filter(([d]) => typeof coolDailyDays[String(d)] === "number" && coolDailyDays[String(d)] > 0).length >= 2;

      const showTempCorrChart = has("daily") && Boolean(dailyCorr && Array.isArray(dailyCorr.points) && dailyCorr.points.length >= 10);

      const chartCount = [
        showMonthlyChart,
        showReturnTempChart,
        showCoolingChart,
        showTempProfileChart,
        showHourlyChart,
        showMtdYtdChart,
        showDailyVolumeChart,
        showTempCorrChart,
        showDailyChart,
      ].filter(Boolean).length;
      const isDesktopWide = this._isDesktopWide();
      this._lastDesktopWide = isDesktopWide;
      const wideDaily = chartCount % 2 === 1 && isDesktopWide;

      const showInsTempCorr = (has("monthly") && (ins.temp_r2_pct != null || ins.baseload_kwh_mo != null)) || (has("daily") && Boolean(dailyCorr && dailyCorr.days >= 10));
      const showInsHourly = showHourlyChart;
      const showInsReturnTemp = showReturnTempKpi;
      const showInsCooling = showCoolingKpi && !showInsReturnTemp;
      const showInsBenchmark = has("benchmark") && (bmNorm !== null || bm.insufficient_data === true);
      const showInsHdd = hddEntries.length > 0;
      const showInsightsPanel = showInsTempCorr || showInsHourly || showInsReturnTemp || showInsCooling || showInsBenchmark || showInsHdd;

      const wizPortalUrl = this._wizPortalUrl ?? activePortalUrl;
      const wizLocation = this._wizLocation ?? locName;
      const wizBonus = this._wizBonus ?? bonusT;
      const wizPenalty = this._wizPenalty ?? penaltyT;
      const wizDisableMotiv = this._wizDisableMotiv ?? (tariffObj.disable_motivation === true);
      const wizForward = this._wizForward ?? (fwdSrc === "manual" && fwdTemp !== null ? fwdTemp : "");
      const wizPrice = this._wizPrice ?? (curPrice !== "" && curPrice !== null ? curPrice : "");
      const wizMotivPct = this._wizMotivPct ?? (curMotivPct !== "" && curMotivPct !== null ? curMotivPct : "");
      const wizFixedM2 = this._wizFixedM2 ?? (curFixedM2 !== "" && curFixedM2 !== null ? curFixedM2 : "");
      const wizAreaM2 = this._wizAreaM2 ?? (curAreaSrc !== "portal" && curAreaM2 !== "" && curAreaM2 !== null ? curAreaM2 : "");
      const areaM2Placeholder = (curAreaSrc === "portal" && curAreaM2 !== "" && curAreaM2 !== null)
        ? (isEn ? `Auto (${fmtDec(curAreaM2, Number(curAreaM2) % 1 === 0 ? 0 : 1)} m² from utility)` : `Auto (${fmtDec(curAreaM2, Number(curAreaM2) % 1 === 0 ? 0 : 1)} m² fra værket)`)
        : (isEn ? "e.g. 162" : "f.eks. 162");
      const wizFixedYear = this._wizFixedYear ?? (curFixedYear !== "" && curFixedYear !== null ? curFixedYear : "");
      const wizAcontoYear = this._wizAcontoYear ?? (curAcontoYear !== "" && curAcontoYear !== null ? curAcontoYear : "");
      const wizEfPrice = this._wizEfPrice ?? wizPrice;
      const autoExpectedRt = a.expected_return_auto !== false && (efExpectedRt !== null || hasDynamicCurve);
      const defaultEfBonus = autoExpectedRt ? "" : (allowBonus ? bonusT : "");
      const defaultEfPenalty = autoExpectedRt ? "" : (allowBonus && singleReturnTarget ? "" : penaltyT);
      const wizEfBonus = this._wizEfBonus ?? defaultEfBonus;
      const wizEfPenalty = this._wizEfPenalty ?? defaultEfPenalty;
      const wizEfMotivPct = this._wizEfMotivPct ?? wizMotivPct;
      const wizEfDisableMotiv = this._wizEfDisableMotiv ?? (tariffObj.disable_motivation === true);
      const efPenaltyOnly = !allowBonus && !autoExpectedRt && !wizEfDisableMotiv;
      const wizEfForward = this._wizEfForward ?? (fwdSrc === "manual" && fwdTemp !== null ? fwdTemp : "");
      const wizEfFixedM2 = this._wizEfFixedM2 ?? wizFixedM2;
      const wizEfAreaM2 = this._wizEfAreaM2 ?? wizAreaM2;
      const wizEfFixedYear = this._wizEfFixedYear ?? wizFixedYear;
      const wizEfAcontoYear = this._wizEfAcontoYear ?? wizAcontoYear;
      const mitidLiveBox = !hasMitid ? "" : otpCode
        ? `<div class="mitid-box otp" role="region" aria-live="polite"><div>🔑 ${isEn ? "Enter this 4-digit one-time code in the MitID app:" : "Indtast denne 4-cifrede engangskode i MitID-appen:"}</div><div class="otp-digits">${esc(otpCode.split("").join(" "))}</div></div>`
        : (qrSvg ? `<div class="mitid-box qr" role="region" aria-live="polite"><div>📲 ${isEn ? "Scan the QR code with the MitID app on your phone:" : "Scan QR-koden med MitID-appen på din telefon:"}</div><div class="qr-wrap"><img id="mitidQrImg" src="${esc(this._qrDataUrl((this._mitidQrFrames || [])[this._mitidQrIdx || 0] || qrSvg))}" alt="${isEn ? "MitID QR code" : "MitID QR-kode"}" /></div><div class="qr-hint">${isEn ? "The code rotates every second — hold your phone steady in front of the screen. If you are on the same phone as the MitID app, enable one-time codes in MitID (Menu → Approve with QR or one-time codes → One-time codes)." : "Koden skifter hvert sekund — hold telefonen roligt foran skærmen. Står kortet på samme telefon som MitID-appen, kan QR-koden ikke scannes — slå i stedet engangskoder til i MitID-appen (Menu → Godkend med QR- eller engangskoder → Engangskoder)."}</div></div>` : "");

      const isSensorUnavailable = Boolean(st && (st.state === "unavailable" || st.state === "unknown"));
      // Dynamic Mushroom-style banner state
      let bannerIcon = isToday ? "✓" : "↻";
      let bannerTone = isToday ? "ok" : "orange";
      let bannerTitle = isToday
        ? (isEn ? `${activeUtil.name} District Heating · Synced today` : `${activeUtil.name} Fjernvarme · Synkroniseret i dag`)
        : (hasMitid
          ? (isEn ? "Sync district heating (MitID)" : "Synkroniser fjernvarme (MitID)")
          : (isEn ? "Sync district heating" : "Synkroniser fjernvarme"));
      let bannerSub = `${freshText} · ${isEn ? "Tap to sync" : "Tryk for at synkronisere"}`;
      if (isSensorUnavailable) {
        bannerIcon = "!";
        bannerTone = "amber";
        bannerTitle = st.state === "unavailable"
          ? (isEn ? `${activeUtil.name} · Sensor unavailable` : `${activeUtil.name} · Sensor utilgængelig`)
          : (isEn ? `${activeUtil.name} · Sensor state unknown` : `${activeUtil.name} · Sensorstatus ukendt`);
        bannerSub = isEn
          ? `Showing last known data (${freshText}) · Tap to sync`
          : `Viser senest kendte data (${freshText}) · Tryk for at synkronisere`;
      }
      if (hasSyncMsg) {
        if (syncMsg.startsWith("Fejl") || syncMsg.startsWith("Error")) {
          bannerIcon = "!";
          bannerTone = "red";
          bannerTitle = isEn ? "District heating sync failed" : "Fjernvarme sync fejlede";
          bannerSub = syncMsg;
        } else if (hasMitid && syncMsg.includes("MitID")) {
          bannerIcon = "🔑";
          bannerTone = "blue";
          bannerTitle = isEn ? "Waiting for MitID approval…" : "Venter på MitID-godkendelse…";
          bannerSub = syncMsg;
        } else {
          bannerIcon = "⟳";
          bannerTone = "amber";
          bannerTitle = isEn ? "Syncing district heating…" : "Synkroniserer fjernvarme…";
          bannerSub = syncMsg;
        }
      }
      // Friendly, non-invasive weekend nudge: a calm info chip next to the
      // Synkroniser button (never red/error styling, no notification).
      const autoIv = Number(a.auto_sync_interval_hours);
      const autoHour = a.auto_sync
        ? (Number.isFinite(autoIv) && autoIv === 1
          ? (isEn ? " · auto-syncs every hour (approx. :17)" : " · synkroniseres automatisk hver time (ca. :17)")
          : (Number.isFinite(autoIv) && autoIv > 1 && autoIv < 24
            ? (isEn ? ` · auto-syncs every ${autoIv} hours (approx. :17)` : ` · synkroniseres automatisk hver ${autoIv}. time (ca. :17)`)
            : (a.auto_sync_hour !== null && a.auto_sync_hour !== undefined
              ? (isEn ? ` · auto-syncs daily around ${String(a.auto_sync_hour).padStart(2, "0")}:17` : ` · synkroniseres automatisk dagligt ca. kl. ${String(a.auto_sync_hour).padStart(2, "0")}:17`)
              : "")))
        : "";
      const autoFreqLabel = Number.isFinite(autoIv) && autoIv === 1
        ? (isEn ? "every hour" : "hver time")
        : (Number.isFinite(autoIv) && autoIv > 1 && autoIv < 24
          ? (isEn ? `every ${autoIv} hours` : `hver ${autoIv}. time`)
          : (isEn ? "daily" : "hver dag"));
      const wattsonExpTag = isEn
        ? (backend === "wattson" ? " · experimental" : "")
        : (backend === "wattson" ? " · eksperimentel" : "");
      const sourceNote = backend !== "kmd"
        ? `<div class="src-note">ℹ️ ${isEn ? "Data from" : "Data fra"} ${esc(dataSource)}${has("hourly") ? "" : (isEn ? " · daily readings" : " · daglige aflæsninger")}${esc(autoHour)}${wattsonExpTag}</div>`
        : "";
      // Subtle source line; only where outdoor temperatures are actually used.
      const wxHasTemps = Object.keys(wx.monthly_temp || {}).length > 0 || Object.keys(wx.daily_temp || {}).length > 0;
      const tempTxt = (has("monthly") || has("daily")) && wxHasTemps ? outdoorTempText(a, lang) : "";
      const tempSourceNote = tempTxt ? `<div class="src-note temp-src" data-section="temp-source">🌡️ ${esc(tempTxt)}</div>` : "";
      const feedbackFooter = `
            <div class="fb-foot">
              <span>📣 ${isEn ? `<b>Utility feedback:</b> Does <b>${esc(activeUtil.name)}</b> work (no personal data)?` : `<b>Feedback om værker:</b> Virker <b>${esc(activeUtil.name)}</b> (uden persondata)?`}</span>
              <div class="bn-btns">
                <button class="btn primary" id="obFbGithubBtn">${isEn ? "✅ Confirm utility on GitHub ↗" : "✅ Bekræft værk på GitHub ↗"}</button>
                <button class="btn" id="obFbIssueBtn">${isEn ? "🐞 Report issue ↗" : "🐞 Fejlmeld værk ↗"}</button>
                <button class="btn" id="obFbCopyBtn">${this._fbCopied ? (isEn ? "✅ Copied!" : "✅ Kopieret!") : (isEn ? "📋 Copy technical report" : "📋 Kopiér teknisk rapport")}</button>
              </div>
            </div>`;
      const slugEntryId = a.entry_id ? String(a.entry_id).toLowerCase().replace(/[^a-z0-9_]/g, "_") : "";
      const energyStatId = a.energy_statistic_id || (slugEntryId ? `kmd_easy_energy:energy_${slugEntryId}` : "");
      const costStatId = has("cost") ? (a.cost_statistic_id || (slugEntryId ? `kmd_easy_energy:cost_${slugEntryId}` : "")) : "";
      const rawMonthlyFeeEnt = this._findRelatedEntity(st, ["monthly_fixed_fee", "fast_manedsbidrag"]);
      const rawAnnualFeeEnt = this._findRelatedEntity(st, ["annual_fixed_fee", "fast_arsbidrag"]);
      const monthlyFeeEnt = rawMonthlyFeeEnt && rawMonthlyFeeEnt !== st?.entity_id ? rawMonthlyFeeEnt : "";
      const annualFeeEnt = rawAnnualFeeEnt && rawAnnualFeeEnt !== st?.entity_id ? rawAnnualFeeEnt : "";
      const hasFixedFeeVal = Number(tariffObj.annual_fixed_fee_dkk) > 0;
      const fixedFeeNoteEn = hasFixedFeeVal ? "" : " <i>(fill in heated area / subscription above)</i>";
      const fixedFeeNoteDa = hasFixedFeeVal ? "" : " <i>(udfyld boligareal / abonnement ovenfor)</i>";
      const energyDashGuide = (!isInitialSetup && energyStatId) ? `
            <details class="ob-manual" data-section="energy-dashboard-guide">
              <summary>${isEn ? "⚡ Home Assistant Energy Dashboard (Heat · HA 2027.1+)" : "⚡ Home Assistant Energi-dashboard (Fjernvarme · HA 2027.1+)"}</summary>
              <div class="ob-note" style="margin:8px 0">
                ${isEn
                  ? `Add these sources under <b>Settings → Dashboards → Energy → Heat</b>:<br/>
                  • <b>Heat consumption (kWh):</b> <code>${esc(energyStatId)}</code><br/>
                  ${costStatId ? `• <b>Total variable costs (DKK):</b> <code>${esc(costStatId)}</code><br/>` : ""}
                  ${monthlyFeeEnt || annualFeeEnt ? `• <b>Fixed costs:</b> ${monthlyFeeEnt ? `<code>${esc(monthlyFeeEnt)}</code> (DKK/month)` : ""}${monthlyFeeEnt && annualFeeEnt ? " / " : ""}${annualFeeEnt ? `<code>${esc(annualFeeEnt)}</code> (DKK/year)` : ""}${fixedFeeNoteEn}<br/>` : ""}
                  <i>Using the legacy Gas workaround? Accept the HA 2027.1 Repair to migrate history to Heat.</i>`
                  : `Tilføj disse kilder under <b>Indstillinger → Dashboards → Energi → Varme (Heat)</b>:<br/>
                  • <b>Varmeforbrug (kWh):</b> <code>${esc(energyStatId)}</code><br/>
                  ${costStatId ? `• <b>Samlede variable omkostninger (DKK):</b> <code>${esc(costStatId)}</code><br/>` : ""}
                  ${monthlyFeeEnt || annualFeeEnt ? `• <b>Faste omkostninger:</b> ${monthlyFeeEnt ? `<code>${esc(monthlyFeeEnt)}</code> (DKK/month)` : ""}${monthlyFeeEnt && annualFeeEnt ? " / " : ""}${annualFeeEnt ? `<code>${esc(annualFeeEnt)}</code> (DKK/year)` : ""}${fixedFeeNoteDa}<br/>` : ""}
                  <i>Bruger du stadig Gas-løsningen? Godkend HA 2027.1-reparationen for at flytte historik til Varme.</i>`}
                <div class="tb-actions" style="margin-top:8px">
                  <button type="button" class="btn" data-nav="/energy/heat">🔥 ${isEn ? "Open Heat tab" : "Åbn Varme-fane"}</button>
                  <button type="button" class="btn" data-nav="/config/energy">⚙️ ${isEn ? "Energy settings" : "Energi-indstillinger"}</button>
                </div>
              </div>
            </details>` : "";
      const efOnboard = `
          <div class="onboard" id="onboardCard"${!isInitialSetup ? ` role="dialog" aria-modal="true" tabindex="-1" aria-label="${esc(isEn ? "Utility settings" : "Værk & indstillinger")}"` : ""}>
            <div class="ob-head">
              <div class="tb-left">
                <span class="tb-title">🔥 ${esc(activeUtil.name)} — ${esc(dataSource)}</span>
                <span class="badge ${utilStatus === "confirmed" ? "ok" : "warn"}">${esc(statusBadge)}</span>
              </div>
              <div class="bn-btns">
                ${!isInitialSetup ? `<button class="btn" id="closeSetupBtn" aria-label="${isEn ? "Close settings" : "Luk indstillinger"}">✕ ${isEn ? "Close" : "Luk"}</button>` : ""}
              </div>
            </div>
            <div class="ob-note">${isEn
              ? `Data from ${esc(dataSource)}. ${esc(loginHow)} is configured in Home Assistant (Settings → Devices &amp; services). Press <b>🔄 Fetch data now</b> to sync${autoHour ? `; data is also fetched automatically ${esc(autoFreqLabel)}` : ""}.`
              : `Data fra ${esc(dataSource)}. ${esc(loginHow)} er sat op i Home Assistant (Indstillinger → Enheder &amp; tjenester). Tryk <b>🔄 Hent data nu</b> for synkronisering${autoHour ? `; der hentes også automatisk ${esc(autoFreqLabel)}` : ""}.`}</div>
            ${(hasSyncMsg || this._startingSync) ? `<div class="ob-live ${hasSyncMsg && (syncMsg.startsWith("Fejl") || syncMsg.startsWith("Error")) ? "red" : ""}">📡 ${esc(hasSyncMsg ? syncMsg : (isEn ? "Fetching data…" : "Henter data…"))}</div>` : ""}
            <div class="tb-actions">
              <button class="btn primary" id="efSyncBtn">${isEn ? "🔄 Fetch data now" : "🔄 Hent data nu"}</button>
            </div>
            <details class="ob-manual" ${!isInitialSetup ? "open" : ""}>
              <summary>${isEn ? "⚙️ Optional: Customize heat price (DKK/kWh) &amp; expected return temp" : "⚙️ Valgfrit: Tilpas varmepris (kr./kWh) &amp; forventet returtemperatur"}</summary>
              <div style="display:flex;flex-direction:column;gap:10px;margin-top:8px">
                <div class="ob-note">${isEn
                  ? `Fill in only if you want estimated consumption in <b>DKK</b> or to override ${backend === "eforsyning" ? "utility / E|Forsyning" : "default"} return thresholds (<code>0</code> = automatic).`
                  : `Udfyld kun hvis du vil se estimeret forbrug i <b>kr./øre</b> eller overstyre ${backend === "eforsyning" ? "værkets / E|Forsynings" : "standard"} returgrænser (<code>0</code> = automatisk).`}</div>
                <div class="ob-grid">
                  <label class="ob-field" style="grid-column:1 / -1;flex-direction:row;align-items:center;gap:8px;min-height:44px;cursor:pointer">
                    <input id="efDisableMotivInput" type="checkbox" style="width:20px;height:20px;min-height:20px;flex:0 0 auto" ${wizEfDisableMotiv ? "checked" : ""} />
                    <span>${esc(isEn ? "No motivation tariff (e.g. Model A / subscription without return-temp fee)" : "Ingen motivationstarif (f.eks. A-model / abonnement uden afkølingskrav)")}</span>
                  </label>
                  <label class="ob-field">${isEn ? "Heat price incl. VAT (DKK/kWh)" : "Varmepris inkl. moms (kr./kWh)"}
                    <input id="efPriceInput" type="number" step="0.001" value="${esc(wizEfPrice)}" placeholder="${isEn ? "e.g. 0.705" : "f.eks. 0.705"}" />
                  </label>
                  <label class="ob-field">${isEn ? "Motivation (% per °C)" : "Motivation (% pr. °C)"}
                    <input id="efMotivPctInput" type="number" step="0.1" value="${esc(wizEfMotivPct)}" placeholder="${isEn ? "e.g. 1" : "f.eks. 1"}" ${wizEfDisableMotiv ? "disabled" : ""} />
                  </label>
                  <div class="ob-field">
                    <label for="efBonusInput">${efPenaltyOnly ? (isEn ? "Bonus threshold (°C — optional, utility has no bonus)" : "Bonusgrænse (°C — valgfrit, værket giver ikke bonus)") : (isEn ? "Expected return / Bonus (°C)" : "Forventet retur / Bonus (°C)")}</label>
                    <input id="efBonusInput" type="number" step="0.5" value="${esc(wizEfBonus)}" placeholder="${efPenaltyOnly ? (isEn ? "No bonus (leave empty)" : "Ingen bonus (lad stå tom)") : (autoExpectedRt && efExpectedRt !== null ? `Auto (${fmtDec(efExpectedRt, 1)} °C ${isEn ? "from" : "fra"} ${backend === "eforsyning" ? "E|Forsyning" : (isEn ? "supply" : "fremløb")})` : (backend === "eforsyning" ? (isEn ? "Auto from E|Forsyning" : "Auto fra E|Forsyning") : (isEn ? "e.g. 37" : "f.eks. 37")))}" ${wizEfDisableMotiv ? "disabled" : ""} />
                    ${(!wizEfDisableMotiv && a.expected_return_auto === false && (efExpectedRt !== null || hasDynamicCurve)) ? `<button type="button" class="link-btn" id="resetEfAutoRetBtn" style="align-self:flex-start;font-size:11px">↳ ${isEn ? `Use automatic expected return (${backend === "eforsyning" ? "E|Forsyning" : "supply"}, 0)` : `Brug automatisk forventet retur (${backend === "eforsyning" ? "E|Forsyning" : "fremløb"}, 0)`}</button>` : ""}
                  </div>
                  <label class="ob-field">${isEn ? "Penalty threshold (°C, empty = same)" : "Gebyrgrænse (°C, tom = samme)"}
                    <input id="efPenaltyInput" type="number" step="0.5" value="${esc(wizEfPenalty)}" placeholder="${allowBonus ? (isEn ? "Same as expected return" : "Samme som forventet retur") : (!hasDynamicCurve && Number.isFinite(penaltyT) && penaltyT > 0 ? `Auto (${penaltyT} °C)` : (isEn ? "Auto from supply" : "Auto fra fremløb"))}" ${wizEfDisableMotiv ? "disabled" : ""} />
                  </label>
                  ${(hasDynamicCurve || fwdTemp !== null) ? `<label class="ob-field">${isEn ? "Supply temperature (°C, 0 = auto)" : "Fremløbstemperatur (°C, 0 = auto)"}
                    <input id="efForwardInput" type="number" step="0.5" value="${esc(wizEfForward)}" placeholder="${fwdTemp !== null && fwdSrc === "meter" ? `Auto (${fmtDec(fwdTemp)} °C ${isEn ? "from meter" : "fra måler"})` : (isEn ? "e.g. 65 (0 = auto)" : "f.eks. 65 (0 = auto)")}" />
                  </label>` : ""}
                  <label class="ob-field">${isEn ? "Fixed fee incl. VAT (DKK/m²/yr)" : "Abonnement inkl. moms (kr./m²/år)"}
                    <input id="efFixedM2Input" type="number" step="0.01" value="${esc(wizEfFixedM2)}" placeholder="${isEn ? "e.g. 33.75 (0 = default)" : "f.eks. 33.75 (0 = standard)"}" />
                  </label>
                  <label class="ob-field">${isEn ? "Heated area (m²)" : "Boligareal (m²)"}
                    <input id="efAreaM2Input" type="number" step="1" value="${esc(wizEfAreaM2)}" placeholder="${esc(areaM2Placeholder)}" />
                  </label>
                  <div class="ob-field">
                    <label for="efFixedYearInput">${isEn ? "Annual fixed / meter fee (DKK/yr)" : "Fast årsabonnement / målerbidrag (kr./år)"}</label>
                    <input id="efFixedYearInput" type="number" step="0.01" value="${esc(wizEfFixedYear)}" placeholder="${stdFixedTxt !== null ? (isEn ? `Default ${stdFixedTxt} DKK/yr (optional)` : `Standard ${stdFixedTxt} kr./år (valgfri)`) : (isEn ? "e.g. 787.5 (0 = none)" : "f.eks. 787.5 (0 = ingen)")}" />
                    ${(suggestedFixedYear !== null && !(Number(curFixedYear) > 0)) ? `<button type="button" class="link-btn" id="useEfStdFixedYearBtn" style="align-self:flex-start;font-size:11px">↳ ${isEn ? `Use default (${esc(stdFixedTxt)} DKK/yr)` : `Brug standard (${esc(stdFixedTxt)} kr./år)`}</button>` : ""}
                  </div>
                  <div class="ob-field">
                    <label for="efAcontoYearInput">${backend === "eforsyning" ? (isEn ? "Annual heating aconto incl. VAT (DKK/yr — 0 = auto from E|Forsyning)" : "Årlig varme-aconto inkl. moms (kr./år — 0 = auto fra E|Forsyning)") : (isEn ? "Annual heating aconto incl. VAT (DKK/yr — annual Jan 1–Dec 31 billing only)" : "Årlig varme-aconto inkl. moms (kr./år — kun årsafregning 1/1–31/12)")}</label>
                    <input id="efAcontoYearInput" type="number" step="1" value="${esc(wizEfAcontoYear)}" placeholder="${backend === "eforsyning" ? (typeof stl.aconto_total_dkk === "number" && stl.aconto_total_dkk > 0 ? `Auto (${fmtInt(stl.aconto_total_dkk)} ${isEn ? "DKK/yr from E|Forsyning" : "kr./år fra E|Forsyning"})` : (isEn ? "Fetched automatically on sync (0 = auto)" : "Hentes automatisk ved sync (0 = auto)")) : (isEn ? "e.g. 12000 (requires fixed fees, 0 = hide)" : "f.eks. 12000 (kræver faste bidrag, 0 = skjul)")}" />
                    ${(backend === "eforsyning" && Number(curAcontoYear) > 0) ? `<button type="button" class="link-btn" id="resetEfAutoAcontoBtn" style="align-self:flex-start;font-size:11px">↳ ${isEn ? "Use automatic aconto from E|Forsyning (0)" : "Brug automatisk aconto fra E|Forsyning (0)"}</button>` : ""}
                  </div>
                </div>
                <div class="tb-actions">
                  <button class="btn" id="saveTariffBtn">${isEn ? "💾 Save price &amp; return limits" : "💾 Gem pris &amp; returkrav"}</button>
                </div>
              </div>
            </details>${energyDashGuide}${feedbackFooter}
          </div>`;
      const syncNudge = (syncReminder && !hasSyncMsg && syncReminderMsg)
        ? `<div class="sync-nudge" role="status"><span aria-hidden="true">💧</span><span>${esc(syncReminderMsg)}</span></div>`
        : "";
      const dismissedHints = this._getDismissedHints(a.entry_id, activeUtilId);
      const billsExceedForecast = (
        has("cost")
        && has("billing")
        && hasBillTotal
        && billTotalRaw > 0
        && costEst.excludes_fixed_fees !== false
        && typeof costEst.forecast_annual_dkk === "number"
        && Number.isFinite(costEst.forecast_annual_dkk)
        && billTotalRaw > costEst.forecast_annual_dkk + 50
      );
      let manualHint = null;
      if (hasData && !isInitialSetup && isAdmin && cfg.hide_manual_hints !== true) {
        if (!has("cost")) {
          manualHint = {
            key: "cost",
            text: isEn
              ? "Estimated cost is hidden because no heat price is set — enter your heat price (DKK/kWh) manually to show costs."
              : "Estimeret udgift er skjult, fordi varmeprisen ikke er kendt endnu — indtast varmepris (kr./kWh) manuelt for at få udgifter vist.",
            btn: isEn ? "Enter price ⚙️" : "Indtast pris ⚙️",
          };
        } else if (stl.source === "manual_aconto_blocked") {
          const isM3Block = stl.blocked_reason === "missing_m3_volume";
          manualHint = {
            key: "settlement_blocked",
            text: isEn
              ? (isM3Block
                ? "Settlement vs. aconto is hidden because your utility bills by m³ volume and no m³ readings are available yet."
                : "Settlement vs. aconto is hidden until all fixed fees (area/capacity fee and any meter subscription) are filled in — otherwise variable heat alone would be compared against your full aconto and show a false refund.")
              : (isM3Block
                ? "Restbeløb mod aconto er skjult, fordi dit værk opkræver m³-takst, og der ikke findes m³-aflæsninger endnu."
                : "Restbeløb mod aconto er skjult, indtil alle faste bidrag (areal-/effektbidrag og evt. målerabonnement) er udfyldt — ellers sammenlignes kun variabel varme med din fulde aconto og giver et falsk 'Til gode'."),
            btn: isEn ? "Enter fixed fees ⚙️" : "Udfyld faste bidrag ⚙️",
          };
        } else if (hasDynamicCurve && showReturnTempKpi && fwdTemp === null) {
          manualHint = {
            key: "forward_temp",
            text: isEn
              ? "Supply temperature is not reported by your utility — enter average supply temperature (°C) manually for an exact cooling limit."
              : "Fremløbstemperatur mangler fra værket — indtast evt. fremløbstemperatur (°C) manuelt for mere præcist afkølingskrav.",
            btn: isEn ? "Enter supply temp ⚙️" : "Indtast fremløb ⚙️",
          };
        } else if (billsExceedForecast) {
          manualHint = {
            key: "fixed_fee_bills",
            text: isEn
              ? `This year's bills (${fmtInt(billTotalRaw)} DKK) already exceed the variable annual forecast (~${fmtInt(costEst.forecast_annual_dkk)} DKK) — enter fixed fees (area/capacity fee and annual meter fee) to see the full annual cost.`
              : `Årets regninger (${fmtInt(billTotalRaw)} kr.) overstiger allerede den variable årsprognose (~${fmtInt(costEst.forecast_annual_dkk)} kr.) — udfyld faste bidrag (effektbidrag og årsabonnement) for at se den samlede årsudgift.`,
            btn: isEn ? "Enter fixed fees ⚙️" : "Udfyld faste bidrag ⚙️",
          };
        } else if (
          has("cost")
          && costEst.excludes_fixed_fees !== false
          && (
            (typeof tariffObj.fixed_fee_dkk_per_m2_year === "number" && tariffObj.fixed_fee_dkk_per_m2_year > 0)
            || (typeof tariffObj.suggested_fixed_fee_dkk_per_year === "number" && tariffObj.suggested_fixed_fee_dkk_per_year > 0)
          )
        ) {
          manualHint = {
            key: "fixed_fee",
            text: isEn
              ? "Fixed fees are not included yet — enter heated area (m²) (and optional annual fee) manually to show total annual cost."
              : "Faste bidrag er ikke medregnet endnu — indtast boligareal (m²) (og evt. årsabonnement) manuelt for at se samlet årsudgift.",
            btn: isEn ? "Enter area ⚙️" : "Indtast areal ⚙️",
          };
        }
      }
      const activeManualHint = (manualHint && !dismissedHints.has(manualHint.key)) ? manualHint : null;
      const betaProbe = (a.beta_probe && typeof a.beta_probe === "object") ? a.beta_probe : null;
      const betaIssueNum = Number(betaProbe?.issue_number || 155);
      const betaSummary = String(betaProbe?.summary_text || "").trim();
      const showBetaReq = utilStatus !== "confirmed" && (backend === "forsyningonline" || Boolean(betaProbe));
      const betaMsg = betaProbe?.probe_only
        ? (isEn
          ? `Login to <b>${esc(activeUtil.name)}</b> succeeded, but 0 district-heating rows matched yet. Copy the sanitized test log and share it on <b>#${betaIssueNum}</b> so we can finish the parser.`
          : `Login mod <b>${esc(activeUtil.name)}</b> lykkedes, men 0 fjernvarmerækker matchede endnu. Kopiér den rensede test-log og del den i <b>#${betaIssueNum}</b>, så vi kan færdiggøre parseren.`)
        : (hasData
          ? (isEn
            ? `Data was extracted from <b>${esc(activeUtil.name)}</b>! Copy the sanitized test log and share it on <b>#${betaIssueNum}</b> so we can verify and mark the utility as ✅ Confirmed.`
            : `Data er hentet fra <b>${esc(activeUtil.name)}</b>! Kopiér den rensede test-log og del den i <b>#${betaIssueNum}</b>, så vi kan bekræfte værket som ✅ Bekræftet.`)
          : (isEn
            ? `Beta test for <b>${esc(activeUtil.name)}</b> (#${betaIssueNum}). Run your first sync, then copy the sanitized test log and share it on GitHub.`
            : `Beta-test for <b>${esc(activeUtil.name)}</b> (#${betaIssueNum}). Kør første synkronisering, kopiér den rensede test-log og del den på GitHub.`));
      const betaFeedbackBar = showBetaReq
        ? `<div class="beta-req-bar" data-section="beta-feedback-required" role="region" aria-label="${esc(isEn ? `Required test feedback #${betaIssueNum}` : `Tilbagemelding påkrævet #${betaIssueNum}`)}">
            <div class="beta-req-head">
              <span class="beta-req-title">🧪 ${isEn ? `Feedback required (#${betaIssueNum})` : `Tilbagemelding påkrævet (#${betaIssueNum})`}</span>
              <div class="bn-btns">
                <button class="btn primary" id="betaCopyLogBtn">${this._fbCopied ? (isEn ? "✅ Copied!" : "✅ Kopieret!") : (isEn ? "📋 Copy test log" : "📋 Kopiér test-log")}</button>
                <button class="btn" id="betaOpenIssueBtn">${isEn ? `💬 Open #${betaIssueNum} ↗` : `💬 Åbn #${betaIssueNum} på GitHub ↗`}</button>
              </div>
            </div>
            <div>${betaMsg}</div>
            ${betaSummary ? `<details class="beta-req-details"><summary>${isEn ? "Preview sanitized test log (no tokens, GUIDs, names or consumption values)" : "Forhåndsvis renset test-log (ingen tokens, GUID'er, navne eller forbrugstal)"}</summary><pre class="beta-req-pre">${esc(betaSummary)}</pre></details>` : ""}
          </div>`
        : "";
      const costHint = activeManualHint
        ? `<div class="manual-hint" data-section="manual-hint" data-hint-key="${esc(activeManualHint.key)}" role="note">
            <span class="mh-txt">💡 ${esc(activeManualHint.text)} <button class="link-btn" id="costHintSetupBtn">${esc(activeManualHint.btn)}</button></span>
            <button class="mh-close" id="dismissManualHintBtn" type="button" title="${isEn ? "Dismiss note" : "Skjul note"}" aria-label="${isEn ? "Dismiss note" : "Skjul note"}">✕</button>
          </div>`
        : "";

      this.shadowRoot.innerHTML = `
        <style>
          :host {
            display: block; font-family: inherit;
            --_card-bg: var(--ha-card-background, var(--card-background-color, #fff));
            --_fg: var(--primary-text-color, #1f2937);
            --_fg-muted: var(--secondary-text-color, #475569);
            color: var(--_fg);
          }
          :host([dark]) {
            --_card-bg: var(--ha-card-background, var(--card-background-color, #1c1c1c));
            --_fg: var(--primary-text-color, #f1f5f9);
            --_fg-muted: var(--secondary-text-color, #cbd5e1);
          }
          .wrap { display: flex; flex-direction: column; gap: 14px; max-width: 1480px; margin: 0 auto; width: 100%; box-sizing: border-box; position: relative; container-type: inline-size; }
          .topbar {
            display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
            padding: 12px 16px; border-radius: var(--ha-card-border-radius, 18px);
            background: color-mix(in srgb, var(--_card-bg) 68%, transparent);
            backdrop-filter: blur(16px) saturate(160%); -webkit-backdrop-filter: blur(16px) saturate(160%);
            border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(148,163,184,0.28))); box-shadow: 0 6px 20px rgba(0,0,0,0.08);
          }
          .tb-left { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
          .tb-title { font-size: 15px; font-weight: 800; }
          .tb-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
          select.util-sel {
            padding: 7px 10px; border-radius: 11px; font-size: 12.5px; font-weight: 600;
            background: var(--secondary-background-color, rgba(148,163,184,0.16));
            color: var(--_fg); border: 1px solid rgba(148,163,184,0.35);
          }
          button.btn {
            min-height: 44px; min-width: 44px; display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box;
            padding: 7px 12px; border-radius: 11px; font-size: 12.5px; font-weight: 700; cursor: pointer;
            border: 1px solid rgba(148,163,184,0.35); background: rgba(249,115,22,0.16);
            color: var(--_fg); transition: opacity 0.15s;
          }
          button.btn.login { background: rgba(14,165,233,0.18); border-color: rgba(14,165,233,0.4); }
          button.btn:hover { opacity: 0.85; }
          button.btn:focus-visible, .link-btn:focus-visible, .mh-close:focus-visible, .bn-main:focus-visible, .kpi[data-more-info]:focus-visible, .ob-field input:focus-visible, .ob-field select:focus-visible, details.ob-manual summary:focus-visible, details.compact-details summary:focus-visible, rect[data-tip]:focus-visible, circle[data-tip]:focus-visible {
            outline: 2px solid var(--primary-color, #0369a1);
            outline-offset: 2px;
          }
          .badge {
            padding: 3px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
            background: rgba(148,163,184,0.16); border: 1px solid rgba(148,163,184,0.3);
          }
          .badge.ok { background: rgba(34,197,94,0.16); color: #166534; border-color: rgba(34,197,94,0.35); }
          .badge.warn { background: rgba(245,158,11,0.18); color: #92400e; border-color: rgba(245,158,11,0.35); }
          .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }
          .kpi {
            padding: 13px 15px; border-radius: var(--ha-card-border-radius, 18px); min-width: 0;
            background: color-mix(in srgb, var(--_card-bg) 64%, transparent);
            backdrop-filter: blur(16px) saturate(160%); -webkit-backdrop-filter: blur(16px) saturate(160%);
            border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(148,163,184,0.28))); box-shadow: 0 6px 20px rgba(0,0,0,0.08);
          }
          .kpi[data-more-info] { cursor: pointer; transition: transform 0.12s ease, border-color 0.15s ease; }
          .kpi[data-more-info]:hover { transform: translateY(-1px); border-color: color-mix(in srgb, var(--primary-color, #0369a1) 45%, transparent); }
          .k-lbl { font-size: 12px; font-weight: 700; color: var(--_fg-muted); }
          .k-val { font-size: 21px; font-weight: 800; margin: 4px 0 2px; }
          .k-sub { font-size: 12px; font-weight: 600; color: var(--_fg-muted); }
          .good { color: #166534; } .warn { color: #92400e; } .bad { color: #b91c1c; }
          .grid2 { display: grid; grid-template-columns: 1fr; gap: 14px; }
          .panel {
            padding: 16px 18px; border-radius: var(--ha-card-border-radius, 20px); position: relative; min-width: 0;
            background: color-mix(in srgb, var(--_card-bg) 64%, transparent);
            backdrop-filter: blur(16px) saturate(160%); -webkit-backdrop-filter: blur(16px) saturate(160%);
            border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(148,163,184,0.28))); box-shadow: 0 8px 26px rgba(0,0,0,0.10);
          }
          details.compact-details {
            border-radius: var(--ha-card-border-radius, 18px);
            background: color-mix(in srgb, var(--_card-bg) 55%, transparent);
            border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(148,163,184,0.28)));
            padding: 10px 14px;
          }
          details.compact-details > summary {
            min-height: 44px; cursor: pointer; font-size: 13.5px; font-weight: 800; color: var(--_fg);
            list-style: none; display: flex; align-items: center; justify-content: space-between; gap: 8px;
          }
          details.compact-details[open] > summary { margin-bottom: 12px; }
          .p-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; min-width: 0; }
          .p-title { font-size: 15.5px; font-weight: 800; min-width: 0; overflow-wrap: break-word; }
          .p-leg { font-size: 12.5px; color: var(--_fg-muted); display: flex; gap: 6px 10px; flex-wrap: wrap; align-items: center; max-width: 100%; min-width: 0; }
          .p-leg span { display: inline-flex; align-items: center; max-width: 100%; min-width: 0; white-space: normal; overflow-wrap: break-word; line-height: 1.35; }
          .dot { display: inline-block; flex-shrink: 0; width: 9px; height: 9px; border-radius: 3px; margin-right: 4px; vertical-align: middle; }
          .dash-leg { display: inline-block; flex-shrink: 0; width: 14px; margin-right: 4px; vertical-align: middle; border-top: 2px dashed var(--kmd-temp-axis-color, #0369a1); opacity: 0.75; }
          .svg { width: 100%; height: auto; display: block; overflow: visible; touch-action: manipulation; }
          .temp-prev { stroke: var(--kmd-temp-axis-color, #0369a1); stroke-opacity: 0.7; }
          .ax { font-size: 13px; fill: var(--_fg); opacity: 0.88; font-weight: 600; }
          .ax-sub { font-size: 11.5px; fill: var(--_fg-muted); font-weight: 600; }
          .ax-unit { font-size: 11px; fill: var(--_fg-muted); font-weight: 700; }
          .ax-t { font-size: 12.5px; fill: var(--kmd-temp-axis-color, #0369a1); font-weight: 700; }
          .ax-bonus { font-size: 12.5px; fill: var(--kmd-bonus-axis-color, #15803d); font-weight: 700; }
          .ax-penalty { font-size: 12.5px; fill: var(--kmd-penalty-axis-color, #b91c1c); font-weight: 700; }
          .val { font-size: 12px; fill: var(--_fg); font-weight: 800; paint-order: stroke; stroke: var(--_card-bg); stroke-width: 4px; stroke-linejoin: round; }
          .val-sm { font-size: 11.5px; }
          .val-lg { font-size: 13px; }
          rect[data-tip], circle[data-tip] { cursor: pointer; transition: opacity 0.12s ease; }
          circle[data-tip] { stroke-width: 6px; paint-order: fill; }
          rect[data-tip]:hover, circle[data-tip]:hover { opacity: 0.78; }
          .tip {
            position: sticky; bottom: 8px; padding: 7px 12px; border-radius: 12px;
            background: rgba(15, 23, 42, 0.90); color: #fff; font-size: 12.5px; font-weight: 600;
            text-align: center; display: none; margin-top: 4px;
          }
          .tip.on { display: block; }
          .float-tip {
            position: absolute; pointer-events: none; z-index: 20; max-width: min(360px, 90vw);
            padding: 7px 11px; border-radius: 10px; background: rgba(15, 23, 42, 0.94); color: #f8fafc;
            font-size: 12.5px; font-weight: 600; box-shadow: 0 8px 20px rgba(0,0,0,0.25);
            opacity: 0; visibility: hidden; transform: translate(-50%, -100%); transition: opacity 0.12s ease;
            white-space: normal; text-align: center;
          }
          .float-tip.below { transform: translate(-50%, 0); }
          .float-tip.on { opacity: 1; visibility: visible; }
          .insights { display: grid; grid-template-columns: 1fr; gap: 10px; }
          .ins {
            padding: 13px 15px; border-radius: 16px; min-width: 0;
            background: color-mix(in srgb, var(--_card-bg) 55%, transparent);
            border: 1px solid rgba(148,163,184,0.22); font-size: 13px; line-height: 1.5;
          }
          .ins-title { display: block; margin-bottom: 5px; font-size: 13.5px; font-weight: 800; color: var(--_fg); }
          .ins b { font-weight: 700; color: var(--_fg); }
          .fb-bar {
            display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
            padding: 10px 14px; border-radius: 16px; font-size: 12.5px; font-weight: 600;
            background: rgba(245,158,11,0.12); border: 1px solid rgba(245,158,11,0.35);
          }
          .beta-req-bar {
            display: flex; flex-direction: column; gap: 8px;
            padding: 12px 14px; border-radius: 16px; font-size: 12.5px; line-height: 1.45;
            background: rgba(245,158,11,0.14); border: 1.5px solid rgba(217,119,6,0.55);
            color: var(--_fg);
          }
          .beta-req-head {
            display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
          }
          .beta-req-title { font-weight: 800; font-size: 13px; }
          .beta-req-details { font-size: 12px; color: var(--_fg-muted); }
          .beta-req-details summary { cursor: pointer; font-weight: 600; color: var(--_fg); }
          .beta-req-pre {
            margin: 6px 0 0; padding: 8px 10px; border-radius: 10px; font-size: 11px;
            line-height: 1.38; overflow-x: auto; max-height: 220px; white-space: pre-wrap;
            word-break: break-word; background: color-mix(in srgb, var(--_card-bg) 82%, transparent);
            border: 1px solid rgba(148,163,184,0.3); color: var(--_fg);
          }
          :host([dark]) .beta-req-bar {
            background: rgba(245,158,11,0.16); border-color: rgba(251,191,36,0.55);
          }
          .fb-foot {
            display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
            padding-top: 8px; border-top: 1px solid rgba(148,163,184,0.22); font-size: 12.5px; color: var(--_fg-muted);
          }
          .hdd-row { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px; }
          .hdd-pill {
            padding: 4px 9px; border-radius: 10px; font-size: 12px; font-weight: 700;
            background: rgba(245,158,11,0.16); border: 1px solid rgba(245,158,11,0.3);
          }
          .src-note { font-size: 12px; color: var(--_fg-muted); margin-top: -6px; padding: 0 4px; }
          .manual-hint {
            display: flex; align-items: center; justify-content: space-between; gap: 10px;
            margin-top: -4px; padding: 8px 12px; border-radius: 12px;
            font-size: 12px; line-height: 1.4; color: var(--_fg-muted);
            background: rgba(148,163,184,0.10); border: 1px solid rgba(148,163,184,0.24);
          }
          .mh-txt { flex: 1 1 auto; min-width: 0; }
          .mh-close {
            flex-shrink: 0; min-width: 44px; min-height: 44px; display: inline-flex; align-items: center; justify-content: center;
            background: none; border: none; padding: 2px 6px; border-radius: 6px;
            font-size: 13px; line-height: 1; font-weight: 700; color: var(--_fg-muted);
            cursor: pointer; opacity: 0.78;
          }
          .mh-close:hover { opacity: 1; background: rgba(148,163,184,0.18); }
          .link-btn { display: inline; background: none; border: none; padding: 2px 3px; font: inherit; font-weight: 700; color: #0369a1; cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
          .sync-nudge {
            display: flex; align-items: center; gap: 8px; margin-top: -6px;
            padding: 7px 12px; border-radius: 999px; font-size: 12.5px; font-weight: 600; line-height: 1.35;
            color: var(--_fg-muted);
            background: rgba(14,165,233,0.08); border: 1px solid rgba(14,165,233,0.22);
          }
          .fresh-pill {
            padding: 3px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
            background: rgba(148,163,184,0.16); border: 1px solid rgba(148,163,184,0.3);
          }
          .fresh-pill.today { background: rgba(34,197,94,0.16); color: #166534; border-color: rgba(34,197,94,0.35); }
          .fresh-pill.warn-pill { background: rgba(245,158,11,0.18); color: #92400e; border-color: rgba(245,158,11,0.35); }
          .banner {
            display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
            padding: 12px 16px; border-radius: var(--ha-card-border-radius, 18px);
            background: color-mix(in srgb, var(--_card-bg) 68%, transparent);
            backdrop-filter: blur(16px) saturate(160%); -webkit-backdrop-filter: blur(16px) saturate(160%);
            border: 1px solid var(--ha-card-border-color, var(--divider-color, rgba(148,163,184,0.28))); box-shadow: 0 6px 20px rgba(0,0,0,0.08);
          }
          .bn-main { display: flex; align-items: center; gap: 12px; cursor: pointer; flex: 0 1 auto; min-width: 220px; min-height: 44px; max-width: 100%; border-radius: 12px; padding: 2px 4px; margin: -2px -4px; }
          .bn-ico {
            width: 38px; height: 38px; border-radius: 50%; display: grid; place-items: center;
            font-size: 16px; font-weight: 800; flex-shrink: 0;
            background: rgba(249,115,22,0.18); color: #c2410c;
          }
          .bn-ico.ok { background: rgba(34,197,94,0.18); color: #166534; }
          .bn-ico.blue { background: rgba(14,165,233,0.18); color: #0369a1; }
          .bn-ico.amber { background: rgba(245,158,11,0.18); color: #92400e; }
          .bn-ico.red { background: rgba(239,68,68,0.18); color: #b91c1c; }
          .bn-txt { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
          .bn-title { font-size: 14.5px; font-weight: 800; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
          .bn-sub { font-size: 12px; font-weight: 600; color: var(--_fg-muted); }
          .bn-btns { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
          .onboard {
            padding: 18px 20px; border-radius: var(--ha-card-border-radius, 20px); display: flex; flex-direction: column; gap: 14px;
            background: color-mix(in srgb, var(--_card-bg) 76%, transparent);
            backdrop-filter: blur(16px) saturate(160%); -webkit-backdrop-filter: blur(16px) saturate(160%);
            border: 1px solid rgba(14,165,233,0.40); box-shadow: 0 8px 28px rgba(0,0,0,0.12);
          }
          .ob-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
          .ob-note { font-size: 13px; color: var(--_fg-muted); line-height: 1.45; }
          .ob-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; align-items: start; }
          .ob-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; font-weight: 700; color: var(--_fg-muted); min-width: 0; }
          .ob-field label { font-size: 12px; font-weight: 700; color: var(--_fg-muted); }
          .ob-field input, .ob-field select {
            width: 100%; max-width: 100%; min-width: 0; min-height: 44px; box-sizing: border-box; text-overflow: ellipsis;
            padding: 8px 10px; border-radius: 10px; font-size: 13px; font-weight: 600;
            background: var(--secondary-background-color, rgba(148,163,184,0.16));
            color: var(--_fg); border: 1px solid rgba(148,163,184,0.35);
          }
          .ob-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; width: 100%; }
          .ob-step { font-size: 13.5px; font-weight: 800; color: var(--_fg); margin-top: 2px; }
          .ob-guide {
            padding: 10px 13px; border-radius: 12px; font-size: 13px; line-height: 1.5;
            background: rgba(14,165,233,0.10); border: 1px solid rgba(14,165,233,0.28);
          }
          .ob-guide ol { margin: 4px 0 0 18px; padding: 0; }
          .ob-live { padding: 9px 12px; border-radius: 12px; font-size: 13px; font-weight: 700; background: rgba(245,158,11,0.15); border: 1px solid rgba(245,158,11,0.38); }
          .ob-live.blue { background: rgba(14,165,233,0.16); border-color: rgba(14,165,233,0.42); }
          .ob-live.red { background: rgba(239,68,68,0.16); border-color: rgba(239,68,68,0.42); color: #b91c1c; }
          .mitid-box {
            padding: 14px 16px; border-radius: 14px; text-align: center; font-size: 13.5px; font-weight: 700;
            max-width: 540px; margin: 0 auto; width: 100%; box-sizing: border-box;
            background: rgba(14,165,233,0.14); border: 2px solid rgba(14,165,233,0.5);
          }
          .otp-digits { font-size: 32px; font-weight: 900; letter-spacing: 6px; margin-top: 6px; color: #0369a1; }
          .qr-wrap { margin: 10px auto 0; width: min(240px, 70vw); aspect-ratio: 1 / 1; box-sizing: content-box; background: #fff; padding: 14px; border-radius: 12px; }
          .qr-wrap img, .qr-wrap svg { width: 100%; height: 100%; display: block; image-rendering: pixelated; }
          .qr-hint { margin: 8px auto 0; max-width: 54ch; line-height: 1.45; font-size: 12px; font-weight: 600; color: var(--_fg-muted); }
          details.ob-manual { font-size: 12.5px; color: var(--_fg-muted); padding-top: 4px; border-top: 1px solid rgba(148,163,184,0.22); }
          details.ob-manual summary { cursor: pointer; font-weight: 700; padding: 4px 0; min-height: 44px; display: flex; align-items: center; }
          button.btn.primary { background: rgba(34,197,94,0.20); border-color: rgba(34,197,94,0.45); }
          button.btn:disabled { opacity: 0.55; cursor: wait; }
          @container (min-width: 560px) and (max-width: 959px) {
            .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
          }
          @container (min-width: 960px) {
            .kpis { grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }
          }
          @container (min-width: 768px) {
            .grid2 { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
            .grid2 > .panel:last-child:nth-child(odd) { grid-column: 1 / -1; }
            .grid2 > .panel:last-child:nth-child(odd) .svg { max-height: 285px; }
          }
          @container (min-width: 600px) and (max-width: 1199px) {
            .insights { grid-template-columns: repeat(2, minmax(0, 1fr)); }
          }
          @container (min-width: 1200px) {
            .insights { grid-template-columns: repeat(auto-fit, minmax(195px, 1fr)); gap: 12px; }
          }
          @media (prefers-reduced-motion: reduce) {
            *, *::before, *::after { transition: none !important; animation: none !important; }
          }
          :host([dark]) .good, :host([dark]) .badge.ok, :host([dark]) .fresh-pill.today, :host([dark]) .bn-ico.ok { color: #4ade80; }
          :host([dark]) .warn, :host([dark]) .badge.warn, :host([dark]) .bn-ico.amber, :host([dark]) .fresh-pill.warn-pill { color: #fbbf24; }
          :host([dark]) .bad, :host([dark]) .bn-ico.red, :host([dark]) .ob-live.red { color: #f87171; }
          :host([dark]) .bn-ico { color: #fb923c; }
          :host([dark]) .bn-ico.blue, :host([dark]) .link-btn, :host([dark]) .otp-digits { color: #38bdf8; }
          :host([dark]) .ax-t { fill: #38bdf8; }
          :host([dark]) .temp-prev { stroke: #38bdf8; stroke-opacity: 0.6; }
          :host([dark]) .dash-leg { border-top-color: #38bdf8; opacity: 0.7; }
          :host([dark]) .ax-bonus { fill: #4ade80; }
          :host([dark]) .ax-penalty { fill: #f87171; }
          :host([dark]) .val { fill: var(--_fg); stroke: var(--_card-bg); }
        </style>
        <div class="wrap" id="wrap">
          ${betaFeedbackBar}
          ${cfg.show_sync_bar !== false ? (showOnboarding && !hasMitid ? efOnboard : showOnboarding ? `
          <div class="onboard" id="onboardCard"${!isInitialSetup ? ` role="dialog" aria-modal="true" tabindex="-1" aria-label="${esc(isEn ? "Utility settings" : "Værk & indstillinger")}"` : ""}>
            <div class="ob-head">
              <div class="tb-left">
                <span class="tb-title">🔥 ${isInitialSetup
                  ? (isKmdBackend
                    ? (isEn ? "First-time setup — KMD Easy Energy District Heating" : "Førstegangsopsætning — KMD Easy Energy Fjernvarme")
                    : (isEn ? `First-time setup — ${esc(activeUtil.name)}` : `Førstegangsopsætning — ${esc(activeUtil.name)}`))
                  : (isEn ? "Switch / test utility & settings" : "Skift / test værk & indstillinger")}</span>
                <span class="badge ${activeUtil.status === "confirmed" ? "ok" : "warn"}">${activeUtil.status === "confirmed" ? esc(t.confirmed) : esc(t.pending)}</span>
              </div>
              <div class="bn-btns">
                ${!isInitialSetup ? `<button class="btn" id="resetSetupBtn">${isEn ? "↺ Reset to 1st-time setup" : "↺ Nulstil til 1.-gangs opsætning"}</button><button class="btn" id="closeSetupBtn" aria-label="${isEn ? "Close settings" : "Luk indstillinger"}">✕ ${isEn ? "Close" : "Luk"}</button>` : ""}
              </div>
            </div>
            <div class="ob-step">${isKmdBackend ? (isEn ? "1. Choose your utility &amp; MitID User ID" : "1. Vælg dit forsyningsselskab &amp; MitID Bruger-ID") : (isEn ? "1. Enter your MitID User ID" : "1. Indtast dit MitID Bruger-ID")}</div>
            <div class="ob-grid">
              ${isKmdBackend ? `<label class="ob-field">${isEn ? "District heating utility (KMD Easy Energy)" : "Forsyningsselskab (KMD Easy Energy)"}
                <select id="utilSel" aria-label="Select utility login">
                  <optgroup label="${esc(t.confirmed_grp)}">${confirmedOpts}</optgroup>
                  ${pendingOpts ? `<optgroup label="${esc(t.pending_grp)}">${pendingOpts}</optgroup>` : ""}
                </select>
              </label>` : ""}
              ${isKmdBackend && activeUtilId === "custom" ? `<label class="ob-field">${isEn ? "Login portal URL" : "Login-portal URL"}
                <input id="portalUrlInput" value="${esc(wizPortalUrl)}" />
              </label>` : ""}
              <label class="ob-field">${isEn ? "MitID User ID (stored locally in HA only)" : "MitID Bruger-ID (gemmes kun lokalt i HA)"}
                <input id="mitidUserInput" value="${esc(this._wizMitidUser || "")}" placeholder="${hasMitidUser ? (isEn ? `Saved in HA (${esc(mitidMasked)}) — fill in only to change` : `Gemt i HA (${esc(mitidMasked)}) — udfyld kun for at ændre`) : (isEn ? "Enter your MitID User ID" : "Indtast dit MitID Bruger-ID")}" />
              </label>
              <div class="ob-field"><label for="notifySel">${isEn ? "Mobile Push service (optional, for OTP on phone)" : "Mobil Push-service (valgfri, til kode på telefon)"}</label>
                ${notifySelectHtml}
              </div>
            </div>
            <details class="ob-manual" ${!isInitialSetup ? "open" : ""}>
              <summary>${isEn ? `⚙️ Advanced (optional): Heat price (DKK/kWh)${isKmdBackend || has("temperatures") ? ", return limits" : ""} &amp; location` : `⚙️ Avanceret (valgfrit): Varmepris (kr./kWh)${isKmdBackend || has("temperatures") ? ", returkrav" : ""} &amp; lokation`}</summary>
              <div class="ob-grid" style="margin-top:8px">
                ${isKmdBackend && activeUtilId !== "custom" ? `<label class="ob-field">${isEn ? "Login portal URL" : "Login-portal URL"}
                  <input id="portalUrlInput" value="${esc(wizPortalUrl)}" />
                </label>` : ""}
                <label class="ob-field">${isEn ? "City / Location (Open-Meteo weather)" : "By / Lokation (Open-Meteo vejr)"}
                  <input id="locInput" value="${esc(wizLocation)}" />
                </label>
                ${(isKmdBackend || has("temperatures")) ? `<label class="ob-field" style="grid-column:1 / -1;flex-direction:row;align-items:center;gap:8px;min-height:44px;cursor:pointer">
                  <input id="disableMotivInput" type="checkbox" style="width:20px;height:20px;min-height:20px;flex:0 0 auto" ${wizDisableMotiv ? "checked" : ""} />
                  <span>${esc(isEn ? "No motivation tariff (e.g. Model A / subscription without return-temp fee)" : "Ingen motivationstarif (f.eks. A-model / abonnement uden afkølingskrav)")}</span>
                </label>` : ""}
                ${(isKmdBackend || has("temperatures")) ? `<div class="ob-field"><span>${isEn ? "Return Bonus / Penalty (°C)" : "Retur Bonus / Gebyr (°C)"}</span>
                  <div class="ob-pair">
                    <input id="bonusInput" type="number" step="0.5" value="${esc(wizBonus)}" aria-label="${isEn ? "Return Bonus (°C)" : "Retur Bonus (°C)"}" ${wizDisableMotiv ? "disabled" : ""} />
                    <input id="penaltyInput" type="number" step="0.5" value="${esc(wizPenalty)}" aria-label="${isEn ? "Return Penalty (°C)" : "Retur Gebyr (°C)"}" ${wizDisableMotiv ? "disabled" : ""} />
                  </div>
                </div>` : ""}
                ${(hasDynamicCurve || fwdTemp !== null) ? `<label class="ob-field">${isEn ? "Supply temperature (°C, 0 = auto)" : "Fremløbstemperatur (°C, 0 = auto)"}
                  <input id="forwardInput" type="number" step="0.5" value="${esc(wizForward)}" placeholder="${fwdTemp !== null && fwdSrc === "meter" ? `Auto (${fmtDec(fwdTemp)} °C ${isEn ? "from meter" : "fra måler"})` : (isEn ? "e.g. 60 (0 = auto)" : "f.eks. 60 (0 = auto)")}" />
                </label>` : ""}
                <div class="ob-field"><span>${isEn ? `Heat price (DKK/kWh)${isKmdBackend || has("temperatures") ? " &amp; Motivation (%/°C)" : ""}` : `Varmepris (kr./kWh)${isKmdBackend || has("temperatures") ? " &amp; Motivation (%/°C)" : ""}`}</span>
                  <div class="ob-pair">
                    <input id="priceInput" type="number" step="0.001" value="${esc(wizPrice)}" placeholder="${isEn ? "DKK/kWh" : "kr./kWh"}" aria-label="${isEn ? "Heat price (DKK/kWh)" : "Varmepris (kr./kWh)"}" />
                    ${(isKmdBackend || has("temperatures")) ? `<input id="motivPctInput" type="number" step="0.1" value="${esc(wizMotivPct)}" placeholder="%/°C" aria-label="Motivation (%/°C)" ${wizDisableMotiv ? "disabled" : ""} />` : ""}
                  </div>
                </div>
                <div class="ob-field"><span>${isEn ? "Fixed fee (DKK/m²/yr) &amp; Heated area (m²)" : "Abonnement (kr./m²/år) &amp; Boligareal (m²)"}</span>
                  <div class="ob-pair">
                    <input id="fixedM2Input" type="number" step="0.01" value="${esc(wizFixedM2)}" placeholder="${isEn ? "DKK/m²/yr" : "kr./m²/år"}" aria-label="${isEn ? "Fixed fee (DKK/m²/yr)" : "Abonnement (kr./m²/år)"}" />
                    <input id="areaM2Input" type="number" step="1" value="${esc(wizAreaM2)}" placeholder="m²" aria-label="${isEn ? "Heated area (m²)" : "Boligareal (m²)"}" />
                  </div>
                </div>
                <div class="ob-field">
                  <label for="fixedYearInput">${isEn ? "Annual fixed / meter fee (DKK/yr)" : "Fast årsabonnement / målerbidrag (kr./år)"}</label>
                  <input id="fixedYearInput" type="number" step="0.01" value="${esc(wizFixedYear)}" placeholder="${stdFixedTxt !== null ? (isEn ? `Default ${stdFixedTxt} DKK/yr (optional)` : `Standard ${stdFixedTxt} kr./år (valgfri)`) : (isEn ? "DKK/yr (optional)" : "kr./år (valgfri)")}" />
                  ${(suggestedFixedYear !== null && !(Number(curFixedYear) > 0)) ? `<button type="button" class="link-btn" id="useStdFixedYearBtn" style="align-self:flex-start;font-size:11px">↳ ${isEn ? `Use default (${esc(stdFixedTxt)} DKK/yr)` : `Brug standard (${esc(stdFixedTxt)} kr./år)`}</button>` : ""}
                </div>
                <div class="ob-field">
                  <label for="acontoYearInput">${isEn ? "Annual heating aconto incl. VAT (DKK/yr — Jan 1–Dec 31 billing only)" : "Årlig varme-aconto inkl. moms (kr./år — kun årsafregning 1/1–31/12)"}</label>
                  <input id="acontoYearInput" type="number" step="1" value="${esc(wizAcontoYear)}" placeholder="${isEn ? "e.g. 12000 (requires fixed fees, 0 = hide)" : "f.eks. 12000 (kræver faste bidrag, 0 = skjul)"}" />
                </div>
              </div>
            </details>
            <div class="ob-step">${isEn ? "2. Connect with 1-click MitID sync (Recommended — 100% in Home Assistant)" : "2. Forbind med 1-klik MitID-synkronisering (Anbefalet — 100% i Home Assistant)"}</div>
            <div class="ob-guide">
              ${isEn ? `<ol>
                <li>Enter your <b>MitID User ID</b> above and press <b>🚀 Save &amp; Start MitID sync</b> below <i>(do not open the utility website yourself)</i>.</li>
                <li><b>Immediately open and unlock the MitID app on your phone</b> <i>(MitID only generates the QR / 4-digit code once the app is opened)</i>.</li>
                <li><b>On tablet or desktop:</b> scan the QR code shown here with the MitID app and approve. <b>On the same phone as MitID:</b> enter the <b>4 digits</b> from the card (or push notification) in the MitID app and approve (requires one-time codes enabled below).</li>
              </ol>
              <div class="ob-note" style="margin-top:6px">ℹ️ Each sync is one MitID login: data since your last sync is fetched, and access to ${esc(dataSource)} is immediately discarded. The integration does not poll in the background — press <b>🔄 Sync</b> whenever you want fresh numbers.</div>` : `<ol>
                <li>Udfyld dit <b>MitID Bruger-ID</b> ovenfor og tryk på <b>🚀 Gem &amp; Start MitID-synkronisering</b> herunder <i>(åbn ikke selv værkets hjemmeside i browseren)</i>.</li>
                <li><b>Åbn straks MitID-appen på din telefon og lås den op</b> <i>(vigtigt: MitID genererer først QR-koden / den 4-cifrede kode i det øjeblik, du åbner MitID-appen!)</i>.</li>
                <li><b>Opsætter du på en tablet eller computer:</b> scan QR-koden her på kortet med MitID-appen på telefonen og godkend. <b>Opsætter du på samme telefon som MitID-appen:</b> indtast de <b>4 cifre</b> fra kortet (eller push-notifikationen) i MitID-appen og godkend — det kræver engangskoder slået til (se herunder).</li>
              </ol>
              <div class="ob-note" style="margin-top:6px">ℹ️ Hver synkronisering er ét MitID-login: data siden sidste synkronisering hentes, og adgangen fra ${esc(dataSource)} kasseres straks. Integrationen henter ikke data i baggrunden — tryk <b>🔄 Synkroniser</b>, når du vil have nye tal (f.eks. dagligt eller ugentligt).</div>`}
            </div>
            ${this._mitidErr ? `<div class="ob-live red">⚠️ ${esc(this._mitidErr)}</div>` : ""}
            ${(hasSyncMsg || this._startingSync) ? `<div class="ob-live ${hasSyncMsg && (syncMsg.startsWith("Fejl") || syncMsg.startsWith("Error")) ? "red" : (hasSyncMsg && syncMsg.includes("MitID") ? "blue" : "")}">📡 ${esc(hasSyncMsg ? syncMsg : (isEn ? "Starting MitID login…" : "Starter MitID-login…"))}</div>` : ""}
            ${mitidLiveBox}
            <div class="tb-actions">
              <button class="btn primary" id="startMitidBtn" ${this._startingSync ? "disabled" : ""}>${isEn ? "🚀 Save &amp; Start MitID sync" : "🚀 Gem &amp; Start MitID-synkronisering"}</button>
              ${hasData ? `<button class="btn" id="completeNowBtn">${isInitialSetup ? (isEn ? "⚡ Quick view: Show dashboard with existing data" : "⚡ Hurtig-test: Vis dashboard med eksisterende data") : (isEn ? "💾 Save settings" : "💾 Gem indstillinger")}</button>` : ""}
            </div>
            <details class="ob-manual">
              <summary>${isEn ? "📲 Only if setting up on the same phone as the MitID app: Enable 4-digit one-time codes" : "📲 Kun hvis du opsætter på samme telefon som MitID-appen: Slå 4-cifret engangskode til"}</summary>
              <div class="ob-note" style="margin:8px 0">
                ${isEn ? `<b>Tablet or computer + MitID app on phone:</b> No changes needed. Simply scan the QR code shown on this card with the MitID app and approve.<br/>
                <b>Same phone:</b> MitID shows an animated <b>QR code</b> by default, which cannot be scanned on the same screen. Switch to 4-digit one-time codes once:<br/>
                <b>MitID app → Menu (⚙️ top) → Approve with QR or one-time codes → One-time codes</b>.<br/>
                <i>Note: MitID enforces a 24-hour waiting period the first time you switch from QR to one-time codes.</i>` : `<b>Tablet eller computer + MitID-app på telefonen:</b> Du behøver ikke ændre noget. Scan blot QR-koden, der vises her på kortet, med MitID-appen og godkend.<br/>
                <b>Samme telefon:</b> MitID viser som standard en animeret <b>QR-kode</b>, og den kan ikke scannes med den telefon, den står på. Skift derfor til 4-cifrede engangskoder én gang for alle:<br/>
                <b>MitID-app → Menu (⚙️ øverst) → Godkend med QR- eller engangskoder → Engangskoder</b>.<br/>
                <i>Bemærk: MitID har af sikkerhedshensyn 24 timers ventetid ved første skift fra QR-kode til engangskode, hvorefter du bekræfter skiftet i appen.</i>`}
              </div>
            </details>
            ${isKmdBackend ? `<details class="ob-manual">
              <summary>${isEn ? "🛠️ Manual browser login / First account activation" : "🛠️ Manuelt login i browser / Første konto-aktivering hos værket"}</summary>
              <div class="ob-note" style="margin:8px 0">
                ${isEn
                  ? `Only use this if you <b>(a)</b> have never activated your utility account before (requires customer no. + activation code from a bill), or <b>(b)</b> want to sign in manually in a browser and paste a Bearer token below. The token is used for <b>one</b> sync and is not stored. Close the browser tab before using 1-click MitID sync.`
                  : `Brug kun dette, hvis du <b>(a)</b> aldrig har aktiveret din konto hos værket før (kræver kundenr. + aktiveringskode fra regning 1. gang), eller <b>(b)</b> vil logge ind manuelt i browseren og indsætte et Bearer token herunder. Tokenet bruges til <b>én</b> synkronisering og gemmes ikke. Luk browser-fanen igen, før du bruger 1-klik MitID-sync.`}
              </div>
              <div style="margin-bottom:8px">
                <button class="btn login" id="loginBtn" title="${esc(wizPortalUrl)}">${isEn ? `🔑 Open ${esc(activeUtil.name)} login portal in browser ↗` : `🔑 Åbn ${esc(activeUtil.name)} login-portal i browser ↗`}</button>
              </div>
              <div class="ob-grid">
                <label class="ob-field">Bearer access token
                  <input id="manualTokenInput" type="password" placeholder="${isEn ? "Paste token..." : "Indsæt token..."}" />
                </label>
                <label class="ob-field">${isEn ? "Customer-Id (optional)" : "Customer-Id (valgfri)"}
                  <input id="manualCustIdInput" placeholder="${isEn ? "Optional UUID" : "Valgfrit UUID"}" />
                </label>
              </div>
              <div style="margin-top:8px">
                <button class="btn primary" id="saveTokenBtn">${isEn ? "▶️ Sync once with token" : "▶️ Synkroniser én gang med token"}</button>
              </div>
            </details>` : ""}${energyDashGuide}${feedbackFooter}
          </div>` : `
          <div class="banner">
            <div class="bn-main" id="syncTap" role="button" tabindex="0" title="${isEn ? "Tap to sync" : "Tryk for at synkronisere"}" aria-label="${esc(bannerTitle)}">
              <div class="bn-ico ${bannerTone}">${bannerIcon}</div>
              <div class="bn-txt">
                <div class="bn-title">
                  <span>${esc(bannerTitle)}</span>
                  <span class="badge ${utilStatus === "confirmed" ? "ok" : "warn"}">${esc(statusBadge)}</span>
                </div>
                <div class="bn-sub">${esc(bannerSub)}</div>
              </div>
            </div>
            <div class="bn-btns">
              <button class="btn login" id="loginBtn" title="${esc(activePortalUrl)}" aria-label="${isEn ? "Open utility portal" : "Åbn forsyningsportal"}">🔑 Portal ↗</button>
              <button class="btn" id="syncBtn" aria-label="${esc(t.sync_btn)}">${esc(t.sync_btn)}</button>
              ${isAdmin ? `<button class="btn" id="openSetupBtn" title="${isEn ? "Switch utility / settings" : "Skift værk / opsætning"}" aria-label="${isEn ? "Utility settings" : "Skift værk / opsætning"}">⚙️</button>` : ""}
            </div>
          </div>
          ${syncNudge}
          ${sourceNote}
          ${tempSourceNote}
          ${mitidLiveBox}
          ${costHint}
          ${(utilStatus !== "confirmed" && hasData && !showBetaReq) ? `
          <div class="fb-bar">
            <span>${isEn ? `🎉 Does <b>${esc(activeUtil.name)}</b> work for you? Help move it to ✅ Confirmed:` : `🎉 Virker <b>${esc(activeUtil.name)}</b> hos dig? Hjælp med at flytte værket til ✅ Bekræftet:`}</span>
            <div class="bn-btns">
              <button class="btn primary" id="fbGithubBtn">${isEn ? "📣 Confirm on GitHub ↗" : "📣 Bekræft på GitHub ↗"}</button>
              <button class="btn" id="fbIssueBtn">${isEn ? "🐞 Report issue ↗" : "🐞 Fejlmeld ↗"}</button>
              <button class="btn" id="fbCopyBtn">${this._fbCopied ? (isEn ? "✅ Copied!" : "✅ Kopieret!") : (isEn ? "📋 Copy report" : "📋 Kopiér rapport")}</button>
            </div>
          </div>` : ""}`) : mitidLiveBox}

          ${isInitialSetup ? "" : `

          ${showKpisRow ? (() => {
            const ytdEnt = this._findRelatedEntity(st, ["energy", "overview"]);
            const rtEnt = this._findRelatedEntity(st, ["return_temp", "return_temperature", "annual_return_temperature"]);
            const coolEnt = this._findRelatedEntity(st, ["cooling", "cooling_delta_t"]);
            const fcEnt = this._findRelatedEntity(st, ["forecast_annual", "forecast"]);
            const billEnt = this._findRelatedEntity(st, ["billing", "balance"]);
            const stlEnt = this._findRelatedEntity(st, ["settlement_balance", "settlement"]);
            const marginTxt = marginC !== null
              ? (marginC >= 0
                ? (isEn ? ` · +${fmtDec(marginC, 1)} °C margin` : ` · +${fmtDec(marginC, 1)} °C margin`)
                : (isEn ? ` · ${fmtDec(marginC, 1)} °C past limit` : ` · ${fmtDec(marginC, 1)} °C over grænse`))
              : "";
            const motivShortTxt = estMotivKr !== null
              ? (estMotivKr < 0
                ? (isEn ? ` · est. -${fmtInt(Math.abs(estMotivKr))} DKK/yr bonus` : ` · est. -${fmtInt(Math.abs(estMotivKr))} kr./år bonus`)
                : (estMotivKr > 0
                  ? (isEn ? ` · est. +${fmtInt(estMotivKr)} DKK/yr surcharge` : ` · est. +${fmtInt(estMotivKr)} kr./år tillæg`)
                  : ""))
              : "";
            return `<div class="kpis">
            ${showYtdKpi ? `<div class="kpi" data-kpi="ytd"${ytdEnt ? ` data-more-info="${esc(ytdEnt)}" role="button" tabindex="0"` : ""}>
              <div class="k-lbl">${esc(t.kpi_ytd)} ${curYr} (${isEn ? "YTD" : "ÅTD"})</div>
              <div class="k-val">${fmtInt(yCur)} kWh</div>
              <div class="k-sub">${yPrev > 0 ? `${prevYr} ${isEn ? "full year" : "hele år"}: ${fmtInt(yPrev)} kWh` : (isEn ? "Year-to-date" : "År-til-dato")}</div>
            </div>` : ""}
            ${showReturnTempKpi ? `<div class="kpi" data-kpi="return-temp"${rtEnt ? ` data-more-info="${esc(rtEnt)}" role="button" tabindex="0"` : ""}>
              <div class="k-lbl">${esc(t.kpi_ret)} ${rtYr}</div>
              <div class="k-val ${motivationDisabled ? "" : (!allowBonus ? (rtCur <= penaltyT ? "good" : "bad") : (rtCur < bonusT ? "good" : (rtCur <= penaltyT ? "warn" : "bad")))}">${fmtDec(rtCur)} °C</div>
              <div class="k-sub">${motivationDisabled
                ? `${isEn ? "No return-temp fee" : "Ingen motivationstarif"}${fwdTemp !== null ? ` · ${isEn ? "fwd" : "frem"} ${fmtDec(fwdTemp)} °C` : ""}`
                : `${!allowBonus
                  ? `${rtCur <= penaltyT ? `🟢 OK (≤${penaltyT} °C)` : (isEn ? `+${fmtDec(rtCur - penaltyT)} °C over limit (${penaltyT} °C)` : `+${fmtDec(rtCur - penaltyT)} °C over krav (${penaltyT} °C)`)}${fwdTemp !== null ? ` · ${isEn ? "fwd" : "frem"} ${fmtDec(fwdTemp)} °C` : ""}`
                  : (singleReturnTarget
                    ? (rtCur < bonusT
                      ? (isEn ? `🟢 Under limit (<${bonusT} °C)` : `🟢 Under krav (<${bonusT} °C)`)
                      : (rtCur > penaltyT
                        ? (isEn ? `+${fmtDec(rtCur - penaltyT)} °C over limit (${penaltyT} °C)` : `+${fmtDec(rtCur - penaltyT)} °C over krav (${penaltyT} °C)`)
                        : (isEn ? `At expected return (${bonusT} °C)` : `På forventet retur (${bonusT} °C)`)))
                    : (rtCur < bonusT
                      ? (isEn ? `🟢 Bonus zone (<${bonusT} °C)` : `🟢 Bonus-zone (<${bonusT} °C)`)
                      : (isEn ? `${fmtDec(rtCur - bonusT)} °C to bonus (<${bonusT} °C)` : `${fmtDec(rtCur - bonusT)} °C til bonus (<${bonusT} °C)`)))}${!isCoolingMotivation ? `${marginTxt}${motivShortTxt}` : ""}`}</div>
            </div>` : ""}
            ${showCoolingKpi ? (() => {
              const coolCls = (coolLow !== null && coolCur < coolLow)
                ? "bad"
                : (coolHigh !== null ? (coolCur >= coolHigh ? "good" : "warn") : "good");
              const coolRange = (coolLow !== null && coolHigh !== null)
                ? `${fmtInt(coolLow)}–${fmtInt(coolHigh)} °C`
                : (coolLow !== null ? `≥${fmtInt(coolLow)} °C` : "");
              const coolSubBase = (coolLow !== null && coolCur < coolLow)
                ? (isEn ? `Under target (${coolRange}) · ΔT` : `Under mål (${coolRange}) · ΔT`)
                : (coolRange
                  ? (coolHigh !== null && coolCur >= coolHigh
                    ? (isEn ? `🟢 Strong cooling (≥${fmtInt(coolHigh)} °C)` : `🟢 God afkøling (≥${fmtInt(coolHigh)} °C)`)
                    : (isEn ? `🟡 In target (${coolRange})` : `🟡 I mål (${coolRange})`))
                  : ((showReturnTempKpi && fwdTemp !== null && rtCur > 0)
                    ? (isEn ? `Forward ${fmtDec(fwdTemp)} °C − Return ${fmtDec(rtCur)} °C` : `Fremløb ${fmtDec(fwdTemp)} °C − Retur ${fmtDec(rtCur)} °C`)
                    : (isEn ? "Average cooling (ΔT)" : "Gennemsnitlig afkøling (ΔT)")));
              const coolSub = coolSubBase + ((isCoolingMotivation || !showReturnTempKpi) ? `${marginTxt}${motivShortTxt}` : "");
              return `<div class="kpi" data-kpi="cooling"${coolEnt ? ` data-more-info="${esc(coolEnt)}" role="button" tabindex="0"` : ""}>
                <div class="k-lbl">${esc(t.kpi_cool)} ${coolYr}</div>
                <div class="k-val ${coolCls}">${fmtDec(coolCur)} °C</div>
                <div class="k-sub">${esc(coolSub)}</div>
              </div>`;
            })() : ""}
            ${showForecastKpi ? (() => {
              const fcSrcTxt = fc.source === "degree_day"
                ? (isEn ? " · degree-days" : " · graddage")
                : "";
              const fcSub = budK > 0
                ? `${fcPct > 0 ? "+" : ""}${fcPct}% ${isEn ? "vs. budget" : "mod budget"} (${fmtInt(budK)} kWh)${fc.period ? ` · ${esc(fc.period)}` : ""}${fcSrcTxt}`
                : `${esc(fc.period || (isEn ? "Current period" : "Aktuel periode"))}${fcSrcTxt}`;
              return `<div class="kpi" data-kpi="forecast"${fcEnt ? ` data-more-info="${esc(fcEnt)}" role="button" tabindex="0"` : ""}>
                <div class="k-lbl">${esc(t.kpi_fc)}</div>
                <div class="k-val good">${fmtInt(expK)} kWh</div>
                <div class="k-sub">${fcSub}</div>
              </div>`;
            })() : ""}
            ${showBillingKpi ? `<div class="kpi" data-kpi="billing"${billEnt ? ` data-more-info="${esc(billEnt)}" role="button" tabindex="0"` : ""}>
              <div class="k-lbl">${esc(t.kpi_bill)} ${billYr}</div>
              <div class="k-val">${hasBillTotal ? `${fmtInt(billTotalRaw)} kr.` : `${fmtDec(bl.saldo_kr, 2)} kr.`}</div>
              <div class="k-sub">${hasBillTotal ? `${hasSaldo ? `${isEn ? "Balance" : "Saldo"} ${fmtDec(bl.saldo_kr, 2)} kr.` : (isEn ? "Billed this year" : "Faktureret i år")}` : (isEn ? "Current balance" : "Aktuel saldo")}${bl.last_bill_date ? ` · ${esc(bl.last_bill_date)}` : ""}</div>
            </div>` : ""}
            ${hasSettlementKpi ? (() => {
              const rem = Number(stl.remaining_dkk);
              const isEarly = stl.early_period === true;
              const isManualAconto = stl.source === "manual_aconto";
              const cls = isEarly
                ? (rem > 50 ? "bad" : "warn")
                : (rem < -50 ? "good" : (rem > 50 ? "bad" : ""));
              const valTxt = rem < 0
                ? `-${fmtInt(Math.abs(rem))} kr.`
                : (rem > 0 ? `+${fmtInt(rem)} kr.` : "0 kr.");
              const statusLbl = isEarly
                ? (isEn ? "🟡 Early in heating year (early forecast)" : "🟡 Tidligt i varmeåret (usikker prognose)")
                : (rem < -50
                  ? (isEn ? "🟢 Est. refund" : "🟢 Til gode")
                  : (rem > 50
                    ? (isEn ? "🔴 Est. extra bill" : "🔴 Efterbetaling")
                    : (isEn ? "🟢 On target" : "🟢 Passer med aconto")));
              const hasPair = typeof stl.expected_total_dkk === "number" && Number.isFinite(stl.expected_total_dkk)
                && typeof stl.aconto_total_dkk === "number" && Number.isFinite(stl.aconto_total_dkk);
              const pairTxt = hasPair
                ? ` · ${isEn ? "est." : "regning"} ~${fmtInt(stl.expected_total_dkk)} ${isEn ? "vs. aconto" : "mod aconto"} ${fmtInt(stl.aconto_total_dkk)} kr.`
                : "";
              const basisNote = isManualAconto
                ? `${isEn ? " · est. calendar year Jan–Dec" : " · kalenderårs-estimat 1/1–31/12"}${stl.subannual_billing_period ? ` (${isEn ? "utility bills" : "værket afregner"} ${stl.subannual_billing_period})` : ""}`
                : (stl.source === "eforsyning"
                  ? (isEn ? " · from E|Forsyning" : " · fra E|Forsyning")
                  : (stl.source === "eforsyning_manual_aconto"
                    ? (isEn ? " · manual aconto" : " · manuel aconto")
                    : ""));
              const fixedNote = stl.excludes_fixed_fees === true
                ? ` (${isEn ? "excl. fixed fees" : "ekskl. faste bidrag"})`
                : "";
              return `<div class="kpi" data-kpi="settlement"${stlEnt ? ` data-more-info="${esc(stlEnt)}" role="button" tabindex="0"` : ""}>
                <div class="k-lbl">${esc(t.kpi_stl)}</div>
                <div class="k-val ${cls}">${esc(valTxt)}</div>
                <div class="k-sub">${esc(statusLbl + pairTxt + basisNote + fixedNote)}</div>
              </div>`;
            })() : ""}
          </div>`; })() : ""}

          ${(has("cost") && (
            typeof costEst.latest_day_dkk === "number"
            || typeof costEst.current_month_dkk === "number"
            || typeof costEst.ytd_dkk === "number"
            || typeof costEst.forecast_annual_dkk === "number"
            || typeof costEst.effective_price_dkk_per_kwh === "number"
          )) ? (() => {
            const hasCompleteFixedFee = costEst.excludes_fixed_fees === false
              && typeof costEst.annual_fixed_fee_dkk === "number"
              && costEst.annual_fixed_fee_dkk > 0;
            const hasPartialFixedFee = costEst.excludes_fixed_fees !== false
              && typeof costEst.annual_fixed_fee_dkk === "number"
              && costEst.annual_fixed_fee_dkk > 0;
            const hasFixedFee = hasCompleteFixedFee || hasPartialFixedFee;
            const hasAnnualRt = typeof costEst.annual_return_temp === "number";
            const useAnnualBasis = costEst.return_temp_basis === "annual" && hasAnnualRt;
            const basisTxt = useAnnualBasis
              ? (lang === "en" ? `YTD ${fmtDec(costEst.annual_return_temp, 1)} °C` : `ÅTD ${fmtDec(costEst.annual_return_temp, 1)} °C`)
              : "";
            const hasBase = typeof costEst.base_price_dkk_per_kwh === "number";
            const baseTxt = hasBase ? `${fmtDec(costEst.base_price_dkk_per_kwh, 3)} kr/kWh` : "";
            const adj = costEst.adjustment_pct;
            let effSub = "";
            if (typeof adj === "number" && adj < 0) {
              effSub = `<span class="good">${fmtDec(Math.abs(adj), 1)} % bonus</span>${basisTxt ? ` (${basisTxt})` : ""}${hasBase ? ` · ${lang === "en" ? "base" : "grundpris"} ${baseTxt}` : ""}`;
            } else if (typeof adj === "number" && adj > 0) {
              effSub = `<span class="bad">+${fmtDec(adj, 1)} % ${lang === "en" ? "surcharge" : "gebyr"}</span>${basisTxt ? ` (${basisTxt})` : ""}${hasBase ? ` · ${lang === "en" ? "base" : "grundpris"} ${baseTxt}` : ""}`;
            } else if (hasBase) {
              effSub = `${basisTxt ? `${basisTxt} · ` : ""}${lang === "en" ? (basisTxt ? "base" : "Base price") : (basisTxt ? "grundpris" : "Grundpris")} ${baseTxt}`;
            }
            const fcAdjTxt = (typeof adj === "number" && adj > 0)
              ? `+${fmtDec(adj, 1)} %`
              : ((typeof adj === "number" && adj < 0) ? `${fmtDec(adj, 1)} %` : "0 %");
            const fcBasisTxt = hasAnnualRt
              ? `${(typeof costEst.forecast_annual_kwh === "number" || hasFixedFee) ? " · " : ""}${lang === "en" ? `at YTD ${fmtDec(costEst.annual_return_temp, 1)} °C (${fcAdjTxt})` : `v/ ÅTD ${fmtDec(costEst.annual_return_temp, 1)} °C (${fcAdjTxt})`}`
              : "";
            const panelTitle = hasCompleteFixedFee
              ? (lang === "en" ? `💰 Estimated cost (${curYr})` : `💰 Estimeret udgift (${curYr})`)
              : (hasPartialFixedFee
                ? (lang === "en" ? `💰 Estimated cost (partial fixed fees, ${curYr})` : `💰 Estimeret udgift (delvise faste bidrag, ${curYr})`)
                : (lang === "en" ? `💰 Estimated variable cost (${curYr})` : `💰 Estimeret forbrug i kr. (${curYr})`));
            const fixedSrcSuffix = curFixedFeeSrc === "portal"
              ? (lang === "en" ? " from utility" : " fra værket")
              : "";
            const panelLegend = hasCompleteFixedFee
              ? (lang === "en"
                ? `Incl. fixed fee (${fmtInt(costEst.annual_fixed_fee_dkk)} DKK/yr${fixedSrcSuffix}) · estimate, not invoice`
                : `Inkl. fast bidrag (${fmtInt(costEst.annual_fixed_fee_dkk)} kr./år${fixedSrcSuffix}) · estimat, ikke regningen`)
              : (hasPartialFixedFee
                ? (lang === "en"
                  ? `Incl. partial fixed fee (${fmtInt(costEst.annual_fixed_fee_dkk)} DKK/yr${fixedSrcSuffix}) · missing meter/area fee`
                  : `Inkl. delvist fast bidrag (${fmtInt(costEst.annual_fixed_fee_dkk)} kr./år${fixedSrcSuffix}) · mangler måler-/arealbidrag`)
                : (lang === "en" ? "Excl. fixed fees · estimate, not invoice" : "Ekskl. faste afgifter · estimat, ikke regningen"));
            const monthFixedTxt = (hasFixedFee && typeof costEst.current_month_fixed_dkk === "number" && costEst.current_month_fixed_dkk > 0)
              ? ` · ${lang === "en" ? "incl." : "inkl."} ${fmtInt(costEst.current_month_fixed_dkk)} kr. ${lang === "en" ? "fixed" : "fast"}`
              : "";
            const ytdFixedTxt = (hasFixedFee && typeof costEst.ytd_fixed_dkk === "number" && costEst.ytd_fixed_dkk > 0)
              ? ` · ${lang === "en" ? "incl." : "inkl."} ${fmtInt(costEst.ytd_fixed_dkk)} kr. ${lang === "en" ? "fixed" : "fast"}`
              : "";
            return `<div class="panel" data-section="cost-estimate">
              <div class="p-head">
                <div class="p-title">${panelTitle}</div>
                <div class="p-leg"><span>${panelLegend}</span></div>
              </div>
              <div class="kpis">
                ${typeof costEst.latest_day_dkk === "number" ? (() => {
                  const latestM3Txt = (typeof latestReading.m3 === "number" && Number.isFinite(latestReading.m3) && latestReading.m3 > 0)
                    ? ` · ${fmtDec(latestReading.m3, 2)} m³`
                    : "";
                  const latestExpTxt = (typeof latestReading.expected_kwh === "number" && Number.isFinite(latestReading.expected_kwh) && latestReading.expected_kwh > 0)
                    ? ` (${isEn ? "exp." : "forv."} ${fmtInt(latestReading.expected_kwh)} kWh)`
                    : "";
                  const hasPrev = typeof costEst.latest_day_kwh === "number" || Boolean(latestExpTxt) || Boolean(latestM3Txt);
                  return `<div class="kpi">
                  <div class="k-lbl">${lang === "en" ? "Latest day" : "Seneste døgn"}</div>
                  <div class="k-val">~${fmtInt(costEst.latest_day_dkk)} kr.</div>
                  <div class="k-sub">${typeof costEst.latest_day_kwh === "number" ? `${fmtInt(costEst.latest_day_kwh)} kWh` : ""}${latestExpTxt}${latestM3Txt}${costEst.latest_day_label ? `${hasPrev ? " · " : ""}${esc(costEst.latest_day_label)}` : ""}</div>
                </div>`;
                })() : ""}
                ${typeof costEst.current_month_dkk === "number" ? `<div class="kpi">
                  <div class="k-lbl">${lang === "en" ? "This month" : "Denne måned"}</div>
                  <div class="k-val">~${fmtInt(costEst.current_month_dkk)} kr.</div>
                  <div class="k-sub">${typeof costEst.current_month_kwh === "number" ? `${fmtInt(costEst.current_month_kwh)} kWh` : ""}${monthFixedTxt}</div>
                </div>` : ""}
                ${typeof costEst.ytd_dkk === "number" ? `<div class="kpi">
                  <div class="k-lbl">${lang === "en" ? `Year to date (${curYr})` : `I år (${curYr})`}</div>
                  <div class="k-val">~${fmtInt(costEst.ytd_dkk)} kr.</div>
                  <div class="k-sub">${yCur > 0 ? `${fmtInt(yCur)} kWh` : ""}${ytdFixedTxt}</div>
                </div>` : ""}
                ${typeof costEst.forecast_annual_dkk === "number" ? (() => {
                  const fcLbl = hasCompleteFixedFee
                    ? (lang === "en" ? "Expected annual cost" : "Forventet årsudgift")
                    : (hasPartialFixedFee
                      ? (lang === "en" ? "Expected annual cost (partial fixed)" : "Forventet årsudgift (delvise faste)")
                      : (lang === "en" ? "Expected heat cost (excl. fixed)" : "Forventet varmeudgift (ekskl. faste)"));
                  const fcBillWarn = billsExceedForecast
                    ? ` · <span class="warn">${lang === "en" ? `bills already ${fmtInt(billTotalRaw)} DKK — missing fixed fees` : `regninger allerede ${fmtInt(billTotalRaw)} kr. — mangler faste bidrag`}</span>`
                    : "";
                  return `<div class="kpi" data-kpi="forecast-annual-cost">
                  <div class="k-lbl">${fcLbl}</div>
                  <div class="k-val">~${fmtInt(costEst.forecast_annual_dkk)} kr.</div>
                  <div class="k-sub">${typeof costEst.forecast_annual_kwh === "number" ? `${fmtInt(costEst.forecast_annual_kwh)} kWh` : ""}${hasFixedFee ? `${typeof costEst.forecast_annual_kwh === "number" ? " · " : ""}${lang === "en" ? "incl." : "inkl."} ${fmtInt(costEst.annual_fixed_fee_dkk)} kr. ${lang === "en" ? "fixed" : "fast"}` : ""}${fcBasisTxt}${fcBillWarn}</div>
                </div>`;
                })() : ""}
                ${typeof costEst.effective_price_dkk_per_kwh === "number" ? `<div class="kpi">
                  <div class="k-lbl">${lang === "en" ? "Effective price" : "Effektiv pris"}</div>
                  <div class="k-val">${fmtDec(costEst.effective_price_dkk_per_kwh, 3)} kr/kWh</div>
                  <div class="k-sub">${effSub}</div>
                </div>` : ""}
                ${!motivationDisabled && estMotivKr !== null ? (() => {
                  const motivEnt = this._findRelatedEntity(st, ["motivation_annual_bonus_penalty", "motivation_bonus", "motivation_status"]);
                  const motivCls = estMotivKr < 0 ? "good" : (estMotivKr > 0 ? "bad" : "");
                  const motivVal = estMotivKr < 0
                    ? `-${fmtInt(Math.abs(estMotivKr))} kr.`
                    : (estMotivKr > 0 ? `+${fmtInt(estMotivKr)} kr.` : "0 kr.");
                  const motivSub = (estMotivKr < 0
                    ? (isEn ? "Est. annual cooling bonus" : "Est. årlig afkølingsbonus")
                    : (estMotivKr > 0
                      ? (isEn ? "Est. annual cooling surcharge" : "Est. årligt afkølingstillæg")
                      : (isEn ? "Neutral motivation zone" : "Neutral motivationszone")))
                    + (marginC !== null ? ` · ${marginC >= 0 ? "+" : ""}${fmtDec(marginC, 1)} °C ${isEn ? "margin" : "margin"}` : "");
                  return `<div class="kpi" data-kpi="motivation-estimate"${motivEnt ? ` data-more-info="${esc(motivEnt)}" role="button" tabindex="0"` : ""}>
                    <div class="k-lbl">${isEn ? "Motivation tariff (est./yr)" : "Motivationstarif (est./år)"}</div>
                    <div class="k-val ${motivCls}">${esc(motivVal)}</div>
                    <div class="k-sub">${esc(motivSub)}</div>
                  </div>`;
                })() : ""}
              </div>
            </div>`;
          })() : ""}

          ${chartCount > 0 ? `${isCompact ? `<details class="compact-details" data-section="compact-charts"><summary><span>📊 ${isEn ? `Charts (${chartCount})` : `Grafer (${chartCount})`}</span><span>▾</span></summary>` : ""}<div class="grid2">
            ${showMonthlyChart ? `<div class="panel" data-section="monthly">
              <div class="p-head">
                <div class="p-title">📊 ${isEn ? `Monthly consumption: ${curYr} vs. ${prevYr}${mCurHasTemp || mPrevHasTemp ? " &amp; Outdoor temp" : ""}` : `Månedligt forbrug: ${curYr} vs. ${prevYr}${mCurHasTemp || mPrevHasTemp ? " &amp; Udetemp" : ""}`}</div>
                <div class="p-leg">
                  <span><i class="dot" style="background:#f97316"></i>${curYr} kWh</span>
                  <span><i class="dot" style="background:rgba(148,163,184,0.6)"></i>${prevYr} kWh</span>
                  ${mCurHasTemp ? `<span><i class="dot" style="background:#38bdf8"></i>${esc(t.outdoor)} °C${mPrevHasTemp ? ` ${curYr}` : ""}</span>` : ""}
                  ${mPrevHasTemp ? `<span><i class="dash-leg"></i>${esc(t.outdoor)} °C ${prevYr}</span>` : ""}
                </div>
              </div>
              ${this._renderMonthlySvg(mCur, mPrev, wx.monthly_temp || {}, curYr, prevYr, t, costEst.monthly_dkk || {})}
            </div>` : ""}

            ${showReturnTempChart ? `<div class="panel" data-section="return-temp">
              <div class="p-head">
                <div class="p-title">${motivationDisabled
                  ? `🌡️ ${isEn ? `Return temp ${rtYr} (°C)` : `Returtemperatur ${rtYr} (°C)`}`
                  : ((singleReturnTarget || hasExpMonthly)
                    ? (isEn
                      ? `🎯 Return temp ${rtYr} (°C) vs. ${!allowBonus ? "Cooling limit" : "Expected return"} (${expRangeTxt})${hasDynamicCurve ? " · Dynamic (supply)" : (fwdSrc === "manual" ? " · Manual supply" : ((efExpectedRt !== null || hasExpMonthly) ? " · E|Forsyning" : ""))}`
                      : `🎯 Returtemperatur ${rtYr} (°C) vs. ${!allowBonus ? "Afkølingskrav" : "Forventet retur"} (${expRangeTxt})${hasDynamicCurve ? " · Dynamisk (fremløb)" : (fwdSrc === "manual" ? " · Manuel fremløb" : ((efExpectedRt !== null || hasExpMonthly) ? " · E|Forsyning" : ""))}`)
                    : (isEn
                      ? `🎯 Return temp ${rtYr} (°C) vs. Bonus (${bonusT}°) &amp; Penalty (${penaltyT}°)`
                      : `🎯 Returtemperatur ${rtYr} (°C) vs. Bonus (${bonusT}°) &amp; Gebyr (${penaltyT}°)`))}</div>
                <div class="p-leg">
                  ${motivationDisabled
                    ? `<span><i class="dot" style="background:#0ea5e9"></i>${isEn ? "Return °C" : "Retur °C"}</span>`
                    : `${!allowBonus
                      ? (isEn ? `<span><i class="dot" style="background:#22c55e"></i>OK (≤ limit)</span><span><i class="dot" style="background:#ef4444"></i>Surcharge (&gt; limit)</span>` : `<span><i class="dot" style="background:#22c55e"></i>OK (≤ krav)</span><span><i class="dot" style="background:#ef4444"></i>Gebyr (&gt; krav)</span>`)
                      : ((singleReturnTarget || hasExpMonthly)
                        ? (isEn ? `<span><i class="dot" style="background:#22c55e"></i>Below limit (bonus)</span><span><i class="dot" style="background:#ef4444"></i>Above limit (surcharge)</span>` : `<span><i class="dot" style="background:#22c55e"></i>Under krav (bonus)</span><span><i class="dot" style="background:#ef4444"></i>Over krav (gebyr)</span>`)
                        : (isEn ? `<span><i class="dot" style="background:#22c55e"></i>Bonus &lt;${bonusT}°</span><span><i class="dot" style="background:#f59e0b"></i>Neutral</span><span><i class="dot" style="background:#ef4444"></i>Surcharge &gt;${penaltyT}°</span>` : `<span><i class="dot" style="background:#22c55e"></i>Bonus &lt;${bonusT}°</span><span><i class="dot" style="background:#f59e0b"></i>Neutral</span><span><i class="dot" style="background:#ef4444"></i>Gebyr &gt;${penaltyT}°</span>`))}
                    ${expMList.length >= 2 ? `<span><i class="dot" style="background:#38bdf8"></i>${!allowBonus ? (isEn ? "Cooling limit °C" : "Afkølingskrav °C") : (isEn ? "Expected return °C" : "Forventet retur °C")}</span>` : ""}`}
                </div>
              </div>
              ${this._renderReturnTempSvg(rtM, bonusT, penaltyT, rtYr, motivationDisabled ? {} : rtExpM, allowBonus, isEn, motivationDisabled)}
            </div>` : ""}

            ${showCoolingChart ? `<div class="panel" data-section="cooling">
              <div class="p-head">
                <div class="p-title">${isEn ? `❄️ Cooling (ΔT) ${coolYr} (°C)` : `❄️ Afkøling (ΔT) ${coolYr} (°C)`}${(coolLow !== null && coolHigh !== null) ? ` · ${isEn ? "target" : "mål"} ${fmtInt(coolLow)}–${fmtInt(coolHigh)} °C` : ""}</div>
                <div class="p-leg">
                  ${coolLow !== null ? `<span><i class="dot" style="background:#ef4444"></i>${isEn ? `Below &lt;${fmtInt(coolLow)}°` : `Under &lt;${fmtInt(coolLow)}°`}</span>` : ""}
                  ${(coolLow !== null && coolHigh !== null) ? `<span><i class="dot" style="background:#f59e0b"></i>${isEn ? "Target band" : "Målinterval"}</span>` : ""}
                  ${coolHigh !== null ? `<span><i class="dot" style="background:#22c55e"></i>${isEn ? `Strong ≥${fmtInt(coolHigh)}°` : `God ≥${fmtInt(coolHigh)}°`}</span>` : ""}
                </div>
              </div>
              ${this._renderCoolingSvg(coolM, coolLow, coolHigh, coolYr, isEn)}
            </div>` : ""}

            ${showTempProfileChart ? (() => {
              const tpFwd = tempProfileMode === "monthly" ? rtFwdM : rtDailyFwd;
              const tpRet = tempProfileMode === "monthly" ? rtM : rtDailyRet;
              const tpExp = tempProfileMode === "monthly" ? rtExpM : rtDailyExp;
              const tpKeys = tempProfileMode === "monthly" ? MONTHS : pairedTempDays;
              const tpHasExp = tpKeys.filter((k) => typeof tpExp[k] === "number" && tpExp[k] > 0).length >= 2;
              return `<div class="panel" data-section="temp-profile">
                <div class="p-head">
                  <div class="p-title">${isEn ? `🔥 Forward vs. Return &amp; Cooling (ΔT)` : `🔥 Fremløb vs. Retur &amp; Afkøling (ΔT)`}${tempProfileMode === "daily" ? ` (${esc(dy.month || rtYr)})` : ` ${rtYr}`}</div>
                  <div class="p-leg">
                    <span><i class="dot" style="background:#ef4444"></i>${isEn ? "Forward °C" : "Fremløb °C"}</span>
                    <span><i class="dot" style="background:#0ea5e9"></i>${isEn ? "Return °C" : "Retur °C"}</span>
                    ${tpHasExp ? `<span><i class="dot" style="background:#22c55e"></i>${isEn ? "Expected return °C" : "Forventet retur °C"}</span>` : ""}
                  </div>
                </div>
                ${this._renderTempProfileSvg(tpFwd, tpRet, tpExp, tpKeys, tempProfileMode, rtYr, isEn)}
              </div>`;
            })() : ""}

            ${showHourlyChart ? `<div class="panel" data-section="hourly">
              <div class="p-head">
                <div class="p-title">🚿 ${isEn ? `Hourly profile · ${esc(hr.period || `${curYr} MTD`)} (avg per hour)` : `Timeprofil · ${esc(hr.period || `${curYr} MTD`)} (snit pr. time)`}</div>
                <div class="p-leg">
                  <span><i class="dot" style="background:#ec4899"></i>${esc(peakLegendTxt)}</span>
                  ${hasHourlyRetTemp ? `<span><i class="dot" style="background:#38bdf8"></i>${isEn ? "Return °C" : "Retur °C"}</span>` : ""}
                </div>
              </div>
              ${this._renderHourlyAvgSvg(hr, motivationDisabled ? null : (allowBonus ? bonusT : penaltyT), peakInfo, isEn)}
            </div>` : ""}

            ${showMtdYtdChart ? `<div class="panel" data-section="mtd-ytd">
              <div class="p-head">
                <div class="p-title">⚖️ ${isEn ? "Daily consumption: Month-to-date (MTD) vs. Year-to-date (YTD)" : "Døgnforbrug: Måned-til-dato (MTD) vs. År-til-dato (YTD)"}</div>
                <div class="p-leg"><span>${isEn ? "Average per day" : "Gennemsnit pr. dag"} (${esc(t.avg_day)})</span></div>
              </div>
              ${this._renderMtdVsYtdSvg(ann, mPrev, dy, curYr, prevYr, mtdYtdBars, isEn)}
            </div>` : ""}

            ${showDailyVolumeChart ? `<div class="panel" data-section="daily-volume">
              <div class="p-head">
                <div class="p-title">💧 ${esc(dm3.month || dy.month || `${curYr}`)}: ${isEn ? "Daily volume (m³)" : "Daglig volumen (m³)"}</div>
                <div class="p-leg">
                  <span><i class="dot" style="background:#0284c7"></i>${isEn ? "Actual m³" : "Forbrug m³"}</span>
                  ${dailyVolHasExp ? `<span><i class="dot" style="background:#f59e0b"></i>${isEn ? "Expected m³" : "Forventet m³"}</span>` : ""}
                  ${dailyVolHasCool ? `<span><i class="dot" style="background:#10b981"></i>ΔT °C</span>` : ""}
                </div>
              </div>
              ${this._renderDailyVolumeSvg(cleanM3Entries, dm3, coolDailyDays, dy, backend === "eforsyning", isEn)}
            </div>` : ""}

            ${showTempCorrChart ? (() => {
              const corrDaysSafe = Number.isFinite(Number(dailyCorr.days)) ? fmtInt(Number(dailyCorr.days)) : esc(dailyCorr.days);
              return `<div class="panel" data-section="temp-correlation">
              <div class="p-head">
                <div class="p-title">🌡️ ${isEn ? `Consumption vs. Outdoor Temp (${corrDaysSafe} days)` : `Forbrug vs. Udetemperatur (${corrDaysSafe} dage)`}</div>
                <div class="p-leg">
                  <span><i class="dot" style="background:#38bdf8"></i>${isEn ? "Days" : "Dage"}</span>
                  ${dailyCorr.reliable ? `<span><i class="dot" style="background:#f97316"></i>${isEn ? `+${fmtDec(dailyCorr.slope_kwh_per_c, 1)} kWh/°C colder · R² ${fmtDec(dailyCorr.r2_pct, 0)}%` : `+${fmtDec(dailyCorr.slope_kwh_per_c, 1)} kWh/°C koldere · R² ${fmtDec(dailyCorr.r2_pct, 0)}%`}</span>` : `<span>R² ${fmtDec(dailyCorr.r2_pct, 0)}%</span>`}
                </div>
              </div>
              ${this._renderTempCorrelationSvg(dailyCorr, isEn)}
            </div>`;
            })() : ""}

            ${showDailyChart ? `<div class="panel" data-section="daily">
              <div class="p-head">
                <div class="p-title">📅 ${esc(dy.month || `${curYr}`)}: ${isEn ? `Daily consumption (kWh)${dCurHasTemp ? " &amp; Outdoor temp" : ""}` : `Dagligt forbrug (kWh)${dCurHasTemp ? " &amp; Udetemp" : ""}`}</div>
                <div class="p-leg">
                  <span>${isEn ? "Avg" : "Snit"} ${fmtDec(dy.gennemsnit || 0)} ${esc(t.avg_day)}</span>
                  ${backend === "eforsyning" ? `<span>${isEn ? "Usage day (read 00:00 next day)" : "Forbrugsdøgn (aflæst kl. 00:00 dagen efter)"}</span>` : ""}
                  ${dailyHasExpected ? `<span><i class="dot" style="background:#22c55e"></i>${isEn ? "Expected kWh" : "Forventet kWh"}</span>` : ""}
                  ${dCurHasTemp ? `<span><i class="dot" style="background:#38bdf8"></i>${esc(t.outdoor)} °C</span>` : ""}
                </div>
              </div>
              ${this._renderDailySvg(dy, wx.daily_temp || {}, t, wideDaily, dailyCleanEntries, backend === "eforsyning", isEn, dm3Days)}
            </div>` : ""}
          </div>${isCompact ? "</details>" : ""}` : ""}

          ${showInsightsPanel ? `${isCompact ? `<details class="compact-details" data-section="compact-insights"><summary><span>🧠 ${isEn ? "Insights &amp; Trends" : "Indsigter &amp; Udvikling"}</span><span>▾</span></summary>` : ""}<div class="panel" data-section="insights">
            <div class="p-head">
              <div class="p-title">🧠 ${isEn ? `Insights &amp; Trends (${esc(locName)} weather-correlated)` : `Indsigter &amp; Udvikling (${esc(locName)} vejrkorreleret)`}</div>
              <div class="p-leg"><span class="fresh-pill${isSensorUnavailable ? " warn-pill" : (isToday ? " today" : "")}">${isSensorUnavailable ? (st.state === "unavailable" ? (isEn ? "⚠️ Sensor unavailable · " : "⚠️ Sensor utilgængelig · ") : (isEn ? "⚠️ Status unknown · " : "⚠️ Status ukendt · ")) : (isToday ? "🟢 " : "")}${esc(freshText)}</span></div>
            </div>
            <div class="insights">
              ${showInsTempCorr ? (() => {
                const corrDaysSafe = dailyCorr ? (Number.isFinite(Number(dailyCorr.days)) ? fmtInt(Number(dailyCorr.days)) : esc(dailyCorr.days)) : "";
                if (has("daily") && dailyCorr && dailyCorr.reliable) {
                  const ld = dailyCorr.latest_day;
                  const ldSign = ld && ld.diff_pct > 0 ? "+" : "";
                  const ldDateSafe = ld ? esc(fmtIsoDay(ld.date) || ld.date) : "";
                  const slopeCostTxt = (typeof dailyCorr.dkk_per_deg_c === "number" && dailyCorr.dkk_per_deg_c > 0)
                    ? ` (~${fmtDec(dailyCorr.dkk_per_deg_c, 2)} ${isEn ? "DKK/day" : "kr./dag"})`
                    : "";
                  const latestTxt = ld
                    ? (isEn
                      ? ` Latest day (${ldDateSafe}, ${fmtDec(ld.temp_c, 1)} °C): <b>${fmtDec(ld.kwh, 1)} kWh</b> vs. weather-expected <b>~${fmtDec(ld.expected_kwh, 1)} kWh</b> (${ldSign}${fmtDec(ld.diff_pct, 0)}%).`
                      : ` Seneste døgn (${ldDateSafe}, ${fmtDec(ld.temp_c, 1)} °C): <b>${fmtDec(ld.kwh, 1)} kWh</b> mod temperatur-forventet <b>~${fmtDec(ld.expected_kwh, 1)} kWh</b> (${ldSign}${fmtDec(ld.diff_pct, 0)}%).`)
                    : "";
                  const baseTxt = (has("monthly") && ins.baseload_kwh_mo != null)
                    ? (isEn
                      ? ` Hot-water + standby baseload is <b>~${fmtDec(ins.baseload_kwh_mo, 0)} kWh/mo</b> (~${fmtDec(baseDayKwh, 1)} kWh/day in summer).`
                      : ` Grundlast til varmt brugsvand + tomgang er <b>~${fmtDec(ins.baseload_kwh_mo, 0)} kWh/md</b> (~${fmtDec(baseDayKwh, 1)} kWh/dag om sommeren).`)
                    : (typeof dailyCorr.warm_baseload_kwh_day === "number"
                      ? (isEn
                        ? ` Warm-day baseload (>17 °C) is <b>~${fmtDec(dailyCorr.warm_baseload_kwh_day, 1)} kWh/day</b>.`
                        : ` Grundlast på varme dage (>17 °C) er <b>~${fmtDec(dailyCorr.warm_baseload_kwh_day, 1)} kWh/dag</b>.`)
                      : "");
                  return `<div class="ins" data-section="ins-temp-corr">
                    <div class="ins-title">🌡️ ${isEn ? `+${fmtDec(dailyCorr.slope_kwh_per_c, 1)} kWh/day per °C colder (R² ${fmtDec(dailyCorr.r2_pct, 0)}%)` : `+${fmtDec(dailyCorr.slope_kwh_per_c, 1)} kWh/dag pr. °C koldere (R² ${fmtDec(dailyCorr.r2_pct, 0)}%)`}</div>
                    ${isEn
                      ? `Over <b>${corrDaysSafe} days</b> in ${esc(locName)}, each 1 °C drop adds <b>~${fmtDec(dailyCorr.slope_kwh_per_c, 1)} kWh/day</b>${slopeCostTxt} (R² = ${fmtDec(dailyCorr.r2_pct, 1)}%).`
                      : `Over <b>${corrDaysSafe} dage</b> i ${esc(locName)} koster 1 °C koldere udetemperatur <b>~${fmtDec(dailyCorr.slope_kwh_per_c, 1)} kWh/dag</b>${slopeCostTxt} (R² = ${fmtDec(dailyCorr.r2_pct, 1)}%).`}${latestTxt}${baseTxt}
                  </div>`;
                }
                if (has("monthly") && (ins.temp_r2_pct != null || ins.baseload_kwh_mo != null)) {
                  return `<div class="ins">
                    <div class="ins-title">🌡️ ${ins.temp_r2_reliable
                      ? (isEn ? `${esc(ins.temp_r2_pct)}% driven by outdoor temperature` : `${esc(ins.temp_r2_pct)}% styret af udetemperaturen`)
                      : (ins.temp_r2_pct != null
                        ? (isEn ? `Only ${esc(ins.temp_r2_pct)}% correlation with outdoor temperature` : `Kun ${esc(ins.temp_r2_pct)}% samvariation med udetemperaturen`)
                        : (isEn ? "Outdoor temperature correlation" : "Udetemperatur-sammenhæng"))}</div>
                    ${ins.temp_r2_reliable
                      ? (isEn ? `Monthly consumption closely tracks ${esc(locName)} temperature (R² = ${esc(ins.temp_r2_pct)}%).` : `Månedligt forbrug følger ${esc(locName)}-temperaturen tæt (R² = ${esc(ins.temp_r2_pct)}%).`)
                      : (ins.temp_r2_pct != null
                        ? (isEn ? `Monthly consumption does not clearly follow outdoor temperature (R² = ${esc(ins.temp_r2_pct)}%). Check that the card tracks district heating rather than electricity, and that empty months are omitted.` : `Månedligt forbrug følger ikke udetemperaturen tydeligt (R² = ${esc(ins.temp_r2_pct)}%). Tjek at kortet viser fjernvarme og ikke el, og at måneder uden data er sprunget over.`)
                        : (isEn ? `Not enough complete months yet to calculate outdoor temperature correlation.` : `Ikke nok komplette måneder til at beregne sammenhængen med udetemperaturen.`))}
                    ${ins.baseload_kwh_mo != null ? (isEn
                      ? ` Hot-water + standby baseload is <b>~${fmtDec(ins.baseload_kwh_mo, 0)} kWh/mo</b> (~${fmtDec(baseDayKwh, 1)} kWh/day in summer).`
                      : ` Grundlast til varmt brugsvand + tomgang er <b>~${fmtDec(ins.baseload_kwh_mo, 0)} kWh/md</b> (~${fmtDec(baseDayKwh, 1)} kWh/dag om sommeren).`) : ""}
                  </div>`;
                }
                if (!has("daily") || !dailyCorr) return "";
                return `<div class="ins" data-section="ins-temp-corr">
                  <div class="ins-title">🌡️ ${isEn ? `Outdoor temperature correlation (${corrDaysSafe} days)` : `Udetemperatur-sammenhæng (${corrDaysSafe} dage)`}</div>
                  ${isEn
                    ? `Daily consumption shows low correlation with outdoor temperature (R² = ${fmtDec(dailyCorr.r2_pct, 1)}%).`
                    : `Dagligt forbrug følger ikke udetemperaturen tydeligt over de seneste ${corrDaysSafe} dage (R² = ${fmtDec(dailyCorr.r2_pct, 1)}%).`}
                </div>`;
              })() : ""}
              ${showInsHourly ? `<div class="ins" data-section="ins-hourly">
                <div class="ins-title">🚿 ${isEn ? `Daily rhythm (${esc(hr.days_averaged || Object.keys(dy.days || {}).length)}-day MTD)` : `Døgnrytme (${esc(hr.days_averaged || Object.keys(dy.days || {}).length)}-dages MTD)`}</div>
                ${isEn
                  ? `Highest peak hour is <b>${String(peakHourIdx).padStart(2, "0")}:00</b> at <b>${fmtDec(peakHourVal, 2)} kWh</b>${esc(peakInsightSub)}, while baseline sits around ~${fmtDec(minHourVal, 2)} kWh.`
                  : `Højeste spidstime er kl. <b>${String(peakHourIdx).padStart(2, "0")}:00</b> med <b>${fmtDec(peakHourVal, 2)} kWh</b>${esc(peakInsightSub)}, mens bundniveauet ligger på ~${fmtDec(minHourVal, 2)} kWh.`}
              </div>` : ""}
              ${showInsReturnTemp ? `<div class="ins" data-section="ins-temp">
                <div class="ins-title">⚡ ${isEn ? "Return temperature &amp; Cooling" : "Returtemperatur &amp; Afkøling"}</div>
                ${motivationDisabled
                  ? (isEn
                    ? `Current annual average is <b>${fmtDec(rtCur)} °C</b> (no motivation tariff).`
                    : `Aktuelt års-snit er <b>${fmtDec(rtCur)} °C</b> (ingen motivationstarif).`)
                  : (isEn
                    ? `Current annual average is <b>${fmtDec(rtCur)} °C</b>${!allowBonus ? `${rtCur <= penaltyT ? ` (🟢 under limit ≤<b>${penaltyT} °C</b> — no surcharge)` : ` (<b>+${fmtDec(rtCur - penaltyT, 1)} °C</b> over limit <b>${penaltyT} °C</b>)`}${fwdTemp !== null ? ` at supply <b>${fmtDec(fwdTemp)} °C</b>` : ""}` : (singleReturnTarget ? (rtDist < 0 ? ` (🟢 below expected return <b>${bonusT} °C</b>)` : (rtCur > penaltyT ? ` (<b>+${fmtDec(rtCur - penaltyT, 1)} °C</b> over expected return <b>${penaltyT} °C</b>)` : ` (at expected return <b>${bonusT} °C</b>)`)) : (rtDist < 0 ? ` (🟢 in bonus zone below <b>${bonusT} °C</b>)` : ` (<b>${fmtDec(rtDist, 1)} °C</b> from bonus below <b>${bonusT} °C</b>, surcharge above <b>${penaltyT} °C</b>)`))}.`
                    : `Aktuelt års-snit er <b>${fmtDec(rtCur)} °C</b>${!allowBonus ? `${rtCur <= penaltyT ? ` (🟢 under krav ≤<b>${penaltyT} °C</b> — intet gebyr)` : ` (<b>+${fmtDec(rtCur - penaltyT, 1)} °C</b> over krav <b>${penaltyT} °C</b>)`}${fwdTemp !== null ? ` ved fremløb <b>${fmtDec(fwdTemp)} °C</b>` : ""}` : (singleReturnTarget ? (rtDist < 0 ? ` (🟢 under forventet retur <b>${bonusT} °C</b>)` : (rtCur > penaltyT ? ` (<b>+${fmtDec(rtCur - penaltyT, 1)} °C</b> over forventet retur <b>${penaltyT} °C</b>)` : ` (på forventet retur <b>${bonusT} °C</b>)`)) : (rtDist < 0 ? ` (🟢 i bonus-zone under <b>${bonusT} °C</b>)` : ` (<b>${fmtDec(rtDist, 1)} °C</b> fra bonus under <b>${bonusT} °C</b>, gebyr over <b>${penaltyT} °C</b>)`))}.`)}${(fwdTemp !== null && coolCur > 0) ? (isEn ? ` Forward <b>${fmtDec(fwdTemp)} °C</b> → return <b>${fmtDec(rtCur)} °C</b> = cooling <b>${fmtDec(coolCur)} °C</b>.` : ` Fremløb <b>${fmtDec(fwdTemp)} °C</b> → retur <b>${fmtDec(rtCur)} °C</b> = afkøling <b>${fmtDec(coolCur)} °C</b>.`) : ""}${!motivationDisabled && estMotivKr !== null ? (estMotivKr < 0 ? (isEn ? ` Est. annual motivation bonus: <b class="good">-${fmtInt(Math.abs(estMotivKr))} DKK</b>.` : ` Est. årlig motivationsbonus: <b class="good">-${fmtInt(Math.abs(estMotivKr))} kr.</b>`) : (estMotivKr > 0 ? (isEn ? ` Est. annual motivation surcharge: <b class="bad">+${fmtInt(estMotivKr)} DKK</b>.` : ` Est. årligt motivationstillæg: <b class="bad">+${fmtInt(estMotivKr)} kr.</b>`) : "")) : ""}${(typeof latestReading.expected_kwh === "number" && latestReading.expected_kwh > 0 && typeof latestReading.kwh === "number") ? (isEn ? ` Latest day: <b>${fmtDec(latestReading.kwh, 1)} kWh</b> vs. utility expected <b>${fmtDec(latestReading.expected_kwh, 1)} kWh</b>.` : ` Seneste døgn: <b>${fmtDec(latestReading.kwh, 1)} kWh</b> mod værkets forventning <b>${fmtDec(latestReading.expected_kwh, 1)} kWh</b>.`) : ""}
              </div>` : ""}
              ${showInsCooling ? `<div class="ins" data-section="ins-cooling">
                <div class="ins-title">❄️ ${isEn ? "Cooling (ΔT)" : "Afkøling (ΔT)"}</div>
                ${isEn ? "Current cooling average is" : "Aktuelt snit er"} <b>${fmtDec(coolCur)} °C</b>${coolLow !== null ? (coolCur < coolLow ? (isEn ? ` (<b>${fmtDec(coolLow - coolCur, 1)} °C</b> below target range <b>${fmtInt(coolLow)}–${fmtInt(coolHigh ?? coolLow)} °C</b> — higher ΔT is better)` : ` (<b>${fmtDec(coolLow - coolCur, 1)} °C</b> under målinterval <b>${fmtInt(coolLow)}–${fmtInt(coolHigh ?? coolLow)} °C</b> — højere afkøling er bedre)`) : (isEn ? ` (within/above target <b>${fmtInt(coolLow)}${coolHigh !== null ? `–${fmtInt(coolHigh)}` : "+"} °C</b>)` : ` (inden for mål <b>${fmtInt(coolLow)}${coolHigh !== null ? `–${fmtInt(coolHigh)}` : "+"} °C</b>)`)) : ""}.${estMotivKr !== null ? (estMotivKr < 0 ? (isEn ? ` Est. annual bonus: <b class="good">-${fmtInt(Math.abs(estMotivKr))} DKK</b>.` : ` Est. årlig bonus: <b class="good">-${fmtInt(Math.abs(estMotivKr))} kr.</b>`) : (estMotivKr > 0 ? (isEn ? ` Est. annual surcharge: <b class="bad">+${fmtInt(estMotivKr)} DKK</b>.` : ` Est. årligt tillæg: <b class="bad">+${fmtInt(estMotivKr)} kr.</b>`) : "")) : ""}
              </div>` : ""}
              ${showInsBenchmark ? (() => {
                const dec = bmIsM3 ? 2 : 1;
                const yrLbl = bm.year ? ` (${esc(bm.year)})` : "";
                if (bmNorm === null && bm.insufficient_data) {
                  return `<div class="ins" data-section="ins-benchmark">
                    <div class="ins-title">🏘️ ${isEn ? `Property benchmark${yrLbl}` : `Normtal / Sammenligning${yrLbl}`}</div>
                    ${isEn ? "Too few comparable properties in your utility's area to calculate a benchmark." : "For få sammenlignelige boliger hos værket til at beregne normtal."}
                  </div>`;
                }
                const diffPct = (bmReal !== null && bmNorm > 0) ? Math.round(((bmReal - bmNorm) / bmNorm) * 100) : null;
                const diffCls = diffPct !== null ? (diffPct <= 0 ? "good" : (diffPct <= 15 ? "warn" : "bad")) : "";
                const areaTxt = (typeof bm.area_m2 === "number" && Number.isFinite(bm.area_m2) && bm.area_m2 > 0)
                  ? ` (${fmtDec(bm.area_m2, bm.area_m2 % 1 === 0 ? 0 : 1)} m²)`
                  : "";
                const ownTxt = bmReal !== null
                  ? (isEn
                    ? ` Your home${areaTxt}: <b>${fmtDec(bmReal, dec)} ${esc(bmUnit)}</b> (<span class="${diffCls}"><b>${diffPct > 0 ? "+" : ""}${diffPct}%</b></span> vs. similar homes).`
                    : ` Din bolig${areaTxt}: <b>${fmtDec(bmReal, dec)} ${esc(bmUnit)}</b> (<span class="${diffCls}"><b>${diffPct > 0 ? "+" : ""}${diffPct}%</b></span> mod lignende boliger).`)
                  : (bm.realiseret_partial_year
                    ? (isEn ? " Partial benchmark year — own figure omitted." : " Delvist år — eget forbrug pr. m² udeladt.")
                    : "");
                return `<div class="ins" data-section="ins-benchmark">
                  <div class="ins-title">🏘️ ${isEn ? `Property benchmark${yrLbl}` : `Normtal / Sammenligning${yrLbl}`}</div>
                  ${isEn
                    ? `Average for similar properties: <b>${fmtDec(bmNorm, dec)} ${esc(bmUnit)}</b>.`
                    : `Gennemsnit for lignende boliger: <b>${fmtDec(bmNorm, dec)} ${esc(bmUnit)}</b>.`}${ownTxt}
                </div>`;
              })() : ""}
              ${showInsHdd ? `<div class="ins">
                <div class="ins-title">📈 ${isEn ? "Efficiency per degree-day (kWh / HDD17)" : "Effektivitet pr. graddag (kWh / HDD17)"}</div>
                ${esc(hddSummary)}
                <div class="hdd-row">
                  ${hddEntries.map(([y, v]) => `<span class="hdd-pill">${esc(y)}: ${fmtDec(v, 2)}</span>`).join("")}
                </div>
              </div>` : ""}
            </div>
            <div class="tip" id="tip">${esc(t.tip_hint)}</div>
          </div>${isCompact ? "</details>" : ""}` : (chartCount > 0 ? `<div class="tip" id="tip">${esc(t.tip_hint)}</div>` : "")}`}
          <div class="float-tip" id="floatTip" role="tooltip" aria-hidden="true"></div>
        </div>
      `;

      const wrapEl = this.shadowRoot.getElementById("wrap");
      const tip = this.shadowRoot.getElementById("tip");
      const floatTip = this.shadowRoot.getElementById("floatTip");
      if (tip) {
        const positionFloat = (el) => {
          if (!floatTip || !wrapEl || typeof wrapEl.getBoundingClientRect !== "function" || typeof el.getBoundingClientRect !== "function") return;
          const wr = wrapEl.getBoundingClientRect();
          const er = el.getBoundingClientRect();
          if (!wr.width || !er.width) return;
          floatTip.textContent = el.dataset.tip || "";
          const rawX = er.left - wr.left + er.width / 2;
          const clampedX = Math.min(Math.max(120, rawX), Math.max(120, wr.width - 120));
          const topY = er.top - wr.top - 10;
          const flipBelow = topY < 38;
          floatTip.style.left = `${clampedX}px`;
          floatTip.style.top = `${flipBelow ? er.bottom - wr.top + 8 : topY}px`;
          floatTip.classList.toggle("below", flipBelow);
          floatTip.classList.add("on");
          floatTip.setAttribute("aria-hidden", "false");
        };
        const hideFloat = () => {
          if (!floatTip) return;
          floatTip.classList.remove("on");
          floatTip.setAttribute("aria-hidden", "true");
        };
        this.shadowRoot.querySelectorAll("[data-tip]").forEach((el) => {
          const show = () => { tip.textContent = el.dataset.tip; tip.classList.add("on"); positionFloat(el); };
          el.addEventListener("mouseenter", show);
          el.addEventListener("focus", show);
          el.addEventListener("mouseleave", hideFloat);
          el.addEventListener("blur", hideFloat);
          el.addEventListener("pointerdown", show);
          el.addEventListener("click", show);
        });
      }

      this.shadowRoot.querySelectorAll("[data-more-info]").forEach((el) => {
        const open = () => this._openMoreInfo(el.dataset.moreInfo);
        el.addEventListener("click", open);
        el.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            open();
          }
        });
      });
      this.shadowRoot.querySelectorAll("[data-nav]").forEach((el) => {
        el.addEventListener("click", () => {
          if (this._setupOpen) {
            this._setupOpen = false;
            this._syncSetupEscListener(false);
          }
          dfNavigate(el.dataset.nav);
        });
      });

      const sel = this.shadowRoot.getElementById("utilSel");
      if (sel) {
        sel.addEventListener("change", (ev) => {
          this._selectedUtilId = ev.target.value;
          const chosen = UTILITIES.find((u) => u.id === this._selectedUtilId);
          if (chosen) {
            this._wizPortalUrl = chosen.url;
            this._wizLocation = chosen.city;
          }
          this._render();
        });
      }
      const loginBtn = this.shadowRoot.getElementById("loginBtn");
      if (loginBtn) {
        loginBtn.addEventListener("click", () => {
          const portalEl = this.shadowRoot.getElementById("portalUrlInput");
          const chosen = UTILITIES.find((u) => u.id === (this._selectedUtilId || activeUtilId));
          const url = portalEl?.value?.trim() || chosen?.url || activePortalUrl;
          if (/^https?:\/\//i.test(url)) window.open(url, "_blank", "noopener,noreferrer");
        });
      }
      const numOrNull = (id) => {
        const raw = this.shadowRoot.getElementById(id)?.value;
        if (raw === undefined || raw === null || String(raw).trim() === "") return null;
        const n = Number(raw);
        return Number.isFinite(n) ? n : null;
      };
      const readWizPayload = (startSync, completeSetup) => {
        const notifySelEl = this.shadowRoot.getElementById("notifySel");
        const notifyVal = notifySelEl && notifySelEl.value !== "__custom__"
          ? notifySelEl.value.trim()
          : (this.shadowRoot.getElementById("notifyInput")?.value?.trim() ?? notifySvc);
        const p = {
          location_name: this.shadowRoot.getElementById("locInput")?.value?.trim() ?? wizLocation,
          notify_service: notifyVal,
          start_sync: startSync,
          complete_setup: completeSetup,
        };
        if (a.entry_id) p.entry_id = a.entry_id;
        if (backend === "kmd") {
          p.utility_id = this._selectedUtilId || activeUtilId;
          p.portal_url = this.shadowRoot.getElementById("portalUrlInput")?.value?.trim() || wizPortalUrl;
        }
        if (this._wizDisableMotiv !== undefined) {
          p.disable_motivation = Boolean(this._wizDisableMotiv);
        }
        const disMotiv = Boolean(p.disable_motivation ?? wizDisableMotiv);
        if (!disMotiv) {
          const bonusEl = this.shadowRoot.getElementById("bonusInput");
          if (this._wizBonus !== undefined || (bonusEl && String(bonusEl.value ?? "").trim() !== String(bonusT))) {
            const bVal = numOrNull("bonusInput");
            if (bVal !== null) p.bonus_temp = bVal;
          }
          const penaltyEl = this.shadowRoot.getElementById("penaltyInput");
          if (this._wizPenalty !== undefined || (penaltyEl && String(penaltyEl.value ?? "").trim() !== String(penaltyT))) {
            const penVal = numOrNull("penaltyInput");
            if (penVal !== null) p.penalty_temp = penVal;
          }
        }
        const fwdVal = numOrNull("forwardInput");
        if (fwdVal !== null) p.forward_temp = fwdVal;
        const priceVal = numOrNull("priceInput");
        if (priceVal !== null) p.price_dkk_per_kwh = priceVal;
        if (!disMotiv) {
          const motivVal = numOrNull("motivPctInput");
          if (motivVal !== null) p.motivation_pct_per_k = motivVal;
        }
        const fixedM2Val = numOrNull("fixedM2Input");
        if (fixedM2Val !== null) p.fixed_fee_dkk_per_m2_year = fixedM2Val;
        const areaM2Val = numOrNull("areaM2Input");
        if (areaM2Val !== null) p.heated_area_m2 = areaM2Val;
        const fixedYearVal = numOrNull("fixedYearInput");
        if (fixedYearVal !== null) p.fixed_fee_dkk_per_year = fixedYearVal;
        const acontoYearVal = numOrNull("acontoYearInput");
        if (acontoYearVal !== null) p.aconto_dkk_per_year = acontoYearVal;
        const mu = this.shadowRoot.getElementById("mitidUserInput")?.value?.trim();
        if (mu) p.mitid_username = mu;
        return p;
      };
      const notifySel = this.shadowRoot.getElementById("notifySel");
      if (notifySel) {
        notifySel.addEventListener("change", (ev) => {
          if (ev.target.value === "__custom__") {
            this._wizNotifyCustom = true;
          } else {
            this._wizNotifyCustom = false;
            this._wizNotify = ev.target.value;
          }
          this._render();
        });
      }
      [
        ["mitidUserInput", "_wizMitidUser"],
        ["portalUrlInput", "_wizPortalUrl"],
        ["locInput", "_wizLocation"],
        ["bonusInput", "_wizBonus"],
        ["penaltyInput", "_wizPenalty"],
        ["forwardInput", "_wizForward"],
        ["priceInput", "_wizPrice"],
        ["motivPctInput", "_wizMotivPct"],
        ["fixedM2Input", "_wizFixedM2"],
        ["areaM2Input", "_wizAreaM2"],
        ["fixedYearInput", "_wizFixedYear"],
        ["acontoYearInput", "_wizAcontoYear"],
        ["efPriceInput", "_wizEfPrice"],
        ["efBonusInput", "_wizEfBonus"],
        ["efPenaltyInput", "_wizEfPenalty"],
        ["efMotivPctInput", "_wizEfMotivPct"],
        ["efForwardInput", "_wizEfForward"],
        ["efFixedM2Input", "_wizEfFixedM2"],
        ["efAreaM2Input", "_wizEfAreaM2"],
        ["efFixedYearInput", "_wizEfFixedYear"],
        ["efAcontoYearInput", "_wizEfAcontoYear"],
        ["notifyInput", "_wizNotify"],
      ].forEach(([id, prop]) => {
        const el = this.shadowRoot.getElementById(id);
        if (el) el.addEventListener("input", (e) => { this[prop] = e.target.value; });
      });
      [
        ["useStdFixedYearBtn", "fixedYearInput", "_wizFixedYear"],
        ["useEfStdFixedYearBtn", "efFixedYearInput", "_wizEfFixedYear"],
      ].forEach(([btnId, inputId, prop]) => {
        const btn = this.shadowRoot.getElementById(btnId);
        if (btn && suggestedFixedYear !== null) {
          btn.addEventListener("click", () => {
            const valStr = String(suggestedFixedYear);
            this[prop] = valStr;
            const inp = this.shadowRoot.getElementById(inputId);
            if (inp) inp.value = valStr;
          });
        }
      });
      const resetEfAutoAcontoBtn = this.shadowRoot.getElementById("resetEfAutoAcontoBtn");
      if (resetEfAutoAcontoBtn) {
        resetEfAutoAcontoBtn.addEventListener("click", () => {
          this._wizEfAcontoYear = "0";
          const inp = this.shadowRoot.getElementById("efAcontoYearInput");
          if (inp) inp.value = "0";
        });
      }
      const resetEfAutoRetBtn = this.shadowRoot.getElementById("resetEfAutoRetBtn");
      if (resetEfAutoRetBtn) {
        resetEfAutoRetBtn.addEventListener("click", () => {
          this._wizEfBonus = "0";
          this._wizEfPenalty = "0";
          const bInp = this.shadowRoot.getElementById("efBonusInput");
          if (bInp) bInp.value = "0";
          const pInp = this.shadowRoot.getElementById("efPenaltyInput");
          if (pInp) pInp.value = "0";
        });
      }
      [
        ["disableMotivInput", "_wizDisableMotiv"],
        ["efDisableMotivInput", "_wizEfDisableMotiv"],
      ].forEach(([id, prop]) => {
        const el = this.shadowRoot.getElementById(id);
        if (el) {
          el.addEventListener("change", (ev) => {
            this[prop] = Boolean(ev.target.checked);
            this._render();
          });
        }
      });
      const saveTariffBtn = this.shadowRoot.getElementById("saveTariffBtn");
      if (saveTariffBtn && this._hass) {
        saveTariffBtn.addEventListener("click", () => {
          const payload = { complete_setup: true };
          if (a.entry_id) payload.entry_id = a.entry_id;
          else if (activeUtilId) payload.utility_id = activeUtilId;
          const priceVal = numOrNull("efPriceInput");
          if (priceVal !== null) payload.price_dkk_per_kwh = priceVal;
          if (this._wizEfDisableMotiv !== undefined) {
            payload.disable_motivation = Boolean(this._wizEfDisableMotiv);
          }
          const disEfMotiv = Boolean(payload.disable_motivation ?? wizEfDisableMotiv);
          if (!disEfMotiv) {
            const motivVal = numOrNull("efMotivPctInput");
            if (motivVal !== null) payload.motivation_pct_per_k = motivVal;
            const bonusEl = this.shadowRoot.getElementById("efBonusInput");
            const penaltyEl = this.shadowRoot.getElementById("efPenaltyInput");
            const bonusChanged = this._wizEfBonus !== undefined || (bonusEl && String(bonusEl.value ?? "").trim() !== String(defaultEfBonus));
            const penaltyChanged = this._wizEfPenalty !== undefined || (penaltyEl && String(penaltyEl.value ?? "").trim() !== String(defaultEfPenalty));
            const bonusVal = bonusChanged ? numOrNull("efBonusInput") : null;
            const penaltyVal = penaltyChanged ? numOrNull("efPenaltyInput") : null;
            if (bonusVal !== null) payload.bonus_temp = bonusVal;
            if (penaltyVal !== null && penaltyVal > 0) {
              payload.penalty_temp = penaltyVal;
            } else if (bonusVal !== null && bonusVal > 0 && allowBonus) {
              payload.penalty_temp = bonusVal;
            } else if (penaltyVal === 0) {
              payload.penalty_temp = 0;
            } else if (bonusVal === 0 && (a.expected_return_auto === false || singleReturnTarget)) {
              payload.penalty_temp = 0;
            }
          }
          const fwdVal = numOrNull("efForwardInput");
          if (fwdVal !== null) payload.forward_temp = fwdVal;
          const fixedM2Val = numOrNull("efFixedM2Input");
          if (fixedM2Val !== null) payload.fixed_fee_dkk_per_m2_year = fixedM2Val;
          const areaM2Val = numOrNull("efAreaM2Input");
          if (areaM2Val !== null) payload.heated_area_m2 = areaM2Val;
          const fixedYearVal = numOrNull("efFixedYearInput");
          if (fixedYearVal !== null) payload.fixed_fee_dkk_per_year = fixedYearVal;
          const acontoYearVal = numOrNull("efAcontoYearInput");
          if (acontoYearVal !== null) payload.aconto_dkk_per_year = acontoYearVal;
          this._wizEfBonus = undefined;
          this._wizEfPenalty = undefined;
          this._wizEfDisableMotiv = undefined;
          this._setupOpen = false;
          this._callAdminCommand("configure_utility", payload).catch(() => {});
          this._render();
        });
      }
      const startMitidBtn = this.shadowRoot.getElementById("startMitidBtn");
      if (startMitidBtn && this._hass) {
        startMitidBtn.addEventListener("click", () => {
          if (this._startingSync) return;
          const typedUser = this.shadowRoot.getElementById("mitidUserInput")?.value?.trim();
          if (!typedUser && !hasMitidUser) {
            this._mitidErr = isEn
              ? "Please enter your MitID User ID above before starting sync."
              : "Indtast dit MitID Bruger-ID ovenfor før du starter synkronisering.";
            this._render();
            return;
          }
          const payload = readWizPayload(true, false);
          this._wizMitidUser = "";
          this._mitidErr = "";
          this._startingSync = true;
          this._callAdminCommand("configure_utility", payload).catch(() => {});
          this._render();
          this._setTimeout(() => {
            this._startingSync = false;
            if (!this._mitidQr && !this._mitidOtp) this._render();
          }, 5000);
        });
      }
      const completeNowBtn = this.shadowRoot.getElementById("completeNowBtn");
      if (completeNowBtn && this._hass) {
        completeNowBtn.addEventListener("click", () => {
          const payload = readWizPayload(false, true);
          this._wizDisableMotiv = undefined;
          this._setupOpen = false;
          this._callAdminCommand("configure_utility", payload).catch(() => {});
          this._render();
        });
      }
      const saveTokenBtn = this.shadowRoot.getElementById("saveTokenBtn");
      if (saveTokenBtn && this._hass) {
        saveTokenBtn.addEventListener("click", async () => {
          const tok = this.shadowRoot.getElementById("manualTokenInput")?.value?.trim();
          const cid = this.shadowRoot.getElementById("manualCustIdInput")?.value?.trim();
          if (!tok) return;
          this._setupOpen = false;
          try {
            await this._callAdminCommand("configure_utility", readWizPayload(false, true));
            if (this.isConnected === false) return;
            const payload = { access_token: tok };
            if (a.entry_id) payload.entry_id = a.entry_id;
            if (cid) payload.customer_id = cid;
            await this._callAdminCommand("update_token", payload);
          } catch (err) {
            if (this.isConnected === false) return;
            this._mitidErr = String(err?.message || err || (isEn ? "Could not save token." : "Kunne ikke gemme token."));
            this._render();
          }
        });
      }
      const resetSetupBtn = this.shadowRoot.getElementById("resetSetupBtn");
      if (resetSetupBtn && this._hass) {
        resetSetupBtn.addEventListener("click", () => {
          this._setupOpen = false;
          this._hass.callService("kmd_easy_energy", "reset_setup", {});
        });
      }
      const triggerSync = () => {
        if (!this._hass) return;
        const payload = {};
        if (a.entry_id) payload.entry_id = a.entry_id;
        else if (activeUtilId) payload.utility_id = activeUtilId;
        const customBtn = cfg.sync_button_entity;
        if (customBtn && customBtn.startsWith("button.")) {
          this._hass.callService("button", "press", { entity_id: customBtn });
          return;
        }
        if (customBtn && customBtn.startsWith("input_button.")) {
          this._hass.callService("input_button", "press", { entity_id: customBtn });
          return;
        }
        // Prefer the domain sync service (looks up the entry by id / utility_id and
        // works for non-admin wall-tablet users across KMD, E|Forsyning, and Watts On).
        this._hass.callService("kmd_easy_energy", "sync", payload);
      };
      const efSyncBtn = this.shadowRoot.getElementById("efSyncBtn");
      if (efSyncBtn) efSyncBtn.addEventListener("click", triggerSync);
      const syncBtn = this.shadowRoot.getElementById("syncBtn");
      if (syncBtn) syncBtn.addEventListener("click", triggerSync);
      const syncTap = this.shadowRoot.getElementById("syncTap");
      if (syncTap) {
        syncTap.addEventListener("click", triggerSync);
        syncTap.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            triggerSync();
          }
        });
      }
      const onboardCard = this.shadowRoot.getElementById("onboardCard");
      const modalActive = Boolean(onboardCard && showOnboarding && !isInitialSetup);
      if (modalActive) {
        onboardCard.addEventListener("keydown", (ev) => {
          if (ev.key === "Escape") {
            ev.preventDefault?.();
            ev.stopPropagation?.();
            this._setupOpen = false;
            this._pendingSetupFocus = "return";
            this._syncSetupEscListener(false);
            this._render();
          }
        });
      }
      this._syncSetupEscListener(modalActive && this.isConnected !== false);
      ["efPriceInput", "efMotivPctInput", "efBonusInput", "efPenaltyInput", "efForwardInput", "efFixedM2Input", "efAreaM2Input", "efFixedYearInput", "efAcontoYearInput"].forEach((id) => {
        const el = this.shadowRoot.getElementById(id);
        if (el && saveTariffBtn) {
          el.addEventListener("keydown", (ev) => {
            if (ev.key === "Enter") { ev.preventDefault(); saveTariffBtn.click(); }
          });
        }
      });
      const mitidUserEl = this.shadowRoot.getElementById("mitidUserInput");
      if (mitidUserEl && startMitidBtn) {
        mitidUserEl.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter") { ev.preventDefault(); startMitidBtn.click(); }
        });
      }
      const openSetupBtn = this.shadowRoot.getElementById("openSetupBtn");
      if (openSetupBtn) {
        openSetupBtn.addEventListener("click", () => {
          this._setupReturnFocusId = "openSetupBtn";
          this._setupOpen = true;
          this._pendingSetupFocus = "dialog";
          this._render();
        });
      }
      const costHintSetupBtn = this.shadowRoot.getElementById("costHintSetupBtn");
      if (costHintSetupBtn) {
        costHintSetupBtn.addEventListener("click", () => {
          this._setupReturnFocusId = "costHintSetupBtn";
          this._setupOpen = true;
          this._pendingSetupFocus = "dialog";
          this._render();
        });
      }
      const dismissManualHintBtn = this.shadowRoot.getElementById("dismissManualHintBtn");
      if (dismissManualHintBtn && activeManualHint) {
        dismissManualHintBtn.addEventListener("click", () => {
          this._dismissHint(a.entry_id, activeUtilId, activeManualHint.key);
          this._render();
        });
      }
      const closeSetupBtn = this.shadowRoot.getElementById("closeSetupBtn");
      if (closeSetupBtn) {
        closeSetupBtn.addEventListener("click", () => {
          this._wizDisableMotiv = undefined;
          this._wizEfDisableMotiv = undefined;
          this._setupOpen = false;
          this._pendingSetupFocus = "return";
          this._syncSetupEscListener(false);
          this._render();
        });
      }
      const sanitizeIssueNote = (raw) => String(raw || "")
        .replace(/[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}/g, "[email]")
        .replace(/\b\d{6}-?\d{4}\b/g, "[id]")
        .replace(/\?[^\s)]+/g, "")
        .replace(/\b[A-Za-z0-9_-]{24,}\b/g, "[redacted]")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 220);
      const buildFeedbackBody = (kind) => {
        const listedUnits = Array.isArray(a.available_units)
          ? a.available_units.map((u) => u.Name).filter(Boolean)
          : [];
        const inferredUnits = [];
        if (!listedUnits.length) {
          if (yCur > 0 || yPrev > 0 || Object.keys(dy.days || {}).length > 0 || (Array.isArray(hr.kwh) && hr.kwh.length > 0) || has("hourly") || has("daily") || has("monthly")) inferredUnits.push("kWh");
          if (has("volume")) inferredUnits.push("m3");
          if (has("temperatures") || rtCur > 0) inferredUnits.push("°C");
        }
        const units = (listedUnits.length ? listedUnits : inferredUnits).join(", ")
          || (Array.isArray(a.available_units) ? "none" : "ukendt");
        const authMethodLabel = backend === "wattson"
          ? "Watts On (OAuth PKCE)"
          : backend === "eforsyning"
            ? "E|Forsyning (Forbrugernummer / e-mail)"
            : backend === "webtools"
              ? "KMD EnergyKey / Webtools (Brugernavn + adgangskode)"
              : backend === "verdo"
                ? (hasMitid ? "Verdo Selvbetjening (MitID)" : "Verdo Selvbetjening (E-mail + adgangskode)")
                : backend === "forsyningonline"
                  ? (hasMitid ? "Forsyning Online (MitID)" : "Forsyning Online (Brugernavn + adgangskode)")
                  : "Pure-HA MitID (SRP + OIDC PKCE)";
        const integrationVer = a.integration_version ? String(a.integration_version) : "ukendt";
        const lines = [
          `### Utility Verification Report (${kind})`,
          `- **Utility ID:** \`${activeUtilId}\``,
          `- **Utility Name:** ${activeUtil.name}`,
          `- **Portal URL:** ${activePortalUrl}`,
          `- **Status:** ${kind}`,
          `- **Discovered Units:** ${units || "none"}`,
          `- **Direct Temp Unit:** ${Boolean(a.has_direct_temp)}`,
          `- **Auth Method:** ${authMethodLabel}`,
          `- **Card Version:** ${VER}`,
          `- **Integration Version:** ${integrationVer}`,
        ];
        if (kind === "Issue") {
          lines.push(`- **Sync State:** \`${a.sync_state || "idle"}\``);
          if (a.sync_message) {
            lines.push(`- **Last Sync Message:** ${sanitizeIssueNote(a.sync_message)}`);
          }
        }
        if (betaSummary) {
          lines.push(
            ``,
            `#### Sanitized Probe Log (#${betaIssueNum})`,
            "```text",
            betaSummary,
            "```",
          );
        }
        lines.push(
          ``,
          `_Sanitized report: contains no MitID ID, tokens, customer numbers, or consumption values._`,
        );
        return lines.join("\n");
      };
      const openGhFeedback = (kind) => {
        const title = encodeURIComponent(`[Utility ${kind}] ${activeUtil.name} (${activeUtilId})`);
        const body = encodeURIComponent(buildFeedbackBody(kind));
        const lbl = kind === "Confirmed" ? "utility-verification" : "bug";
        window.open(`https://github.com/DKAnord/fjernvarme-dk-ha/issues/new?labels=${lbl}&title=${title}&body=${body}`, "_blank", "noopener");
      };
      const copyFeedback = async () => {
        const txt = buildFeedbackBody(utilStatus === "confirmed" ? "Confirmed" : "Working");
        try { await navigator.clipboard.writeText(txt); } catch (_) { /* ignore */ }
        if (this.isConnected === false) return;
        this._fbCopied = true;
        this._render();
        this._setTimeout(() => { if (this.isConnected === false) return; this._fbCopied = false; this._render(); }, 3000);
      };
      ["fbGithubBtn", "obFbGithubBtn"].forEach((id) => {
        this.shadowRoot.getElementById(id)?.addEventListener("click", () => openGhFeedback("Confirmed"));
      });
      ["fbIssueBtn", "obFbIssueBtn"].forEach((id) => {
        this.shadowRoot.getElementById(id)?.addEventListener("click", () => openGhFeedback("Issue"));
      });
      ["fbCopyBtn", "obFbCopyBtn", "betaCopyLogBtn"].forEach((id) => {
        this.shadowRoot.getElementById(id)?.addEventListener("click", copyFeedback);
      });
      this.shadowRoot.getElementById("betaOpenIssueBtn")?.addEventListener("click", async () => {
        await copyFeedback();
        window.open(`https://github.com/DKAnord/fjernvarme-dk-ha/issues/${betaIssueNum}#new_comment_field`, "_blank", "noopener");
      });
      if (this._pendingSetupFocus === "dialog" && onboardCard && showOnboarding && !isInitialSetup) {
        this._pendingSetupFocus = null;
        const focusTarget = closeSetupBtn || onboardCard;
        if (focusTarget && typeof focusTarget.focus === "function") focusTarget.focus();
      } else if (this._pendingSetupFocus === "return" && !showOnboarding) {
        this._pendingSetupFocus = null;
        const opener = this.shadowRoot.getElementById(this._setupReturnFocusId || "openSetupBtn")
          || this.shadowRoot.getElementById("openSetupBtn");
        if (opener && typeof opener.focus === "function") opener.focus();
      }
    }
  }

  class KmdEasyEnergyCardEditor extends HTMLElement {
    setConfig(config) {
      this._config = { ...(config || {}) };
      if (this._rendered && this.shadowRoot && this.shadowRoot.getElementById("entity")) {
        this._syncControls();
      } else {
        this._render();
      }
    }
    set hass(hass) {
      const hadHass = Boolean(this._hass);
      this._hass = hass;
      if (!this._rendered) this._render();
      else if (!hadHass) this._syncControls();
    }
    _syncControls() {
      if (!this.shadowRoot) return;
      const c = this._config || {};
      const setVal = (id, v) => {
        const el = this.shadowRoot.getElementById(id);
        if (el && el.value !== v) el.value = v;
      };
      setVal("entity", c.entity || "");
      setVal("utility_id", c.utility_id || "");
      setVal("language", c.language === "en" ? "en" : "da");
      setVal("layout", c.layout === "compact" ? "compact" : "full");
      setVal("location", c.location || "");
      setVal("bonus_temp", c.bonus_temp == null ? "" : String(c.bonus_temp));
      setVal("penalty_temp", c.penalty_temp == null ? "" : String(c.penalty_temp));
      const showBar = this.shadowRoot.getElementById("show_sync_bar");
      if (showBar) showBar.checked = c.show_sync_bar !== false;
      const hideHints = this.shadowRoot.getElementById("hide_manual_hints");
      if (hideHints) hideHints.checked = c.hide_manual_hints === true;
    }
    _emit(patch) {
      const next = { ...this._config, ...patch };
      Object.keys(next).forEach((k) => { if (next[k] === undefined || next[k] === "") delete next[k]; });
      this._config = next;
      this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
    }
    _render() {
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      this._rendered = true;
      const c = this._config || {};
      const utilOpts = UTILITIES.map((u) =>
        `<option value="${u.id}" ${c.utility_id === u.id ? "selected" : ""}>${u.status === "confirmed" ? "✅" : "🧪"} ${esc(u.name)}</option>`
      ).join("");
      this.shadowRoot.innerHTML = `
        <style>
          .ed { display: grid; gap: 10px; padding: 8px 0; font-family: inherit; }
          label { display: grid; gap: 4px; font-size: 12.5px; font-weight: 600; min-width: 0; }
          input:not([type="checkbox"]), select { min-height: 44px; box-sizing: border-box; width: 100%; min-width: 0; padding: 8px; border-radius: 8px; border: 1px solid rgba(148,163,184,0.4); background: transparent; color: inherit; }
          input[type="checkbox"] { width: 20px; height: 20px; flex-shrink: 0; }
          .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
          .chk { display: flex; align-items: center; gap: 8px; min-height: 44px; cursor: pointer; }
        </style>
        <div class="ed">
          <label>Overview / Data Sensor
            <input id="entity" value="${esc(c.entity || "")}" placeholder="Auto-detect (*_overview / *_overblik or sensor.kredslob_varme)" />
          </label>
          <label>Utility Login Portal (Smart Dropdown)
            <select id="utility_id"><option value="">Auto from sensor</option>${utilOpts}</select>
          </label>
          <div class="row">
            <label>Language
              <select id="language">
                <option value="da" ${c.language !== "en" ? "selected" : ""}>Dansk</option>
                <option value="en" ${c.language === "en" ? "selected" : ""}>English</option>
              </select>
            </label>
            <label>Layout
              <select id="layout">
                <option value="full" ${c.layout !== "compact" ? "selected" : ""}>Full</option>
                <option value="compact" ${c.layout === "compact" ? "selected" : ""}>Compact (collapsible charts)</option>
              </select>
            </label>
          </div>
          <label>City / Location Label
            <input id="location" value="${esc(c.location || "")}" placeholder="e.g. Aarhus" />
          </label>
          <div class="row">
            <label>Return Bonus (°C, empty = auto)
              <input id="bonus_temp" type="number" step="0.5" value="${esc(c.bonus_temp ?? "")}" placeholder="Auto" />
            </label>
            <label>Return Penalty (°C, empty = auto)
              <input id="penalty_temp" type="number" step="0.5" value="${esc(c.penalty_temp ?? "")}" placeholder="Auto" />
            </label>
          </div>
          <label class="chk">
            <input id="show_sync_bar" type="checkbox" ${c.show_sync_bar !== false ? "checked" : ""} />
            Show top login &amp; sync bar
          </label>
          <label class="chk">
            <input id="hide_manual_hints" type="checkbox" ${c.hide_manual_hints === true ? "checked" : ""} />
            Hide manual input hints
          </label>
        </div>
      `;
      ["entity", "utility_id", "language", "layout", "location"].forEach((id) => {
        this.shadowRoot.getElementById(id).addEventListener("change", (e) => this._emit({ [id]: e.target.value }));
      });
      ["bonus_temp", "penalty_temp"].forEach((id) => {
        this.shadowRoot.getElementById(id).addEventListener("change", (e) => {
          const raw = e.target.value.trim();
          this._emit({ [id]: raw === "" ? undefined : Number(raw) });
        });
      });
      this.shadowRoot.getElementById("show_sync_bar").addEventListener("change", (e) => this._emit({ show_sync_bar: e.target.checked }));
      this.shadowRoot.getElementById("hide_manual_hints").addEventListener("change", (e) => this._emit({ hide_manual_hints: e.target.checked }));
    }
  }

  /* =========================================================================
   * DanskForbrugCard — Samlet Forbrug (Strøm, Elbil, Vand & Fjernvarme)
   * Direct HA Recorder WebSocket engine (zero YAML, zero Spook).
   * ========================================================================= */
  const DF_WD_DA = ["Søn", "Man", "Tir", "Ons", "Tor", "Fre", "Lør"];
  const DF_WD_EN = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const DF_FULL_MO_DA = ["Januar", "Februar", "Marts", "April", "Maj", "Juni", "Juli", "August", "September", "Oktober", "November", "December"];
  const DF_FULL_MO_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const DF_CPH_FMT = typeof Intl !== "undefined" && typeof Intl.DateTimeFormat === "function"
    ? new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Copenhagen", year: "numeric", month: "2-digit", day: "2-digit" })
    : null;

  const dfParseStartMs = (v) => {
    if (typeof v === "number") return v > 1e11 ? v : v * 1000;
    const ms = Date.parse(String(v || ""));
    return Number.isFinite(ms) ? ms : NaN;
  };

  const dfToCphYmd = (ms) => {
    if (!Number.isFinite(ms)) return "";
    const d = new Date(ms);
    if (DF_CPH_FMT && typeof DF_CPH_FMT.formatToParts === "function") {
      try {
        const parts = DF_CPH_FMT.formatToParts(d);
        const y = parts.find((p) => p.type === "year")?.value;
        const m = parts.find((p) => p.type === "month")?.value;
        const day = parts.find((p) => p.type === "day")?.value;
        if (y && m && day) return `${y}-${m}-${day}`;
      } catch (_) { /* ignore */ }
    }
    return new Date(ms + 3600000).toISOString().slice(0, 10);
  };

  const dfFmtDayLabel = (ymd, lang) => {
    const [y, m, d] = String(ymd || "").split("-").map(Number);
    if (!y || !m || !d) return ymd || "";
    const dt = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
    const wd = (lang === "en" ? DF_WD_EN : DF_WD_DA)[dt.getUTCDay()];
    return `${wd} ${d}/${m}`;
  };

  const dfFmtNum = (val, dec = 0, lang = "da") => {
    const n = Number(val);
    if (!Number.isFinite(n)) return "–";
    try {
      return n.toLocaleString(lang === "en" ? "en-GB" : "da-DK", {
        minimumFractionDigits: dec,
        maximumFractionDigits: dec,
      });
    } catch (_) {
      return dec > 0 ? _fmtDec(n, dec, lang) : _fmtInt(n, lang);
    }
  };

  const dfIsSafePath = (path) => typeof path === "string" && /^\/(?!\/)[^\r\n\u0000-\u001f\u007f]*$/.test(path);

  const dfNavigate = (path) => {
    if (!dfIsSafePath(path) || typeof history === "undefined" || typeof location === "undefined") return;
    if (location.pathname === path) return;
    history.pushState(null, "", path);
    if (typeof window !== "undefined" && typeof CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
    }
  };

  const dfCphHour = (ms) => {
    try {
      const hr = Number(new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Copenhagen", hour: "2-digit", hour12: false }).format(new Date(ms)));
      if (Number.isFinite(hr)) return hr === 24 ? 0 : hr;
    } catch (_) { /* fallback */ }
    return new Date(ms + 3600000).getUTCHours();
  };

  const dfCphMidnightMs = (ymd) => {
    const [y, m, d] = String(ymd || "").split("-").map(Number);
    if (!y || !m || !d) return NaN;
    const guess = Date.UTC(y, m - 1, d, 0, 0, 0) - 3600000;
    for (let off = -3; off <= 3; off++) {
      const cand = guess + off * 3600000;
      if (dfToCphYmd(cand) === ymd && dfCphHour(cand) === 0) return cand;
    }
    return guess;
  };

  const dfFindHeatEntity = (states) => {
    const all = Object.values(states || {});
    const isOverview = (s) =>
      typeof s?.entity_id === "string" &&
      s.entity_id.startsWith("sensor.") &&
      Boolean(
        s.attributes?.utility_id ||
        (s.attributes?.portal_url && (s.attributes?.daily || s.attributes?.monthly || s.attributes?.cost_estimate || s.attributes?.backend))
      );
    return (
      all.find((s) => isOverview(s) && (s.entity_id.endsWith("_overview") || s.entity_id.endsWith("_overblik"))) ||
      all.find(isOverview) ||
      null
    );
  };

  const dfEnergyKwhFactor = (unit) => {
    const raw = String(unit || "").trim().toLowerCase().replace(/\s+/g, "");
    if (raw === "wh" || raw === "watthour" || raw === "watt-hour") return 0.001;
    if (raw === "mwh" || raw === "megawatthour" || raw === "megawatt-hour") return 1000;
    if (raw === "gj" || raw === "gigajoule") return 1 / 0.0036;
    return 1;
  };

  class DanskForbrugCard extends HTMLElement {
    setConfig(config) {
      this._config = { language: "da", ...(config || {}) };
      this._activeDetail = null;
      this._embeddedHeatCard = null;
      this._embeddedHeatSig = "";
      this._resolvedEntityId = null;
      this._shellReady = false;
      this._modalRenderedKind = null;
      this._lastSig = null;
      this._statsCacheKey = null;
      this._statsInFlightKey = null;
      this._statsRev = 0;
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      if (typeof this.setAttribute === "function") this.setAttribute("data-kmd-card-version", VER);
      this._fetchStatsIfNeeded();
      this._render();
    }

    connectedCallback() {
      if (!this._onEscKey && typeof window !== "undefined" && typeof window.addEventListener === "function") {
        this._onEscKey = (ev) => {
          if (ev?.key === "Escape" && this._activeDetail) {
            ev.preventDefault?.();
            this._dfPrevDetail = this._activeDetail;
            this._activeDetail = null;
            this._pendingModalFocus = "close";
            this._lastSig = null;
            this._render();
          }
        };
        window.addEventListener("keydown", this._onEscKey);
      }
      if (this.isConnected !== false && this._hass) {
        this._fetchStatsIfNeeded();
        if (this._activeDetail && this._modalRenderedKind === null) {
          this._lastSig = null;
          this._render();
        }
      }
    }

    disconnectedCallback() {
      if (this._onEscKey && typeof window !== "undefined" && typeof window.removeEventListener === "function") {
        window.removeEventListener("keydown", this._onEscKey);
        this._onEscKey = null;
      }
      this._statsInFlightKey = null;
      this._statsLoading = false;
      this._embeddedHeatCard = null;
      this._embeddedHeatSig = "";
      this._modalRenderedKind = null;
    }

    set hass(hass) {
      this._hass = hass;
      const isDark = Boolean(hass?.themes?.darkMode);
      if (typeof this.toggleAttribute === "function") this.toggleAttribute("dark", isDark);
      this._fetchStatsIfNeeded();
      if (this._activeDetail === "heat" && this._embeddedHeatCard && this.isConnected !== false) {
        this._embeddedHeatCard.hass = hass;
      }
      const sig = this._buildSig();
      if (sig === this._lastSig) return;
      this._lastSig = sig;
      this._render();
    }

    getCardSize() { return 8; }
    getGridOptions() { return { columns: "full", rows: "auto", min_columns: 6 }; }
    static getConfigElement() { return document.createElement("dansk-forbrug-card-editor"); }

    static getStubConfig(hass) {
      const states = hass?.states || {};
      const all = Object.values(states);
      const heatSt = dfFindHeatEntity(states);
      const elSt = states["sensor.eloverblik_energy_statistic"]
        ? states["sensor.eloverblik_energy_statistic"]
        : all.find((s) =>
            typeof s?.entity_id === "string" &&
            s.entity_id.startsWith("sensor.") &&
            s.attributes?.device_class === "energy" &&
            ["total", "total_increasing"].includes(s.attributes?.state_class) &&
            ["Wh", "kWh", "MWh", "GJ"].includes(s.attributes?.unit_of_measurement) &&
            /(watts_live|p1.*import|grid.*import|elmaaler|total_energy_import)/i.test(s.entity_id)
          );
      const priceSt = states["sensor.stromligning_current_price_vat"]
        ? states["sensor.stromligning_current_price_vat"]
        : all.find((s) =>
            typeof s?.entity_id === "string" &&
            s.entity_id.startsWith("sensor.") &&
            /(stromligning.*current_price_vat|energi_data_service)/i.test(s.entity_id)
          );
      const waterSt = all.find((s) =>
        typeof s?.entity_id === "string" &&
        s.entity_id.startsWith("sensor.") &&
        (s.entity_id.endsWith("_water_meter_reading") || s.entity_id.endsWith("_cold_water_energy_dashboard"))
      );
      const stub = { language: "da" };
      if (heatSt) stub.entity = heatSt.entity_id;
      if (elSt) stub.el_entity = elSt.entity_id;
      if (priceSt) stub.el_price_entity = priceSt.entity_id;
      if (waterSt) stub.water_entity = waterSt.entity_id;
      return stub;
    }

    _resolveHeatEntity() {
      const cfg = this._config || {};
      if (cfg.entity === "none") return null;
      const states = this._hass?.states || {};
      if (cfg.entity) return states[cfg.entity] || null;
      if (this._resolvedEntityId && states[this._resolvedEntityId]) return states[this._resolvedEntityId];
      this._resolvedEntityId = null;
      const found = dfFindHeatEntity(states);
      if (found) this._resolvedEntityId = found.entity_id;
      return found;
    }

    _resolveWaterEntities() {
      const cfg = this._config || {};
      const wId = String(cfg.water_entity || "").trim();
      if (!wId) return null;
      const states = this._hass?.states || {};
      const m = wId.match(/^(.*)_(cold_water_energy_dashboard|water_meter_reading)$/);
      const prefix = m ? m[1] : "";
      const pick = (suffix) => (prefix && states[`${prefix}_${suffix}`] ? `${prefix}_${suffix}` : "");
      return {
        isMaalerportal: Boolean(prefix),
        statsEntity: pick("cold_water_energy_dashboard") || wId,
        liveEntity: pick("water_meter_reading") || wId,
        minFlowEntity: String(cfg.water_min_flow_entity || "").trim() || pick("min_flow"),
        maxFlowEntity: pick("max_flow"),
        minTempEntity: pick("min_water_temperature"),
        maxTempEntity: pick("max_water_temperature"),
        battDaysEntity: pick("battery_days_remaining"),
      };
    }

    _buildSig() {
      const cfg = this._config || {};
      const st = this._hass?.states || {};
      const heatSt = this._resolveHeatEntity();
      const wInfo = this._resolveWaterEntities();
      const pSibs = this._elPriceSiblingIds(cfg.el_price_entity);
      const elId = String(cfg.el_entity || "").trim();
      const elTotalId = elId.endsWith("_energy_statistic")
        ? elId.replace(/_energy_statistic$/, "_energy_total")
        : (elId.toLowerCase().includes("eloverblik") ? "sensor.eloverblik_energy_total" : "");
      const watchIds = [
        cfg.el_entity,
        elTotalId && st[elTotalId] ? elTotalId : null,
        cfg.el_price_entity,
        ...Object.values(pSibs),
        cfg.ev_entity,
        cfg.water_price_entity,
        wInfo?.liveEntity,
        wInfo?.statsEntity,
        wInfo?.minFlowEntity,
        wInfo?.maxFlowEntity,
        wInfo?.minTempEntity,
        wInfo?.maxTempEntity,
        wInfo?.battDaysEntity,
      ].filter(Boolean);
      const watchSig = watchIds.map((id) => {
        const s = st[id];
        if (!s) return `${id}=?`;
        const uom = s.attributes?.unit_of_measurement || "";
        const extra = id === elTotalId ? `@${s.attributes?.metering_date || s.attributes?.["Metering date"] || ""}` : "";
        return `${id}=${s.state}[${uom}]${extra}`;
      }).join("|");
      const ha = heatSt?.attributes || {};
      const heatSig = heatSt
        ? `${heatSt.entity_id}|${heatSt.state}|${ha.updated || ""}|${ha.cost_estimate?.current_month_kwh ?? ""}|${ha.cost_estimate?.excludes_fixed_fees ?? ""}|${ha.daily?.latest_complete ?? ""}|${ha.cooling?.latest ?? ""}|${ha.settlement?.remaining_dkk ?? ""}|${ha.settlement?.early_period ?? ""}|${ha.settlement?.source ?? ""}|${ha.settlement?.blocked_reason ?? ""}|${(ha.capabilities || []).join(",")}`
        : "noheat";
      return `${VER}|${cfg.language || "da"}|${Boolean(this._hass?.themes?.darkMode)}|${this._activeDetail || ""}|${this._hass?.user?.id || ""}|${Boolean(this._hass?.user?.is_admin)}|${this._statsCacheKey || ""}|${this._statsRev}|${Boolean(this._statsLoading)}|${heatSig}|${watchSig}`;
    }

    _elPriceSiblingIds(priceId) {
      const id = String(priceId || "").trim();
      const m = id.match(/^(sensor\..*?)current_price(_vat)?(.*)$/i);
      if (!m) return {};
      const base = m[1];
      const vat = m[2] || "";
      const suf = m[3] || "";
      return {
        todayMin: `${base}today_min${vat}${suf}`,
        todayMax: `${base}today_max${vat}${suf}`,
        tomMin: `${base}tomorrow_min${vat}${suf}`,
        tomAvail: `binary_sensor.${base.slice(7)}tomorrow_available${vat}${suf}`,
        spot: `${base}spotprice${vat}${suf}`,
      };
    }

    _fetchStatsIfNeeded() {
      if (this.isConnected === false) return;
      const hass = this._hass;
      const cfg = this._config || {};
      if (!hass || typeof hass.callWS !== "function") return;
      const st = hass.states || {};
      const elId = String(cfg.el_entity || "").trim();
      const priceId = String(cfg.el_price_entity || "").trim();
      const evId = String(cfg.ev_entity || "").trim();
      const elUnit = st[elId]?.attributes?.unit_of_measurement || "";
      const evUnit = st[evId]?.attributes?.unit_of_measurement || "";
      const wInfo = this._resolveWaterEntities();
      const wStatsId = wInfo?.statsEntity || "";
      const bucket = Math.floor(Date.now() / 300000);
      const cacheKey = JSON.stringify([
        elId,
        elUnit,
        priceId,
        cfg.el_fixed_price ?? "",
        evId,
        evUnit,
        cfg.ev_hour_offset ?? "",
        wStatsId,
        bucket,
      ]);
      if (this._statsCacheKey === cacheKey || this._statsInFlightKey === cacheKey) return;
      if (!elId && !wStatsId) {
        this._statsRaw = { hour: {}, day: {} };
        this._statsCacheKey = cacheKey;
        this._statsLoading = false;
        this._statsError = "";
        return;
      }

      this._statsInFlightKey = cacheKey;
      this._statsLoading = true;
      this._statsError = "";

      const nowMs = Date.now();
      const hourIds = [...new Set([elId, priceId, evId].filter(Boolean))];
      const calls = [];
      if (hourIds.length > 0 && elId) {
        calls.push(
          hass.callWS({
            type: "recorder/statistics_during_period",
            start_time: new Date(nowMs - 36 * 86400000).toISOString(),
            end_time: new Date(nowMs + 86400000).toISOString(),
            statistic_ids: hourIds,
            period: "hour",
            units: { energy: "kWh" },
            types: ["change", "state", "mean"],
          }).then((res) => ["hour", res || {}])
        );
      }
      if (wStatsId) {
        calls.push(
          hass.callWS({
            type: "recorder/statistics_during_period",
            start_time: new Date(nowMs - 40 * 86400000).toISOString(),
            end_time: new Date(nowMs + 86400000).toISOString(),
            statistic_ids: [wStatsId],
            period: "day",
            types: ["change", "state"],
          }).then((res) => ["day", res || {}])
        );
      }

      Promise.all(calls)
        .then((results) => {
          if (this.isConnected === false || this._statsInFlightKey !== cacheKey) return;
          const nextRaw = { hour: {}, day: {} };
          for (const [kind, payload] of results) {
            nextRaw[kind] = payload || {};
          }
          this._statsRaw = nextRaw;
          this._statsCacheKey = cacheKey;
          this._statsInFlightKey = null;
          this._statsLoading = false;
          this._statsError = "";
          this._statsRev += 1;
          this._lastSig = null;
          this._render();
        })
        .catch((err) => {
          if (this.isConnected === false || this._statsInFlightKey !== cacheKey) return;
          this._statsRaw = this._statsRaw || { hour: {}, day: {} };
          this._statsCacheKey = cacheKey;
          this._statsInFlightKey = null;
          this._statsLoading = false;
          this._statsError = String(err?.message || err || "Statistikfejl");
          this._statsRev += 1;
          this._lastSig = null;
          this._render();
        });
    }

    _computeElStats(hourMap) {
      const cfg = this._config || {};
      const st = this._hass?.states || {};
      const elId = String(cfg.el_entity || "").trim();
      if (!elId) return null;

      const priceId = String(cfg.el_price_entity || "").trim();
      const evId = String(cfg.ev_entity || "").trim();
      const lang = cfg.language === "en" ? "en" : "da";
      const fixedP = Number(cfg.el_fixed_price);
      const liveP = priceId ? parseFloat(st[priceId]?.state) : NaN;
      const fallbackPrice = (Number.isFinite(fixedP) && fixedP > 0)
        ? fixedP
        : (Number.isFinite(liveP) ? liveP : 0);

      const priceByHour = new Map();
      const dayPriceBuckets = new Map();
      const priceRows = (priceId && Array.isArray(hourMap?.[priceId])) ? hourMap[priceId] : [];
      for (const r of priceRows) {
        const rawMs = dfParseStartMs(r?.start);
        if (!Number.isFinite(rawMs)) continue;
        const hms = Math.round(rawMs / 3600000) * 3600000;
        const v = Number.isFinite(Number(r.mean))
          ? Number(r.mean)
          : (r.state !== null && r.state !== undefined && Number.isFinite(Number(r.state)) ? Number(r.state) : null);
        if (v === null) continue;
        priceByHour.set(hms, v);
        const ymd = dfToCphYmd(hms);
        if (!dayPriceBuckets.has(ymd)) dayPriceBuckets.set(ymd, []);
        dayPriceBuckets.get(ymd).push(v);
      }
      const dayMeanPrice = new Map();
      for (const [ymd, arr] of dayPriceBuckets.entries()) {
        if (arr.length > 0) dayMeanPrice.set(ymd, arr.reduce((a, b) => a + b, 0) / arr.length);
      }

      const dayKwh = new Map();
      const dayKr = new Map();
      const hourKwh = new Map();
      const hourKr = new Map();
      const elRows = Array.isArray(hourMap?.[elId]) ? hourMap[elId] : [];
      for (const r of elRows) {
        if (r?.change === null || r?.change === undefined) continue;
        const ch = Number(r.change);
        if (!Number.isFinite(ch) || ch < 0) continue;
        const rawMs = dfParseStartMs(r.start);
        if (!Number.isFinite(rawMs)) continue;
        const hms = Math.round(rawMs / 3600000) * 3600000;
        const ymd = dfToCphYmd(hms);
        const p = priceByHour.has(hms)
          ? priceByHour.get(hms)
          : (dayMeanPrice.has(ymd) ? dayMeanPrice.get(ymd) : fallbackPrice);
        const kr = ch * p;
        dayKwh.set(ymd, (dayKwh.get(ymd) || 0) + ch);
        dayKr.set(ymd, (dayKr.get(ymd) || 0) + kr);
        hourKwh.set(hms, (hourKwh.get(hms) || 0) + ch);
        hourKr.set(hms, (hourKr.get(hms) || 0) + kr);
      }

      const days = [...dayKwh.keys()].sort();
      while (days.length > 0 && (dayKwh.get(days[days.length - 1]) || 0) <= 0.001) {
        days.pop();
      }

      const nowMs = Date.now();
      const todayYmd = dfToCphYmd(nowMs);
      const isEloverblik = elId.toLowerCase().includes("eloverblik");
      if (isEloverblik) {
        const elPrefix = elId.endsWith("_energy_statistic")
          ? elId.replace(/_energy_statistic$/, "")
          : "sensor.eloverblik";
        const totalSt = st[`${elPrefix}_energy_total`];
        const mDate = String(totalSt?.attributes?.metering_date || totalSt?.attributes?.["Metering date"] || "").trim();
        const mTotal = parseFloat(totalSt?.state) * dfEnergyKwhFactor(totalSt?.attributes?.unit_of_measurement);
        if (
          /^\d{4}-\d{2}-\d{2}$/.test(mDate) &&
          mDate < todayYmd &&
          Number.isFinite(mTotal) &&
          mTotal > 0.01 &&
          (dayKwh.get(mDate) || 0) <= 0.001
        ) {
          const midMs = dfCphMidnightMs(mDate);
          const rescueHours = [];
          const fallbackHours = [];
          let sumMatched = 0;
          let sumAny = 0;
          for (let h = 0; h < 24; h++) {
            const hSt = st[`${elPrefix}_energy_${h}_${h + 1}`];
            const hv = parseFloat(hSt?.state) * dfEnergyKwhFactor(hSt?.attributes?.unit_of_measurement);
            const hDate = String(hSt?.attributes?.metering_date || hSt?.attributes?.["Metering date"] || "").trim();
            if (Number.isFinite(hv) && hv >= 0) {
              fallbackHours.push({ h, hv });
              sumAny += hv;
              if (!hDate || hDate === mDate) {
                rescueHours.push({ h, hv });
                sumMatched += hv;
              }
            }
          }
          let chosenHours = [];
          if (sumMatched > 0.01 && Math.abs(sumMatched - mTotal) <= Math.max(0.5, mTotal * 0.05)) {
            chosenHours = rescueHours;
          } else if (sumAny > 0.01 && Math.abs(sumAny - mTotal) <= Math.max(0.5, mTotal * 0.05) && rescueHours.length === 0) {
            chosenHours = fallbackHours;
          } else {
            const perH = mTotal / 24;
            for (let h = 0; h < 24; h++) chosenHours.push({ h, hv: perH });
          }
          let rescueKwh = 0;
          let rescueKr = 0;
          for (const { h, hv } of chosenHours) {
            const hms = Number.isFinite(midMs) ? midMs + h * 3600000 : NaN;
            const p = (Number.isFinite(hms) && priceByHour.has(hms))
              ? priceByHour.get(hms)
              : (dayMeanPrice.has(mDate) ? dayMeanPrice.get(mDate) : fallbackPrice);
            rescueKwh += hv;
            rescueKr += hv * p;
            if (Number.isFinite(hms)) {
              hourKwh.set(hms, (hourKwh.get(hms) || 0) + hv);
              hourKr.set(hms, (hourKr.get(hms) || 0) + hv * p);
            }
          }
          if (rescueKwh > 0.01) {
            dayKwh.set(mDate, rescueKwh);
            dayKr.set(mDate, rescueKr);
            if (!days.includes(mDate)) {
              days.push(mDate);
              days.sort();
            }
          }
        }
      }

      const dayEvKwh = new Map();
      const dayEvKr = new Map();
      if (evId && Array.isArray(hourMap?.[evId])) {
        const rawOff = cfg.ev_hour_offset;
        const offsetHours = (rawOff !== undefined && rawOff !== null && rawOff !== "" && Number.isFinite(Number(rawOff)))
          ? Number(rawOff)
          : (elId.toLowerCase().includes("eloverblik") ? -1 : 0);
        for (const r of hourMap[evId]) {
          if (r?.change === null || r?.change === undefined) continue;
          const k = Number(r.change);
          if (!Number.isFinite(k) || k <= 0) continue;
          const rawMs = dfParseStartMs(r.start);
          if (!Number.isFinite(rawMs)) continue;
          const hms = Math.round(rawMs / 3600000) * 3600000 + offsetHours * 3600000;
          const ymd = dfToCphYmd(hms);
          const hk = hourKwh.get(hms) || 0;
          const hc = hourKr.get(hms);
          const p = (hk > 0 && Number.isFinite(hc))
            ? (hc / hk)
            : (priceByHour.has(hms) ? priceByHour.get(hms) : (dayMeanPrice.has(ymd) ? dayMeanPrice.get(ymd) : fallbackPrice));
          dayEvKwh.set(ymd, (dayEvKwh.get(ymd) || 0) + k);
          dayEvKr.set(ymd, (dayEvKr.get(ymd) || 0) + k * p);
        }
      }

      const curYm = todayYmd.slice(0, 7);
      const completeDays = days.filter((d) => d < todayYmd);

      let mtdKwh = 0, mtdKr = 0, mtdEvKwh = 0, mtdEvKr = 0, mtdDays = 0;
      for (const d of days) {
        if (!d.startsWith(curYm)) continue;
        const dk = dayKwh.get(d) || 0;
        const dc = dayKr.get(d) || 0;
        if (dk > 0.001) mtdDays += 1;
        const dev = Math.min(dayEvKwh.get(d) || 0, dk);
        const devc = Math.min(dayEvKr.get(d) || 0, dc);
        mtdKwh += dk;
        mtdKr += dc;
        mtdEvKwh += dev;
        mtdEvKr += devc;
      }

      const latestDay = completeDays.length
        ? completeDays[completeDays.length - 1]
        : (days.length ? days[days.length - 1] : null);
      const last30 = completeDays.slice(-30);
      let avg30Kwh = null, avg30Kr = null, base30Kwh = null, base30Kr = null;
      if (last30.length > 0) {
        let sumK = 0, sumC = 0, sumBK = 0, sumBC = 0;
        for (const d of last30) {
          const dk = dayKwh.get(d) || 0;
          const dc = dayKr.get(d) || 0;
          const dev = Math.min(dayEvKwh.get(d) || 0, dk);
          const devc = Math.min(dayEvKr.get(d) || 0, dc);
          sumK += dk;
          sumC += dc;
          sumBK += Math.max(dk - dev, 0);
          sumBC += Math.max(dc - devc, 0);
        }
        avg30Kwh = sumK / last30.length;
        avg30Kr = sumC / last30.length;
        base30Kwh = sumBK / last30.length;
        base30Kr = sumBC / last30.length;
      }

      const useTodayInSeries = !isEloverblik && (dayKwh.get(todayYmd) || 0) > 0.01;
      const baseSeriesDays = useTodayInSeries ? days : (completeDays.length >= 1 ? completeDays : days);
      const mapElSeries = (arr) => arr.map((d) => {
        const dk = dayKwh.get(d) || 0;
        const dc = dayKr.get(d) || 0;
        const dev = Math.min(dayEvKwh.get(d) || 0, dk);
        const devc = Math.min(dayEvKr.get(d) || 0, dc);
        return {
          d,
          lbl: dfFmtDayLabel(d, lang),
          kwh: Number(dk.toFixed(1)),
          kr: Math.round(dc),
          ev_kwh: Number(dev.toFixed(1)),
          house_kwh: Number(Math.max(dk - dev, 0).toFixed(1)),
          ev_kr: Math.round(devc),
        };
      });
      const series_30d = mapElSeries(baseSeriesDays.slice(-30));
      const series_7d = series_30d.slice(-7);

      const mtdKrInt = Math.round(mtdKr);
      const mtdEvKrInt = Math.min(Math.round(mtdEvKr), mtdKrInt);
      return {
        latest_d: latestDay,
        latest_lbl: latestDay ? dfFmtDayLabel(latestDay, lang) : (lang === "en" ? "Latest day" : "Seneste dag"),
        latest_kwh: latestDay ? (dayKwh.get(latestDay) || 0) : null,
        latest_kr: latestDay ? (dayKr.get(latestDay) || 0) : null,
        mtd_kwh: Number(mtdKwh.toFixed(1)),
        mtd_kr: mtdKrInt,
        mtd_ev_kwh: Number(mtdEvKwh.toFixed(1)),
        mtd_ev_kr: mtdEvKrInt,
        mtd_house_kwh: Number(Math.max(mtdKwh - mtdEvKwh, 0).toFixed(1)),
        mtd_house_kr: Math.max(mtdKrInt - mtdEvKrInt, 0),
        mtd_days: mtdDays,
        avg30_kwh: avg30Kwh,
        avg30_kr: avg30Kr,
        base30_kwh: base30Kwh,
        base30_kr: base30Kr,
        series_7d,
        series_30d,
        hasCost: Boolean(priceId || (Number.isFinite(fixedP) && fixedP > 0) || priceByHour.size > 0),
        isEloverblik,
      };
    }

    _parseElPrices(todayYmd, tomorrowYmd) {
      const cfg = this._config || {};
      const st = this._hass?.states || {};
      const isEn = cfg.language === "en";
      const priceId = String(cfg.el_price_entity || "").trim();
      const fixedP = Number(cfg.el_fixed_price);
      const pSt = priceId ? st[priceId] : null;
      const pAttr = pSt?.attributes || {};
      const liveStateP = pSt ? parseFloat(pSt.state) : NaN;
      const nowPrice = Number.isFinite(liveStateP)
        ? liveStateP
        : (Number.isFinite(fixedP) && fixedP > 0 ? fixedP : NaN);

      const nowMs = Date.now();
      const todayMid = dfCphMidnightMs(todayYmd);
      const tomMid = dfCphMidnightMs(tomorrowYmd);
      const todayArr = [];
      const tomArr = [];
      const slotMap = new Map();
      const putSlot = (rawMs, val, fallbackYmd, fallbackIdx) => {
        if (!Number.isFinite(val)) return;
        let ms = Number.isFinite(rawMs) ? Math.round(rawMs / 3600000) * 3600000 : NaN;
        if (!Number.isFinite(ms) && fallbackYmd) {
          const baseMid = fallbackYmd === tomorrowYmd ? tomMid : todayMid;
          if (Number.isFinite(baseMid)) ms = baseMid + fallbackIdx * 3600000;
        }
        if (!Number.isFinite(ms)) return;
        const ymd = dfToCphYmd(ms);
        if (ymd !== todayYmd && ymd !== tomorrowYmd) return;
        const hour = dfCphHour(ms);
        slotMap.set(ms, {
          ms,
          ymd,
          hour,
          lbl: `${String(hour).padStart(2, "0")}:00`,
          price: val,
          isToday: ymd === todayYmd,
          isTomorrow: ymd === tomorrowYmd,
          isNow: ms <= nowMs && nowMs < ms + 3600000,
          inBestWindow: false,
        });
      };

      if (Array.isArray(pAttr.prices)) {
        for (const item of pAttr.prices) {
          const val = Number(item?.price ?? item?.value);
          if (!Number.isFinite(val)) continue;
          const ms = dfParseStartMs(item?.start || item?.hour);
          if (Number.isFinite(ms)) {
            const ymd = dfToCphYmd(ms);
            if (ymd === todayYmd) todayArr.push(val);
            else if (ymd === tomorrowYmd) tomArr.push(val);
            putSlot(ms, val, ymd, 0);
          } else {
            todayArr.push(val);
          }
        }
      }
      if (Array.isArray(pAttr.raw_today)) {
        pAttr.raw_today.forEach((item, idx) => {
          const val = Number(item?.price ?? item?.value ?? item);
          if (!Number.isFinite(val)) return;
          todayArr.push(val);
          const ms = item && typeof item === "object" ? dfParseStartMs(item.start || item.hour) : NaN;
          putSlot(ms, val, todayYmd, idx);
        });
      } else if (Array.isArray(pAttr.today)) {
        pAttr.today.forEach((item, idx) => {
          const val = Number(item);
          if (!Number.isFinite(val)) return;
          todayArr.push(val);
          putSlot(NaN, val, todayYmd, idx);
        });
      }
      const rawTomOk = pAttr.tomorrow_valid !== false;
      if (rawTomOk && Array.isArray(pAttr.raw_tomorrow)) {
        pAttr.raw_tomorrow.forEach((item, idx) => {
          const val = Number(item?.price ?? item?.value ?? item);
          if (!Number.isFinite(val)) return;
          tomArr.push(val);
          const ms = item && typeof item === "object" ? dfParseStartMs(item.start || item.hour) : NaN;
          putSlot(ms, val, tomorrowYmd, idx);
        });
      } else if (rawTomOk && Array.isArray(pAttr.tomorrow)) {
        pAttr.tomorrow.forEach((item, idx) => {
          const val = Number(item);
          if (!Number.isFinite(val)) return;
          tomArr.push(val);
          putSlot(NaN, val, tomorrowYmd, idx);
        });
      }

      const hourlySlots = [...slotMap.values()].sort((a, b) => a.ms - b.ms);
      const upcoming = hourlySlots.filter((s) => s.ms + 3600000 > nowMs);
      let bestWindow = null;
      if (upcoming.length >= 3) {
        let bestAvg = Infinity;
        let bestIdx = -1;
        for (let i = 0; i <= upcoming.length - 3; i++) {
          if (upcoming[i + 2].ms - upcoming[i].ms <= 2 * 3600000 + 900000) {
            const avg = (upcoming[i].price + upcoming[i + 1].price + upcoming[i + 2].price) / 3;
            if (avg < bestAvg) {
              bestAvg = avg;
              bestIdx = i;
            }
          }
        }
        if (bestIdx >= 0) {
          for (let k = 0; k < 3; k++) upcoming[bestIdx + k].inBestWindow = true;
          const s0 = upcoming[bestIdx];
          const s2 = upcoming[bestIdx + 2];
          const endHr = (s2.hour + 1) % 24;
          bestWindow = {
            hours: 3,
            startLbl: s0.lbl,
            endLbl: `${String(endHr).padStart(2, "0")}:00`,
            dayTag: s0.isTomorrow ? (isEn ? "Tomorrow" : "I morgen") : (isEn ? "Today" : "I dag"),
            avgPrice: bestAvg,
          };
        }
      }
      if (!bestWindow && upcoming.length >= 1) {
        let minS = upcoming[0];
        for (const s of upcoming) {
          if (s.price < minS.price) minS = s;
        }
        minS.inBestWindow = true;
        const endHr = (minS.hour + 1) % 24;
        bestWindow = {
          hours: 1,
          startLbl: minS.lbl,
          endLbl: `${String(endHr).padStart(2, "0")}:00`,
          dayTag: minS.isTomorrow ? (isEn ? "Tomorrow" : "I morgen") : (isEn ? "Today" : "I dag"),
          avgPrice: minS.price,
        };
      }

      const sibs = this._elPriceSiblingIds(priceId);
      const sibMin = sibs.todayMin ? parseFloat(st[sibs.todayMin]?.state) : NaN;
      const sibMax = sibs.todayMax ? parseFloat(st[sibs.todayMax]?.state) : NaN;
      const sibTomAvail = sibs.tomAvail && st[sibs.tomAvail] ? st[sibs.tomAvail].state === "on" : null;
      const sibTomMin = sibs.tomMin ? parseFloat(st[sibs.tomMin]?.state) : NaN;
      const sibSpot = sibs.spot ? parseFloat(st[sibs.spot]?.state) : NaN;

      const todayMin = Number.isFinite(sibMin) ? sibMin : (todayArr.length ? Math.min(...todayArr) : NaN);
      const todayMax = Number.isFinite(sibMax) ? sibMax : (todayArr.length ? Math.max(...todayArr) : NaN);
      const tomMin = Number.isFinite(sibTomMin) ? sibTomMin : (tomArr.length ? Math.min(...tomArr) : NaN);
      const tomAvail = sibTomAvail !== null ? sibTomAvail : Number.isFinite(tomMin);
      const spotNow = Number.isFinite(sibSpot) ? sibSpot : NaN;
      const tariffNow = (Number.isFinite(nowPrice) && Number.isFinite(spotNow))
        ? Math.max(nowPrice - spotNow, 0)
        : NaN;

      return { nowPrice, todayMin, todayMax, tomAvail, tomMin, spotNow, tariffNow, hourlySlots, bestWindow };
    }

    _computeWaterStats(dayMap, wInfo, priceM3) {
      if (!wInfo) return null;
      const cfg = this._config || {};
      const st = this._hass?.states || {};
      const lang = cfg.language === "en" ? "en" : "da";
      const statsId = wInfo.statsEntity;
      const liveId = wInfo.liveEntity;
      const uom = st[statsId]?.attributes?.unit_of_measurement || st[liveId]?.attributes?.unit_of_measurement || "m³";
      const toM3 = (uom === "L" || uom === "l") ? 0.001 : 1;

      const rows = (Array.isArray(dayMap?.[statsId]) ? [...dayMap[statsId]] : [])
        .sort((a, b) => dfParseStartMs(a?.start) - dfParseStartMs(b?.start));

      const dayM3 = new Map();
      let prevState = null;
      let latestStatsState = NaN;
      for (const r of rows) {
        const ms = dfParseStartMs(r?.start);
        if (!Number.isFinite(ms)) continue;
        const ymd = dfToCphYmd(ms);
        const hasState = r.state !== null && r.state !== undefined && Number.isFinite(Number(r.state));
        if (hasState) {
          const stv = Number(r.state);
          latestStatsState = stv * toM3;
          if (prevState !== null && stv >= prevState) {
            const delta = (stv - prevState) * toM3;
            if (delta < 50) dayM3.set(ymd, delta);
          }
          prevState = stv;
        } else if (r.change !== null && r.change !== undefined && Number.isFinite(Number(r.change))) {
          const delta = Number(r.change) * toM3;
          if (delta >= 0 && delta < 50) dayM3.set(ymd, delta);
        }
      }

      const nowMs = Date.now();
      const todayYmd = dfToCphYmd(nowMs);
      const yestYmd = dfToCphYmd(nowMs - 86400000);
      const curYm = todayYmd.slice(0, 7);
      const wDays = [...dayM3.keys()].sort();
      const wMtdDays = wDays.filter((d) => d.startsWith(curYm));
      let mtdM3 = 0;
      for (const d of wMtdDays) mtdM3 += dayM3.get(d) || 0;

      const completeWDays = wDays.filter((d) => d < todayYmd);
      const avgSlice = completeWDays.slice(-30);
      const avg30M3 = avgSlice.length > 0
        ? avgSlice.reduce((acc, d) => acc + (dayM3.get(d) || 0), 0) / avgSlice.length
        : null;

      const todayM3 = dayM3.has(todayYmd) ? dayM3.get(todayYmd) : null;
      const yKey = dayM3.has(yestYmd) ? yestYmd : (completeWDays.length ? completeWDays[completeWDays.length - 1] : "");
      const yestM3 = yKey ? (dayM3.get(yKey) || 0) : null;

      const series_30d = wDays.slice(-30).map((d) => {
        const m3 = dayM3.get(d) || 0;
        return {
          d,
          lbl: dfFmtDayLabel(d, lang),
          l: Math.round(m3 * 1000),
          kr: Number((m3 * priceM3).toFixed(1)),
        };
      });
      const series_7d = series_30d.slice(-7);

      const liveStateVal = parseFloat(st[liveId]?.state);
      const meterM3 = Number.isFinite(liveStateVal)
        ? liveStateVal * toM3
        : (Number.isFinite(latestStatsState) ? latestStatsState : NaN);

      return {
        meterM3,
        today_l: todayM3 !== null ? Math.round(todayM3 * 1000) : null,
        today_kr: todayM3 !== null ? Number((todayM3 * priceM3).toFixed(1)) : null,
        yest_d: yKey,
        yest_l: yestM3 !== null ? Math.round(yestM3 * 1000) : null,
        yest_kr: yestM3 !== null ? Number((yestM3 * priceM3).toFixed(1)) : null,
        mtd_m3: Number(mtdM3.toFixed(2)),
        mtd_kr: Math.round(mtdM3 * priceM3),
        mtd_days: wMtdDays.length,
        avg30_l: avg30M3 !== null ? Math.round(avg30M3 * 1000) : null,
        avg30_kr: avg30M3 !== null ? Number((avg30M3 * priceM3).toFixed(1)) : null,
        series_7d,
        series_30d,
      };
    }

    _renderDetailModal(ctx) {
      const active = this._activeDetail;
      if (!active) return "";
      const {
        isEn, fmtNum, cfg, st,
        hasEl, hasEv, hasWater, hasHeat,
        elStats, elPrices, elMtdKwh, elMtdKr, elEvPct,
        wInfo, wStats, wPriceM3, wMtdKr,
        heatSt, emptyMsg,
      } = ctx;

      if (active === "el" && !hasEl) return "";
      if (active === "water" && !hasWater) return "";
      if (active === "heat" && !hasHeat) return "";

      const tabs = [
        hasEl ? ["el", `⚡ ${isEn ? "Electricity" : "Strøm"}`] : null,
        hasWater ? ["water", `💧 ${isEn ? "Water" : "Vand"}`] : null,
        hasHeat ? ["heat", `🔥 ${isEn ? "Heating" : "Fjernvarme"}`] : null,
      ].filter(Boolean);

      const title = active === "el"
        ? `⚡ ${isEn ? "Electricity & Hourly Prices" : "Strøm & timepriser"}`
        : active === "water"
          ? `💧 ${isEn ? "Water & Meter Details" : "Vand & målerdetaljer"}`
          : `🔥 ${isEn ? "District Heating — Full Dashboard" : "Fjernvarme — fuldt overblik"}`;

      const renderMultiBars = (bars, colorClass, unitSuffix, dec = 0, stackColorClass = null) => {
        if (!bars || !bars.length) return `<div class="empty-bars">${esc(emptyMsg)}</div>`;
        const maxVal = Math.max(...bars.map((b) => Number(b.val) || 0), 1);
        const lblStep = Math.max(1, Math.ceil(bars.length / 6));
        return `
          <div class="mbars" style="grid-template-columns:repeat(${bars.length}, minmax(0, 1fr))">
            ${bars.map((b, idx) => {
              const v = Math.max(Number(b.val) || 0, 0);
              const pct = v > 0 ? Math.max(Math.round((v / maxVal) * 100), 6) : 3;
              const stackV = stackColorClass ? Math.min(Math.max(Number(b.stackVal) || 0, 0), v) : 0;
              const baseV = Math.max(v - stackV, 0);
              let inner;
              if (stackColorClass && stackV > 0 && v > 0) {
                const stackPct = Math.max(Math.round((stackV / v) * 100), 6);
                const basePct = baseV > 0 ? Math.max(100 - stackPct, 4) : 0;
                const adjStackPct = basePct > 0 ? (100 - basePct) : 100;
                inner = `
                  <div class="bar-stack" style="height:${pct}%">
                    <div class="bar-seg ${stackColorClass}${basePct > 0 ? " bar-seg-sep" : ""}" style="height:${adjStackPct}%"></div>
                    ${basePct > 0 ? `<div class="bar-seg ${colorClass}" style="height:${basePct}%"></div>` : ""}
                  </div>
                `;
              } else {
                inner = `<div class="bar-fill ${colorClass}" style="height:${pct}%"></div>`;
              }
              const showLbl = idx === 0 || idx === bars.length - 1 || idx % lblStep === 0;
              const dShort = b.shortDate || "";
              return `
                <div class="mbar-col" title="${esc(b.lbl)}: ${esc(fmtNum(v, dec))} ${esc(unitSuffix)}${b.sub ? " (" + esc(b.sub) + ")" : ""}">
                  <div class="mbar-track">${inner}</div>
                  <div class="mbar-lbl">${showLbl ? esc(dShort) : ""}</div>
                </div>
              `;
            }).join("")}
          </div>
        `;
      };

      let bodyHtml = "";
      if (active === "el" && elStats && elPrices) {
        const slots = Array.isArray(elPrices.hourlySlots) ? elPrices.hourlySlots : [];
        const hasPrices = slots.length > 0;
        const bw = elPrices.bestWindow;
        const spotLine = Number.isFinite(elPrices.spotNow)
          ? `Spot ${fmtNum(elPrices.spotNow, 2)} + ${isEn ? "tariffs" : "tarif/afgift"} ${fmtNum(elPrices.tariffNow, 2)} kr.`
          : (Number.isFinite(elPrices.todayMin)
            ? `${isEn ? "Today" : "I dag"} ${fmtNum(elPrices.todayMin, 2)}–${fmtNum(elPrices.todayMax, 2)} kr.`
            : "–");
        const bestValTxt = bw ? `${bw.dayTag} kl. ${bw.startLbl}–${bw.endLbl}` : "–";
        const bestSubTxt = bw ? `${isEn ? "Avg" : "Snit"} ${fmtNum(bw.avgPrice, 2)} kr/kWh` : (isEn ? "No hourly prices" : "Ingen timepriser");

        let priceChartHtml = "";
        if (hasPrices) {
          const vals = slots.map((s) => s.price);
          const minP = Math.min(0, ...vals);
          const maxP = Math.max(1.0, ...vals);
          const spanP = Math.max(maxP - minP, 0.25);
          priceChartHtml = `
            <div class="chart-box">
              <div class="chart-head">
                <div class="chart-title">${isEn ? "Hourly electricity prices (kr/kWh)" : "Timepriser time for time (kr/kWh)"}</div>
                <div class="mini-leg">
                  <span class="mini-leg-item"><span class="mini-dot" style="background:#22c55e"></span>&lt; 1,80</span>
                  <span class="mini-leg-item"><span class="mini-dot" style="background:#f59e0b"></span>1,80–3,00</span>
                  <span class="mini-leg-item"><span class="mini-dot" style="background:#ef4444"></span>&gt; 3,00</span>
                  ${bw ? `<span class="mini-leg-item"><span class="mini-dot" style="background:#38bdf8"></span>★ ${isEn ? "Best 3h" : "Billigste 3t"}</span>` : ""}
                </div>
              </div>
              <div class="pbars" style="grid-template-columns:repeat(${slots.length}, minmax(0, 1fr))">
                ${slots.map((s, idx) => {
                  const pct = Math.max(Math.round(((s.price - minP) / spanP) * 100), 6);
                  const cls = s.price < 1.8 ? "p-low" : s.price < 3.0 ? "p-mid" : "p-high";
                  const daySep = idx > 0 && s.hour === 0 ? " day-sep" : "";
                  const nowCls = s.isNow ? " is-now" : "";
                  const bestCls = s.inBestWindow ? " is-best" : "";
                  const showHr = s.hour % 3 === 0 || s.isNow;
                  const lblTxt = s.isNow ? (isEn ? "Now" : "Nu") : (showHr ? String(s.hour).padStart(2, "0") : "");
                  const tip = `${s.isTomorrow ? (isEn ? "Tomorrow" : "I morgen") : (isEn ? "Today" : "I dag")} ${s.lbl}: ${fmtNum(s.price, 2)} kr/kWh${s.inBestWindow ? " ★" : ""}`;
                  return `
                    <div class="pbar-col${daySep}" title="${esc(tip)}">
                      <div class="pbar-top">${s.inBestWindow ? "★" : ""}</div>
                      <div class="pbar-track">
                        <div class="pbar-fill ${cls}${nowCls}${bestCls}" style="height:${pct}%"></div>
                      </div>
                      <div class="pbar-lbl${s.isNow ? " is-now-lbl" : ""}">${esc(lblTxt)}</div>
                    </div>
                  `;
                }).join("")}
              </div>
            </div>
          `;
        }

        const el30Bars = (elStats.series_30d || []).map((d) => {
          const kwh = Number(d.kwh) || 0;
          const evKwh = hasEv ? Math.min(Math.max(Number(d.ev_kwh) || 0, 0), kwh) : 0;
          const houseKwh = Math.max(kwh - evKwh, 0);
          const parts = String(d.d || "").split("-");
          const shortDate = parts.length === 3 ? `${Number(parts[2])}/${Number(parts[1])}` : d.lbl;
          const subParts = [`${fmtNum(d.kr, 0)} kr.`];
          if (hasEv && evKwh > 0) subParts.push(`${isEn ? "House" : "Hus"} ${fmtNum(houseKwh, 1)} · ${isEn ? "EV" : "Elbil"} ${fmtNum(evKwh, 1)} kWh`);
          return { lbl: d.lbl, shortDate, val: kwh, stackVal: evKwh, sub: subParts.join(" · ") };
        });

        bodyHtml = `
          <div class="df-modal-body" data-modal="el">
            <div class="mkpis">
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "Price now" : "Pris lige nu"}</div>
                <div class="kpi-main">${Number.isFinite(elPrices.nowPrice) ? esc(fmtNum(elPrices.nowPrice, 2)) + " kr/kWh" : "–"}</div>
                <div class="kpi-sub">${esc(spotLine)}</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "Cheapest 3 hours" : "Billigste 3 timer"}</div>
                <div class="kpi-main">${esc(bestValTxt)}</div>
                <div class="kpi-sub">${esc(bestSubTxt)}</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "This month" : "Denne måned"}</div>
                <div class="kpi-main">${esc(fmtNum(elMtdKwh, 0))} kWh</div>
                <div class="kpi-sub">${esc(fmtNum(elMtdKr, 0))} kr.${hasEv && elEvPct !== null ? ` · ${isEn ? "EV" : "Elbil"} ${elEvPct} %` : ""}</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "30d daily avg" : "30d døgn-snit"}</div>
                <div class="kpi-main">${elStats.avg30_kwh !== null ? esc(fmtNum(elStats.avg30_kwh, 1)) + " kWh" : "–"}</div>
                <div class="kpi-sub">${elStats.avg30_kr !== null ? esc(fmtNum(elStats.avg30_kr, 0)) + (isEn ? " kr./day" : " kr./dag") : "–"}${hasEv && elStats.base30_kwh !== null ? ` · ${isEn ? "House" : "Hus"} ${esc(fmtNum(elStats.base30_kwh, 1))} kWh` : ""}</div>
              </div>
            </div>

            ${priceChartHtml}

            <div class="chart-box">
              <div class="chart-head">
                <div class="chart-title">${isEn ? "Last 30 days consumption (kWh)" : "Seneste 30 dage elforbrug (kWh)"}</div>
                ${hasEv ? `
                  <div class="mini-leg">
                    <span class="mini-leg-item"><span class="mini-dot fill-el"></span>${isEn ? "House" : "Hus"}</span>
                    <span class="mini-leg-item"><span class="mini-dot fill-ev"></span>${isEn ? "EV" : "Elbil"}</span>
                  </div>
                ` : ""}
              </div>
              ${renderMultiBars(el30Bars, "fill-el", "kWh", 1, hasEv ? "fill-ev" : null)}
            </div>

            <div class="ufoot">
              <button type="button" class="foot-btn df-foot-back" data-modal-close="1">‹ ${isEn ? "Back" : "Tilbage"}</button>
              <button type="button" class="foot-btn" data-more="${esc(cfg.el_price_entity || cfg.el_entity)}">🔎 ${isEn ? "Sensor history" : "Sensor-historik"}</button>
              <button type="button" class="foot-btn" data-href="/energy">📈 ${isEn ? "HA Energy dashboard" : "HA Energi-dashboard"}</button>
            </div>
          </div>
        `;
      } else if (active === "water" && wInfo && wStats) {
        const wMinFlow = wInfo.minFlowEntity ? parseFloat(st[wInfo.minFlowEntity]?.state) : NaN;
        const wMaxFlow = wInfo.maxFlowEntity ? parseFloat(st[wInfo.maxFlowEntity]?.state) : NaN;
        const wMinTemp = wInfo.minTempEntity ? parseFloat(st[wInfo.minTempEntity]?.state) : NaN;
        const wMaxTemp = wInfo.maxTempEntity ? parseFloat(st[wInfo.maxTempEntity]?.state) : NaN;
        const wBattDays = wInfo.battDaysEntity ? parseFloat(st[wInfo.battDaysEntity]?.state) : NaN;
        const hasMinFlow = Boolean(wInfo.minFlowEntity);
        const wLeak = Number.isFinite(wMinFlow) && wMinFlow > 0;
        const leakMain = hasMinFlow
          ? (!Number.isFinite(wMinFlow) ? "–" : wLeak ? `⚠️ ${fmtNum(wMinFlow, 0)} L/h` : "✅ 0 L/h")
          : (Number.isFinite(wStats.today_l) ? `${fmtNum(wStats.today_l, 0)} L` : "–");
        const leakSub = hasMinFlow
          ? (wLeak ? (isEn ? "Possible leak" : "Mulig utæthed") : (isEn ? "Tight overnight" : "Tæt natflow"))
          : (isEn ? "Today so far" : "I dag indtil nu");
        const healthParts = [];
        if (Number.isFinite(wMaxFlow)) healthParts.push(`Max ${fmtNum(wMaxFlow, 0)} L/h`);
        if (Number.isFinite(wMinTemp)) healthParts.push(`${fmtNum(wMinTemp, 0)}–${fmtNum(Number.isFinite(wMaxTemp) ? wMaxTemp : wMinTemp, 0)} °C`);
        if (Number.isFinite(wBattDays)) healthParts.push(`~${fmtNum(wBattDays / 365, 1)} ${isEn ? "yrs" : "år"}`);
        const w30Bars = (wStats.series_30d || []).map((d) => {
          const parts = String(d.d || "").split("-");
          const shortDate = parts.length === 3 ? `${Number(parts[2])}/${Number(parts[1])}` : d.lbl;
          return { lbl: d.lbl, shortDate, val: Number(d.l) || 0, sub: `~${fmtNum(d.kr, 1)} kr.` };
        });

        bodyHtml = `
          <div class="df-modal-body" data-modal="water">
            <div class="mkpis">
              <div class="kpi">
                <div class="kpi-lbl">${hasMinFlow ? (isEn ? "Leak check" : "Lækagetjek") : (isEn ? "Today" : "I dag")}</div>
                <div class="kpi-main">${esc(leakMain)}</div>
                <div class="kpi-sub">${esc(leakSub)}</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "This month" : "Denne måned"}</div>
                <div class="kpi-main">${esc(fmtNum(wStats.mtd_m3, 2))} m³</div>
                <div class="kpi-sub">~${esc(fmtNum(wMtdKr, 0))} kr. (${esc(fmtNum(wPriceM3, 2))} kr/m³)</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "30d daily avg" : "30d døgn-snit"}</div>
                <div class="kpi-main">${wStats.avg30_l !== null ? esc(fmtNum(wStats.avg30_l, 0)) + " L" : "–"}</div>
                <div class="kpi-sub">${wStats.avg30_kr !== null ? "~" + esc(fmtNum(wStats.avg30_kr, 1)) + (isEn ? " kr./day" : " kr./dag") : "–"}</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "Meter & health" : "Måler & sundhed"}</div>
                <div class="kpi-main">${Number.isFinite(wStats.meterM3) ? esc(fmtNum(wStats.meterM3, 2)) + " m³" : "–"}</div>
                <div class="kpi-sub">${esc(healthParts.join(" · ") || (wInfo.isMaalerportal ? "Målerportal" : "Vandmåler"))}</div>
              </div>
            </div>

            <div class="chart-box">
              <div class="chart-title">${isEn ? "Last 30 days water consumption (L/day)" : "Seneste 30 dage vandforbrug (liter/dag)"}</div>
              ${renderMultiBars(w30Bars, "fill-vand", "L", 0)}
            </div>

            <div class="ufoot">
              <button type="button" class="foot-btn df-foot-back" data-modal-close="1">‹ ${isEn ? "Back" : "Tilbage"}</button>
              ${cfg.water_price_entity && st[cfg.water_price_entity] ? `<button type="button" class="foot-btn" data-more="${esc(cfg.water_price_entity)}">💰 ${isEn ? "Edit water price" : "Ret vandpris"} (${esc(fmtNum(wPriceM3, 2))} kr/m³)</button>` : ""}
              <button type="button" class="foot-btn" data-more="${esc(wInfo.liveEntity)}">🔎 ${isEn ? "Sensor history" : "Sensor-historik"}</button>
              <button type="button" class="foot-btn" data-href="/energy">📈 ${isEn ? "HA Energy dashboard" : "HA Energi-dashboard"}</button>
            </div>
          </div>
        `;
      } else if (active === "heat" && heatSt) {
        bodyHtml = `
          <div class="df-modal-body" data-modal="heat">
            <div id="dfEmbeddedHeatHost" class="df-heat-host"></div>
            <div class="ufoot">
              <button type="button" class="foot-btn df-foot-back" data-modal-close="1">‹ ${isEn ? "Back" : "Tilbage"}</button>
              <button type="button" class="foot-btn" data-href="/energy/heat">🔥 ${isEn ? "HA Energy (Heat)" : "HA Energi (Varme)"}</button>
            </div>
          </div>
        `;
      }

      if (!bodyHtml) return "";

      return `
        <div class="df-modal-backdrop" id="dfModalBackdrop" role="dialog" aria-modal="true" tabindex="-1" aria-label="${esc(title)}">
          <div class="df-modal ${active === "heat" ? "df-modal-wide" : ""}">
            <div class="df-modal-head">
              <div class="df-modal-head-left">
                <button type="button" class="df-back-btn" id="dfModalBack" data-modal-close="1" aria-label="${isEn ? "Back" : "Tilbage"}">‹ ${isEn ? "Back" : "Tilbage"}</button>
                <div class="df-modal-title">${esc(title)}</div>
              </div>
              <div class="df-modal-actions">
                ${tabs.length > 1 ? `
                  <div class="df-tabs" role="tablist">
                    ${tabs.map(([id, lbl]) => `<button type="button" class="df-tab${id === active ? " active" : ""}" role="tab" aria-selected="${id === active ? "true" : "false"}" data-detail="${id}">${esc(lbl)}</button>`).join("")}
                  </div>
                ` : ""}
                <button type="button" class="df-close-btn" id="dfModalClose" data-modal-close="1" aria-label="${isEn ? "Close" : "Luk"}">✕ ${isEn ? "Close" : "Luk"}</button>
              </div>
            </div>
            ${bodyHtml}
          </div>
        </div>
      `;
    }

    _openMoreInfo(entityId) {
      if (!entityId || typeof this.dispatchEvent !== "function" || typeof CustomEvent !== "function") return;
      this.dispatchEvent(new CustomEvent("hass-more-info", {
        bubbles: true,
        composed: true,
        detail: { entityId },
      }));
    }

    _render() {
      if (!this.shadowRoot) return;
      const cfg = this._config || {};
      const st = this._hass?.states || {};
      const lang = cfg.language === "en" ? "en" : "da";
      const isEn = lang === "en";
      const fmtNum = (v, d = 0) => dfFmtNum(v, d, lang);

      const now = new Date();
      const curYr = String(now.getFullYear());
      const curMoKey = MONTHS[now.getMonth()];
      const monthHeading = `${(isEn ? DF_FULL_MO_EN : DF_FULL_MO_DA)[now.getMonth()]} ${curYr}`;
      const nowMs = Date.now();
      const todayYmd = dfToCphYmd(nowMs);
      const tomorrowYmd = dfToCphYmd(nowMs + 86400000);

      const hasEl = Boolean(String(cfg.el_entity || "").trim());
      const hasEv = hasEl && Boolean(String(cfg.ev_entity || "").trim());
      const wInfo = this._resolveWaterEntities();
      const hasWater = Boolean(wInfo);
      const heatSt = this._resolveHeatEntity();
      const hasHeat = Boolean(heatSt);
      const activeCols = (hasEl ? 1 : 0) + (hasWater ? 1 : 0) + (hasHeat ? 1 : 0);

      const emptyMsg = this._statsLoading
        ? (isEn ? "Loading statistics…" : "Henter statistik…")
        : this._statsError
          ? (isEn ? `Statistics error: ${this._statsError}` : `Statistikfejl: ${this._statsError}`)
          : (isEn ? "Waiting for daily data…" : "Afventer dagsdata…");

      const renderBars = (bars, colorClass, unitSuffix, dec = 0, stackColorClass = null) => {
        if (!bars || !bars.length) {
          return `<div class="empty-bars">${esc(emptyMsg)}</div>`;
        }
        const maxVal = Math.max(...bars.map((b) => Number(b.val) || 0), 1);
        return `
          <div class="bars">
            ${bars.map((b) => {
              const v = Math.max(Number(b.val) || 0, 0);
              const pct = v > 0 ? Math.max(Math.round((v / maxVal) * 100), 8) : 3;
              const stackV = stackColorClass ? Math.min(Math.max(Number(b.stackVal) || 0, 0), v) : 0;
              const baseV = Math.max(v - stackV, 0);
              let barInner;
              if (stackColorClass && stackV > 0 && v > 0) {
                const stackPct = Math.max(Math.round((stackV / v) * 100), 6);
                const basePct = baseV > 0 ? Math.max(100 - stackPct, 4) : 0;
                const adjStackPct = basePct > 0 ? (100 - basePct) : 100;
                barInner = `
                  <div class="bar-stack" style="height:${pct}%">
                    <div class="bar-seg ${stackColorClass}${basePct > 0 ? " bar-seg-sep" : ""}" style="height:${adjStackPct}%"></div>
                    ${basePct > 0 ? `<div class="bar-seg ${colorClass}" style="height:${basePct}%"></div>` : ""}
                  </div>
                `;
              } else {
                barInner = `<div class="bar-fill ${colorClass}" style="height:${pct}%"></div>`;
              }
              return `
                <div class="bar-col" title="${esc(b.lbl)}: ${esc(fmtNum(v, dec))} ${esc(unitSuffix)}${b.sub ? " (" + esc(b.sub) + ")" : ""}">
                  <div class="bar-val">${v > 0 ? esc(fmtNum(v, dec)) : "0"}</div>
                  <div class="bar-track">${barInner}</div>
                  <div class="bar-lbl">${esc(b.shortLbl)}</div>
                </div>
              `;
            }).join("")}
          </div>
        `;
      };

      // --- 1. Strøm ---
      const rawStats = this._statsRaw || { hour: {}, day: {} };
      const elStats = hasEl ? this._computeElStats(rawStats.hour) : null;
      const elPrices = hasEl ? this._parseElPrices(todayYmd, tomorrowYmd) : null;
      const elMtdKwh = elStats?.mtd_kwh ?? 0;
      const elMtdKr = elStats?.mtd_kr ?? 0;
      const elMtdEvKwh = elStats?.mtd_ev_kwh ?? 0;
      const elMtdEvKr = elStats?.mtd_ev_kr ?? 0;
      const elMtdHouseKwh = elStats?.mtd_house_kwh ?? 0;
      const elMtdHouseKr = elStats?.mtd_house_kr ?? 0;
      const elMtdDays = elStats?.mtd_days ?? 0;
      const elEvPct = elMtdKwh > 0 ? Math.min(100, Math.round((elMtdEvKwh / elMtdKwh) * 100)) : null;

      let elHtml = "";
      if (hasEl && elStats && elPrices) {
        const elNowPrice = elPrices.nowPrice;
        const elPriceCls = Number.isFinite(elNowPrice)
          ? (elNowPrice < 1.8 ? "pill-ok" : elNowPrice < 3.0 ? "pill-warn" : "pill-bad")
          : "pill-muted";
        const elBars = (elStats.series_7d || []).map((d) => {
          const kwh = Number(d.kwh) || 0;
          const evKwh = hasEv ? Math.min(Math.max(Number(d.ev_kwh) || 0, 0), kwh) : 0;
          const houseKwh = Math.max(kwh - evKwh, 0);
          const subParts = [`${fmtNum(d.kr, 0)} kr.`];
          if (hasEv) {
            if (evKwh > 0) {
              subParts.push(`${isEn ? "House" : "Hus"}: ${fmtNum(houseKwh, 1)} kWh`);
              subParts.push(`${isEn ? "EV" : "Elbil"}: ${fmtNum(evKwh, 1)} kWh / ${fmtNum(d.ev_kr, 0)} kr.`);
            } else {
              subParts.push(isEn ? "house only" : "kun hus");
            }
          }
          return {
            lbl: d.lbl,
            shortLbl: String(d.lbl || "").split(" ")[0] || String(d.d || "").slice(8),
            val: kwh,
            stackVal: evKwh,
            sub: subParts.join(" · "),
          };
        });

        let elSub = cfg.el_subtitle;
        if (!elSub) {
          let elSrc = elStats.isEloverblik ? "Eloverblik" : (st[cfg.el_entity]?.attributes?.friendly_name || "Elmåler");
          if (elStats.isEloverblik && elStats.latest_d && /^\d{4}-\d{2}-\d{2}$/.test(elStats.latest_d)) {
            const dp = elStats.latest_d.split("-");
            elSrc = `Eloverblik (${isEn ? "thru" : "t.o.m."} ${Number(dp[2])}/${Number(dp[1])})`;
          }
          const pId = String(cfg.el_price_entity || "").toLowerCase();
          const pSrc = pId.includes("stromligning")
            ? "Strømligning"
            : pId.includes("energi_data_service")
              ? "Energi Data Service"
              : pId.includes("nordpool")
                ? "Nordpool"
                : (cfg.el_price_entity ? (st[cfg.el_price_entity]?.attributes?.friendly_name || "") : (Number.isFinite(Number(cfg.el_fixed_price)) ? `${fmtNum(cfg.el_fixed_price, 2)} kr/kWh` : ""));
          elSub = pSrc ? `${elSrc} & ${pSrc}` : elSrc;
        }

        const elChartTitle = elStats.isEloverblik
          ? (isEn ? "Last 7 days from Eloverblik (kWh)" : "Seneste 7 dage med Eloverblik-data (kWh)")
          : (isEn ? "Last 7 days electricity (kWh)" : "Seneste 7 dage elforbrug (kWh)");

        const safeElLink = dfIsSafePath(cfg.el_link) ? cfg.el_link : "";
        const safeEvLink = dfIsSafePath(cfg.ev_link) ? cfg.ev_link : "";
        const elBtnHtml = safeElLink
          ? `<button type="button" class="foot-btn" data-href="${esc(safeElLink)}">⚡ ${isEn ? "Hourly prices" : "Se timepriser"}</button><button type="button" class="foot-btn" data-detail="el">📊 ${isEn ? "30d & windows" : "30d &amp; vinduer"}</button>`
          : `<button type="button" class="foot-btn" data-detail="el">⚡ ${isEn ? "Hourly prices" : "Se timepriser"}</button>`;
        const evBtnTarget = safeEvLink || (hasEv ? cfg.ev_entity : "");
        const evBtnAttr = safeEvLink
          ? `data-href="${esc(safeEvLink)}"`
          : (hasEv ? `data-more="${esc(cfg.ev_entity)}"` : "");

        elHtml = `
          <div class="glass ucard" data-section="electricity">
            <div class="uhead">
              <div>
                <div class="utitle">⚡ ${isEn ? "Electricity" : "Strøm"}</div>
                <div class="usub">${esc(elSub)}</div>
              </div>
              <button type="button" class="pill pill-btn ${elPriceCls}" data-detail="el">${isEn ? "Now" : "Nu"}: ${Number.isFinite(elNowPrice) ? esc(fmtNum(elNowPrice, 2)) + " kr/kWh" : "–"}</button>
            </div>

            <div class="kpis">
              <div class="kpi">
                <div class="kpi-lbl">${esc(elStats.latest_lbl)}</div>
                <div class="kpi-main">${elStats.latest_kwh !== null ? esc(fmtNum(elStats.latest_kwh, 1)) + " kWh" : "–"}</div>
                <div class="kpi-sub">${elStats.latest_kr !== null ? esc(fmtNum(elStats.latest_kr, 0)) + " kr." : "–"}</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "This month" : "Denne måned"}</div>
                <div class="kpi-main">${esc(fmtNum(elMtdKwh, 0))} kWh</div>
                <div class="kpi-sub">${esc(fmtNum(elMtdKr, 0))} kr.</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "30d daily avg" : "30d døgn-snit"}</div>
                <div class="kpi-main">${elStats.avg30_kwh !== null ? esc(fmtNum(elStats.avg30_kwh, 1)) + " kWh" : "–"}</div>
                <div class="kpi-sub">${elStats.avg30_kr !== null ? esc(fmtNum(elStats.avg30_kr, 0)) + (isEn ? " kr./day" : " kr./dag") : "–"}</div>
              </div>
            </div>

            <div class="chart-box">
              <div class="chart-head">
                <div class="chart-title">${esc(elChartTitle)}</div>
                ${hasEv ? `
                  <div class="mini-leg">
                    <span class="mini-leg-item"><span class="mini-dot fill-el"></span>${isEn ? "House" : "Hus"}</span>
                    <span class="mini-leg-item"><span class="mini-dot fill-ev"></span>${isEn ? "EV" : "Elbil"}</span>
                  </div>
                ` : ""}
              </div>
              ${renderBars(elBars, "fill-el", "kWh", 1, hasEv ? "fill-ev" : null)}
            </div>

            <div class="insights">
              ${hasEv ? `
                <div class="ins"><span class="ins-ico">🏠</span><span><strong>${isEn ? "House excl. EV (30d):" : "Hus uden elbil (30d):"}</strong> ${elStats.base30_kwh !== null ? `${esc(fmtNum(elStats.base30_kwh, 1))} ${isEn ? "kWh/day" : "kWh/dag"} · ${esc(fmtNum(elStats.base30_kr, 0))} ${isEn ? "kr./day" : "kr./dag"}` : "–"}</span></div>
                <div class="ins"><span class="ins-ico">🚗</span><span><strong>${isEn ? "EV this month:" : "Elbil denne måned:"}</strong> ${esc(fmtNum(elMtdEvKwh, 0))} kWh · ${esc(fmtNum(elMtdEvKr, 0))} kr.${elEvPct !== null ? ` (${elEvPct} % ${isEn ? "of electricity" : "af strøm"})` : ""} · ${isEn ? "House" : "Hus"}: ${esc(fmtNum(elMtdHouseKwh, 0))} kWh (${esc(fmtNum(elMtdHouseKr, 0))} kr.)</span></div>
              ` : `
                <div class="ins"><span class="ins-ico">📊</span><span><strong>${isEn ? "Month coverage:" : "Måned til dato:"}</strong> ${esc(fmtNum(elMtdDays, 0))} ${isEn ? "days measured" : "dage målt"}</span></div>
              `}
              <div class="ins"><span class="ins-ico">⏱️</span><span><strong>${isEn ? "Price today:" : "Pris i dag:"}</strong> ${Number.isFinite(elPrices.todayMin) ? `${esc(fmtNum(elPrices.todayMin, 2))}–${esc(fmtNum(elPrices.todayMax, 2))} kr.` : "–"}${elPrices.tomAvail && Number.isFinite(elPrices.tomMin) ? ` · ${isEn ? "Tomorrow from" : "I morgen fra"} ${esc(fmtNum(elPrices.tomMin, 2))} kr.` : ""}</span></div>
            </div>

            <div class="ufoot">
              ${elBtnHtml}
              ${evBtnTarget ? `<button type="button" class="foot-btn" ${evBtnAttr}>🚗 ${isEn ? "EV & charger" : "Elbil & lader"}</button>` : ""}
            </div>
          </div>
        `;
      }

      // --- 2. Vand ---
      const cfgWaterPrice = Number(cfg.water_price_m3);
      const entWaterPrice = cfg.water_price_entity ? parseFloat(st[cfg.water_price_entity]?.state) : NaN;
      const wPriceM3 = (Number.isFinite(entWaterPrice) && entWaterPrice > 0)
        ? entWaterPrice
        : ((Number.isFinite(cfgWaterPrice) && cfgWaterPrice > 0) ? cfgWaterPrice : 72.5);
      const wStats = hasWater ? this._computeWaterStats(rawStats.day, wInfo, wPriceM3) : null;
      const wMtdKr = wStats?.mtd_kr ?? 0;
      const wMtdDays = wStats?.mtd_days ?? 0;

      let waterHtml = "";
      if (hasWater && wStats) {
        const wMinFlow = wInfo.minFlowEntity ? parseFloat(st[wInfo.minFlowEntity]?.state) : NaN;
        const wMaxFlow = wInfo.maxFlowEntity ? parseFloat(st[wInfo.maxFlowEntity]?.state) : NaN;
        const wMinTemp = wInfo.minTempEntity ? parseFloat(st[wInfo.minTempEntity]?.state) : NaN;
        const wMaxTemp = wInfo.maxTempEntity ? parseFloat(st[wInfo.maxTempEntity]?.state) : NaN;
        const wBattDays = wInfo.battDaysEntity ? parseFloat(st[wInfo.battDaysEntity]?.state) : NaN;

        const hasMinFlow = Boolean(wInfo.minFlowEntity);
        const wLeak = Number.isFinite(wMinFlow) && wMinFlow > 0;
        const wStatusTxt = hasMinFlow
          ? (!Number.isFinite(wMinFlow)
            ? (isEn ? "Awaiting flow" : "Afventer flow")
            : wLeak
              ? `⚠️ Min-flow ${fmtNum(wMinFlow, 0)} L/h!`
              : (isEn ? "✅ Tight (0 L/h min)" : "✅ Tæt (0 L/h min)"))
          : (Number.isFinite(wStats.meterM3) ? `${fmtNum(wStats.meterM3, 2)} m³` : (isEn ? "Water meter" : "Vandmåler"));
        const wStatusCls = !hasMinFlow
          ? "pill-muted"
          : (!Number.isFinite(wMinFlow) ? "pill-muted" : wLeak ? "pill-bad" : "pill-ok");

        const wSubBase = cfg.water_subtitle || (wInfo.isMaalerportal ? "Målerportal" : (isEn ? "Water meter" : "Vandmåler"));
        const wSub = `${wSubBase}${Number.isFinite(wStats.meterM3) ? " · " + fmtNum(wStats.meterM3, 2) + " m³" : ""}`;
        const wBars = (wStats.series_7d || []).map((d) => ({
          lbl: d.lbl,
          shortLbl: String(d.lbl || "").split(" ")[0] || String(d.d || "").slice(8),
          val: Number(d.l) || 0,
          sub: `${fmtNum(d.kr, 1)} kr.`,
        }));

        const wTempBattParts = [];
        if (Number.isFinite(wMinTemp)) {
          const maxT = Number.isFinite(wMaxTemp) ? wMaxTemp : wMinTemp;
          wTempBattParts.push(`<strong>${isEn ? "Water temp:" : "Vandtemp:"}</strong> ${esc(fmtNum(wMinTemp, 0))}–${esc(fmtNum(maxT, 0))} °C`);
        }
        if (Number.isFinite(wBattDays)) {
          wTempBattParts.push(`<strong>${isEn ? "Battery:" : "Batteri:"}</strong> ~${esc(fmtNum(wBattDays / 365, 1))} ${isEn ? "yrs" : "år"}`);
        }

        const wPriceHtml = cfg.water_price_entity && st[cfg.water_price_entity]
          ? `<button class="link-btn" data-more="${esc(cfg.water_price_entity)}">${esc(fmtNum(wPriceM3, 2))} kr/m³</button> (${isEn ? "click to edit" : "klik for at rette"})`
          : `${esc(fmtNum(wPriceM3, 2))} kr/m³`;

        waterHtml = `
          <div class="glass ucard" data-section="water">
            <div class="uhead">
              <div>
                <div class="utitle">💧 ${isEn ? "Water" : "Vand"}</div>
                <div class="usub">${esc(wSub)}</div>
              </div>
              <button type="button" class="pill pill-btn ${wStatusCls}" data-detail="water">${esc(wStatusTxt)}</button>
            </div>

            <div class="kpis">
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "Today (so far)" : "I dag (indtil nu)"}</div>
                <div class="kpi-main">${wStats.today_l !== null ? esc(fmtNum(wStats.today_l, 0)) + " L" : "–"}</div>
                <div class="kpi-sub">${wStats.today_kr !== null ? "~" + esc(fmtNum(wStats.today_kr, 1)) + " kr." : "–"}</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "This month" : "Denne måned"}</div>
                <div class="kpi-main">${esc(fmtNum(wStats.mtd_m3, 2))} m³</div>
                <div class="kpi-sub">~${esc(fmtNum(wMtdKr, 0))} kr.</div>
              </div>
              <div class="kpi">
                <div class="kpi-lbl">${isEn ? "30d daily avg" : "30d døgn-snit"}</div>
                <div class="kpi-main">${wStats.avg30_l !== null ? esc(fmtNum(wStats.avg30_l, 0)) + " L" : "–"}</div>
                <div class="kpi-sub">${wStats.avg30_kr !== null ? "~" + esc(fmtNum(wStats.avg30_kr, 1)) + (isEn ? " kr./day" : " kr./dag") : "–"}</div>
              </div>
            </div>

            <div class="chart-box">
              <div class="chart-title">${wInfo.isMaalerportal ? (isEn ? "Last 7 days from Målerportal (L/day)" : "Seneste 7 dage fra Målerportal (liter/dag)") : (isEn ? "Last 7 days water (L/day)" : "Seneste 7 dage vandforbrug (liter/dag)")}</div>
              ${renderBars(wBars, "fill-vand", "L", 0)}
            </div>

            <div class="insights">
              <div class="ins"><span class="ins-ico">🚿</span><span><strong>${isEn ? "Yesterday:" : "I går:"}</strong> ${wStats.yest_l !== null ? `${esc(fmtNum(wStats.yest_l, 0))} L (~${esc(fmtNum(wStats.yest_kr, 1))} kr.)` : "–"}${Number.isFinite(wMaxFlow) ? ` · <strong>Max flow:</strong> ${esc(fmtNum(wMaxFlow, 0))} L/h` : ""}${wStats.avg30_l !== null ? ` · ${wStats.avg30_l <= 350 ? (isEn ? "below" : "under") : (isEn ? "above" : "over")} ${isEn ? "typical family avg (~350 L/day)" : "typisk familiesnit (~350 L/dag)"}` : ""}</span></div>
              ${wTempBattParts.length ? `<div class="ins"><span class="ins-ico">🌡️</span><span>${wTempBattParts.join(" · ")}</span></div>` : ""}
              <div class="ins"><span class="ins-ico">💰</span><span><strong>${isEn ? "Estimated tariff:" : "Estimeret takst:"}</strong> ${wPriceHtml}</span></div>
            </div>

            <div class="ufoot">
              ${dfIsSafePath(cfg.water_link) ? `<button type="button" class="foot-btn" data-href="${esc(cfg.water_link)}">📈 ${isEn ? "Energy & water history" : "Energi & vand-historik"}</button>` : ""}
              <button type="button" class="foot-btn" data-detail="water">💧 ${isEn ? "Meter details" : "Målerdetaljer"}</button>
            </div>
          </div>
        `;
      }

      // --- 3. Fjernvarme ---
      const ka = heatSt?.attributes || {};
      const kCaps = new Set(Array.isArray(ka.capabilities) ? ka.capabilities : ["cost", "daily", "monthly", "temperatures"]);
      const kCost = ka.cost_estimate || {};
      const kDaily = ka.daily || {};
      const kRet = ka.return_temp || {};
      const kIns = ka.insights || {};
      const kFc = ka.forecast || {};
      const kTar = ka.tariff || {};
      const kBill = ka.billing || {};
      const kStl = ka.settlement || {};

      const optNum = (v) => (v !== null && v !== undefined && v !== "" && typeof v !== "boolean" && Number.isFinite(Number(v))) ? Number(v) : null;
      const kDailyYrMo = (() => {
        const ld = String(kDaily.latest_date || "");
        if (/^\d{4}-\d{2}-\d{2}/.test(ld)) {
          const moIdx = parseInt(ld.slice(5, 7), 10) - 1;
          if (moIdx >= 0 && moIdx < 12) return { yr: ld.slice(0, 4), moKey: MONTHS[moIdx] };
        }
        const rawMo = String(kDaily.month || "").trim();
        if (rawMo) {
          const parts = rawMo.split(/\s+/);
          const p0 = parts[0].toLowerCase();
          const moIdx = DF_FULL_MO_DA.findIndex((m, idx) =>
            m.toLowerCase() === p0 || MONTHS[idx].toLowerCase() === p0.slice(0, 3)
          );
          const yrStr = /^\d{4}$/.test(parts[parts.length - 1] || "") ? parts[parts.length - 1] : "";
          if (moIdx >= 0) return { yr: yrStr, moKey: MONTHS[moIdx] };
        }
        return { yr: curYr, moKey: curMoKey };
      })();
      const vDailyMoKey = kDailyYrMo.moKey;
      const kDailyIsCurMonth = kDailyYrMo.moKey === curMoKey && (!kDailyYrMo.yr || kDailyYrMo.yr === curYr);

      const curYrNum = Number(curYr);
      const vAnnPick = pickYearVal(ka.annual, curYrNum);
      const vHeatYr = String(vAnnPick.year);
      const vRawState = parseFloat(heatSt?.state);
      const vAnnCur = optNum(vAnnPick.value) ?? NaN;
      const vYtdKwh = Number.isFinite(vRawState) ? vRawState : (Number.isFinite(vAnnCur) ? vAnnCur : NaN);
      const vPriceKwh = Number(kCost.effective_price_dkk_per_kwh || kTar.price_dkk_per_kwh || ka.energy_price_dkk_per_kwh || 0);
      const kCostMtdKwh = optNum(kCost.current_month_kwh);
      const kCostMtdKr = optNum(kCost.current_month_dkk);
      const hasExplicitCostMtd = Object.prototype.hasOwnProperty.call(kCost, "current_month_kwh");
      const vMtdKwh = kCostMtdKwh !== null
        ? kCostMtdKwh
        : (!hasExplicitCostMtd && kDailyIsCurMonth ? optNum(kDaily.total) : null);
      const vMtdKr = kCostMtdKr !== null
        ? kCostMtdKr
        : (vMtdKwh !== null && vPriceKwh > 0 ? vMtdKwh * vPriceKwh : 0);

      const vDaysObj = kDaily.days || {};
      const partialDayNum = kDaily.latest_complete === false && kDaily.latest_date
        ? String(parseInt(String(kDaily.latest_date).slice(8, 10), 10))
        : null;
      const vDayNums = Object.keys(vDaysObj)
        .filter((d) => d !== partialDayNum)
        .map((d) => parseInt(d, 10))
        .filter((n) => Number.isFinite(n))
        .sort((a, b) => a - b)
        .slice(-7);

      let heatHtml = "";
      if (hasHeat) {
        const vUtilName = ka.utility || "Dansk Fjernvarme";
        const vLatestKwh = optNum(kCost.latest_day_kwh);
        const vLatestKr = optNum(kCost.latest_day_dkk);
        const vLatestLbl = kCost.latest_day_label
          ? String(kCost.latest_day_label).replace(/ \d{4}$/, "")
          : (isEn ? "Latest day" : "Seneste dag");
        const vAvgKwh = optNum(kDaily.gennemsnit);
        const vAvgKr = vAvgKwh !== null && vPriceKwh > 0 ? vAvgKwh * vPriceKwh : null;

        const hasTempCap = kCaps.has("temperatures");
        const hasCoolingCap = !hasTempCap && kCaps.has("cooling");
        const kCool = ka.cooling || {};
        const vCoolAnnPick = pickYearVal(kCool.annual, curYrNum);
        const vCool = optNum(kCool.latest ?? vCoolAnnPick.value) ?? NaN;
        const vCoolRawLow = kCool.low_limit ?? (kTar.motivation_mode === "cooling" ? kTar.cooling_min_temp : null);
        const vCoolRawHigh = kCool.high_limit ?? ((kTar.motivation_mode === "cooling" && kTar.motivation_bonus !== false) ? kTar.cooling_bonus_temp : null);
        const vCoolLow = Number.isFinite(Number(vCoolRawLow)) && Number(vCoolRawLow) > 0 ? Number(vCoolRawLow) : null;
        const vCoolHigh = Number.isFinite(Number(vCoolRawHigh)) && Number(vCoolRawHigh) > 0 ? Number(vCoolRawHigh) : null;
        const vHasExplicitCfgThresholds = (cfg.bonus_temp != null && Number(cfg.bonus_temp) > 0)
          || (cfg.penalty_temp != null && Number(cfg.penalty_temp) > 0);
        const vMotivationDisabled = kTar.disable_motivation === true
          || (
            !vHasExplicitCfgThresholds
            && Object.prototype.hasOwnProperty.call(kTar, "motivation_mode")
            && kTar.motivation_mode == null
            && ka.bonus_temp == null
            && ka.penalty_temp == null
          );
        const vBonus = Number(cfg.bonus_temp ?? kRet.thresholds?.bonus ?? ka.bonus_temp ?? 30);
        const vPenalty = Number(cfg.penalty_temp ?? kRet.thresholds?.penalty ?? ka.penalty_temp ?? 40);
        const allowBonus = vMotivationDisabled
          ? false
          : ((cfg.bonus_temp != null && Number(cfg.bonus_temp) > 0)
            ? true
            : (kTar.motivation_bonus !== false && vBonus > 0));
        const vRetMPick = pickYearMap(kRet, "monthly_", curYrNum);
        const vRetAnnPick = pickYearVal(kRet.annual, vRetMPick.year);
        const vRetMoLookup = vRetMPick.year === curYrNum ? curMoKey : vDailyMoKey;
        const vRetTemp = optNum(
          vRetMPick.map?.[vRetMoLookup] ??
          kCost.current_return_temp ??
          vRetAnnPick.value
        ) ?? NaN;

        const isRolloverUnknown = Boolean(
          heatSt && heatSt.state === "unknown"
          && Number.isFinite(vAnnCur) && vAnnCur > 0
          && vHeatYr !== curYr
        );
        const heatUnavail = Boolean(
          heatSt && (heatSt.state === "unavailable" || (heatSt.state === "unknown" && !isRolloverUnknown))
        );
        let vHeaderPillHtml = "";
        if (heatUnavail) {
          const uLbl = heatSt.state === "unavailable"
            ? (isEn ? "Unavailable" : "Utilgængelig")
            : (isEn ? "Unknown" : "Ukendt");
          vHeaderPillHtml = `<button type="button" class="pill pill-btn pill-warn" data-detail="heat">⚠️ ${esc(uLbl)}</button>`;
        } else if (hasTempCap) {
          const vRetCls = !Number.isFinite(vRetTemp) || vMotivationDisabled
            ? "pill-muted"
            : (!allowBonus
              ? (vRetTemp <= vPenalty ? "pill-ok" : "pill-bad")
              : (vRetTemp <= vBonus ? "pill-ok" : vRetTemp < vPenalty ? "pill-warn" : "pill-bad"));
          const vRetTxt = Number.isFinite(vRetTemp) ? `🎯 ${isEn ? "Return" : "Retur"} ${fmtNum(vRetTemp, 1)} °C` : `${isEn ? "Return" : "Retur"} –`;
          vHeaderPillHtml = `<button type="button" class="pill pill-btn ${vRetCls}" data-detail="heat">${esc(vRetTxt)}</button>`;
        } else if (hasCoolingCap && Number.isFinite(vCool) && vCool > 0) {
          const vCoolCls = (vCoolLow !== null && vCool < vCoolLow)
            ? "pill-bad"
            : (vCoolHigh !== null ? (vCool >= vCoolHigh ? "pill-ok" : "pill-warn") : "pill-ok");
          const vCoolTxt = `❄️ ${isEn ? "Cooling" : "Afkøling"} ${fmtNum(vCool, 1)} °C`;
          vHeaderPillHtml = `<button type="button" class="pill pill-btn ${vCoolCls}" data-detail="heat">${esc(vCoolTxt)}</button>`;
        } else {
          vHeaderPillHtml = `<button type="button" class="pill pill-btn pill-muted" data-detail="heat">${esc(ka.data_source || (isEn ? "Details" : "Detaljer"))}</button>`;
        }

        const vBars = vDayNums.map((dayNum) => {
          const kwh = Number(vDaysObj[String(dayNum)]) || 0;
          return {
            lbl: `${dayNum}. ${vDailyMoKey.toLowerCase()}`,
            shortLbl: `${dayNum}.`,
            val: kwh,
            sub: vPriceKwh > 0 ? `${fmtNum(kwh * vPriceKwh, 0)} kr.` : "",
          };
        });

        const vHddPick = pickYearVal(kIns.kwh_per_hdd, curYrNum);
        const vHddCur = vHddPick.value;
        const vR2 = kIns.temp_r2_pct;
        const hasForecastCap = kCaps.has("forecast") && Number.isFinite(Number(kFc.expected_kwh)) && Number.isFinite(Number(kFc.budget_kwh)) && Number(kFc.budget_kwh) > 0;
        const vFcDiffPct = hasForecastCap ? Math.round(((Number(kFc.expected_kwh) / Number(kFc.budget_kwh)) - 1) * 100) : null;

        const vBillPick = pickYearVal(kBill, curYrNum, "total_", "_kr");
        const billTotal = vBillPick.value;
        const billYrStr = String(vBillPick.year);
        const hasBillingCap = kCaps.has("billing") && billTotal !== null && billTotal !== undefined && Number.isFinite(Number(billTotal));
        const fixedFee = Number(kTar.annual_fixed_fee_dkk || 0);
        const rawYtdCost = optNum(kCost.ytd_dkk);
        const ytdCostMatchesYr = kCost.year == null || String(kCost.year) === vHeatYr;
        const ytdCost = (rawYtdCost !== null && ytdCostMatchesYr) ? rawYtdCost : NaN;
        const billYrSuffix = billYrStr !== vHeatYr ? ` (${billYrStr})` : "";
        const billingSuffix = hasBillingCap
          ? ` · ${isEn ? "billed" : "opkrævet"}${billYrSuffix} ${fmtNum(billTotal, 0)} kr.`
          : (fixedFee > 0 ? ` · ${isEn ? "fixed fee" : "fast bidrag"} ~${fmtNum(fixedFee, 0)} ${isEn ? "kr./yr" : "kr./år"}` : "");
        const hasSettlementCap = kCaps.has("settlement") && kStl.remaining_dkk !== null && kStl.remaining_dkk !== undefined && Number.isFinite(Number(kStl.remaining_dkk));
        const stlSuffix = hasSettlementCap
          ? (() => {
            const rem = Number(kStl.remaining_dkk);
            const remAbs = fmtNum(Math.abs(rem), 0);
            const isEarly = kStl.early_period === true;
            const prefix = kStl.source === "manual_aconto"
              ? (isEn ? "annual est. " : "årsestimat ")
              : "";
            const earlyNote = isEarly
              ? (isEn ? " (early in heating year)" : " (tidligt i varmeåret)")
              : "";
            if (isEarly && rem < -50) {
              return ` · ${prefix}${isEn ? `~-${remAbs} kr. vs. aconto` : `~-${remAbs} kr. mod aconto`}${earlyNote}`;
            }
            if (rem < -50) return ` · ${prefix}${isEn ? `est. -${remAbs} kr. refund` : `~${remAbs} kr. til gode`}${earlyNote}`;
            if (rem > 50) return ` · ${prefix}${isEn ? `est. +${remAbs} kr. extra` : `~+${remAbs} kr. efterbetaling`}${earlyNote}`;
            return ` · ${prefix}${isEn ? "on target vs. aconto" : "passer med aconto"}${earlyNote}`;
          })()
          : "";

        const safeHeatLink = dfIsSafePath(cfg.heat_link) ? cfg.heat_link : "";
        const heatBtnHtml = safeHeatLink
          ? `<button type="button" class="foot-btn" data-href="${esc(safeHeatLink)}">🔥 ${isEn ? "Open Heating card" : "Åbn Fjernvarme-kortet"}</button><button type="button" class="foot-btn" data-detail="heat">📊 ${isEn ? "Quick view" : "Hurtig-visning"}</button>`
          : `<button type="button" class="foot-btn" data-detail="heat">🔥 ${isEn ? "Open Heating card" : "Åbn Fjernvarme-kortet"}</button>`;

        heatHtml = `
          <div class="glass ucard" data-section="heating">
            <div class="uhead">
              <div>
                <div class="utitle">🔥 ${isEn ? "District heating" : "Fjernvarme"}</div>
                <div class="usub">${esc(vUtilName)} · ${Number.isFinite(vYtdKwh) ? `${esc(vHeatYr)} ${isEn ? "YTD" : "ÅTD"} ${esc(fmtNum(vYtdKwh, 0))} kWh` : esc(ka.data_source || "Fjernvarme")}${heatUnavail ? ` · ${heatSt.state === "unavailable" ? (isEn ? "Sensor unavailable (cached)" : "Sensor utilgængelig (seneste data)") : (isEn ? "Sensor unknown (cached)" : "Sensor ukendt (seneste data)")}` : (isRolloverUnknown ? ` · ${isEn ? `awaiting ${curYr} data` : `afventer ${curYr}-data`}` : "")}</div>
              </div>
              ${vHeaderPillHtml}
            </div>

            <div class="kpis">
              <div class="kpi" data-more="${esc(heatSt.entity_id)}" role="button" tabindex="0">
                <div class="kpi-lbl">${esc(vLatestLbl)}</div>
                <div class="kpi-main">${vLatestKwh !== null ? esc(fmtNum(vLatestKwh, 1)) + " kWh" : "–"}</div>
                <div class="kpi-sub">${vLatestKr !== null ? "~" + esc(fmtNum(vLatestKr, 0)) + " kr." : "–"}</div>
              </div>
              <div class="kpi" data-more="${esc(heatSt.entity_id)}" role="button" tabindex="0">
                <div class="kpi-lbl">${isEn ? "This month" : "Denne måned"}</div>
                <div class="kpi-main">${vMtdKwh !== null ? esc(fmtNum(vMtdKwh, 0)) + " kWh" : "–"}</div>
                <div class="kpi-sub">${vMtdKwh !== null ? "~" + esc(fmtNum(vMtdKr, 0)) + " kr." : "–"}</div>
              </div>
              <div class="kpi" data-more="${esc(heatSt.entity_id)}" role="button" tabindex="0">
                <div class="kpi-lbl">${isEn ? `Daily avg (${vDailyMoKey})` : `Døgn-snit (${vDailyMoKey})`}</div>
                <div class="kpi-main">${vAvgKwh !== null ? esc(fmtNum(vAvgKwh, 1)) + " kWh" : "–"}</div>
                <div class="kpi-sub">${vAvgKr !== null ? "~" + esc(fmtNum(vAvgKr, 0)) + (isEn ? " kr./day" : " kr./dag") : "–"}</div>
              </div>
            </div>

            <div class="chart-box">
              <div class="chart-title">${isEn ? `Last 7 complete days (${vDailyMoKey}, kWh)` : `Seneste 7 komplette dage (${vDailyMoKey}, kWh)`}</div>
              ${renderBars(vBars, "fill-varme", "kWh", 1)}
            </div>

            <div class="insights">
              ${hasTempCap ? (() => {
                const vFwd = Number(ka.forward_temp);
                const extraCool = (Number.isFinite(vFwd) && vFwd > 0 && Number.isFinite(vCool) && vCool > 0)
                  ? ` · ${isEn ? "fwd" : "frem"} ${fmtNum(vFwd, 1)} °C · ΔT ${fmtNum(vCool, 1)} °C`
                  : "";
                return `<div class="ins"><span class="ins-ico">🎯</span><span><strong>${isEn ? "Return temp:" : "Returtemperatur:"}</strong> ${Number.isFinite(vRetTemp) ? `${esc(fmtNum(vRetTemp, 1))} °C` : "–"} ${allowBonus ? `(${isEn ? "bonus" : "bonus"} &lt; ${esc(fmtNum(vBonus, 0))} °C · ${isEn ? "penalty" : "tillæg"} &gt; ${esc(fmtNum(vPenalty, 0))} °C)` : `(${isEn ? "target" : "krav"} ≤ ${esc(fmtNum(vPenalty, 0))} °C)`}${esc(extraCool)}</span></div>`;
              })() : (hasCoolingCap && Number.isFinite(vCool) && vCool > 0 ? `
                <div class="ins"><span class="ins-ico">❄️</span><span><strong>${isEn ? "Cooling (ΔT):" : "Afkøling (ΔT):"}</strong> ${esc(fmtNum(vCool, 1))} °C${vCoolLow !== null ? ` (${isEn ? "target" : "mål"} ${esc(fmtNum(vCoolLow, 0))}${vCoolHigh !== null ? `–${esc(fmtNum(vCoolHigh, 0))}` : "+"} °C)` : ""}</span></div>
              ` : "")}
              <div class="ins"><span class="ins-ico">🌡️</span><span><strong>${isEn ? "Weather efficiency:" : "Klimastyret forbrug:"}</strong> ${vHddCur ? `${esc(fmtNum(vHddCur, 2))} kWh/${isEn ? "HDD" : "graddag"}` : "–"}${vR2 ? ` (R² ${esc(fmtNum(vR2, 0))} %)` : ""}${vFcDiffPct !== null ? ` · ${isEn ? "forecast" : "prognose"} ${vFcDiffPct > 0 ? "+" : ""}${vFcDiffPct} % vs. budget` : ""}</span></div>
              <div class="ins"><span class="ins-ico">🧾</span><span><strong>${esc(vHeatYr)} ${isEn ? (hasBillingCap ? "variable / bills:" : "variable:") : (hasBillingCap ? "variabelt / regninger:" : "variabelt:")}</strong> ${Number.isFinite(ytdCost) ? `~${esc(fmtNum(ytdCost, 0))} kr.` : "–"}${vPriceKwh > 0 ? ` (${esc(fmtNum(vPriceKwh, 3))} kr/kWh)` : ""}${esc(billingSuffix)}${esc(stlSuffix)}</span></div>
            </div>

            <div class="ufoot">
              ${heatBtnHtml}
            </div>
          </div>
        `;
      }

      // --- 4. Combined Month Totals & Hero ---
      const vMtdKrSafe = hasHeat ? vMtdKr : 0;
      const wMtdKrSafe = hasWater ? wMtdKr : 0;
      const elMtdKrSafe = hasEl ? elMtdKr : 0;
      const totalMtdKr = Math.round(elMtdKrSafe + vMtdKrSafe + wMtdKrSafe);
      const refDays = Math.max(
        hasEl ? elMtdDays : 0,
        hasWater ? wMtdDays : 0,
        hasHeat && vDayNums.length ? Math.max(...vDayNums) : 0,
        1
      );
      const totalDayKr = totalMtdKr / refDays;

      const elEvShare = (hasEv && totalMtdKr > 0) ? Math.round((elMtdEvKr / totalMtdKr) * 100) : 0;
      const elHouseShare = (hasEl && totalMtdKr > 0)
        ? Math.round(((hasEv ? elMtdHouseKr : elMtdKrSafe) / totalMtdKr) * 100)
        : 0;
      const vShare = (hasHeat && totalMtdKr > 0) ? Math.round((vMtdKrSafe / totalMtdKr) * 100) : 0;
      const wShare = (hasWater && totalMtdKr > 0) ? Math.max(0, 100 - elEvShare - elHouseShare - vShare) : 0;

      const activeTitles = [];
      if (hasEl) activeTitles.push(isEn ? "Electricity" : "Strøm");
      if (hasWater) activeTitles.push(isEn ? "water" : "vand");
      if (hasHeat) activeTitles.push(isEn ? "district heating" : "fjernvarme");
      const defaultHeroTitle = activeTitles.length >= 2
        ? `${activeTitles.slice(0, -1).join(", ")} ${isEn ? "and" : "og"} ${activeTitles[activeTitles.length - 1]} ${isEn ? "combined" : "samlet"}`
        : (activeTitles[0] || (isEn ? "Utility overview" : "Forbrugsoverblik"));
      const heroTitle = cfg.title || (defaultHeroTitle.charAt(0).toUpperCase() + defaultHeroTitle.slice(1));

      const navItems = (Array.isArray(cfg.nav_links) ? cfg.nav_links : []).filter((item) => {
        if (!item || !dfIsSafePath(item.path) || !item.label) return false;
        if (item.admin_only && !this._hass?.user?.is_admin) return false;
        if (Array.isArray(item.users) && item.users.length > 0) {
          if (!this._hass?.user?.is_admin && !item.users.includes(this._hass?.user?.id)) return false;
        }
        return true;
      });

      const legendHtml = [
        hasEv ? `<span class="leg-item"><span class="dot seg-ev"></span>🚗 ${isEn ? "EV" : "Elbil"}: ${esc(fmtNum(elMtdEvKr, 0))} kr. (${elEvShare}%)</span>` : "",
        hasEl ? `<span class="leg-item"><span class="dot seg-el"></span>⚡ ${hasEv ? (isEn ? "Electricity (house)" : "Strøm (hus)") : (isEn ? "Electricity" : "Strøm")}: ${esc(fmtNum(hasEv ? elMtdHouseKr : elMtdKrSafe, 0))} kr. (${elHouseShare}%)</span>` : "",
        hasHeat ? `<span class="leg-item"><span class="dot seg-varme"></span>🔥 ${isEn ? "Heating" : "Fjernvarme"}: ~${esc(fmtNum(vMtdKrSafe, 0))} kr. (${vShare}%)</span>` : "",
        hasWater ? `<span class="leg-item"><span class="dot seg-vand"></span>💧 ${isEn ? "Water" : "Vand"}: ~${esc(fmtNum(wMtdKrSafe, 0))} kr. (${wShare}%)</span>` : "",
      ].filter(Boolean).join("");

      const emptySetupHtml = activeCols === 0 ? `
        <div class="glass">
          <div class="utitle">📊 ${isEn ? "Danish Utility Overview" : "Dansk Forbrugsoverblik"}</div>
          <div class="hero-sub">${isEn ? "Select your Dansk Fjernvarme overview sensor and optional electricity/water sensors in the card editor." : "Vælg din Dansk Fjernvarme-oversigtssensor og evt. el-/vandsensorer i kort-editoren."}</div>
        </div>
      ` : "";

      const mainHtml = activeCols > 0 ? `
        <div class="glass">
          <div class="hero-top">
            <div>
              <div class="eyebrow">${isEn ? "Utilities & cost" : "Forbrug & økonomi"} · ${esc(monthHeading)}</div>
              <div class="hero-title">${esc(heroTitle)}</div>
              <div class="hero-sub">${isEn ? "Simple overview of consumption, estimated costs and key metrics." : "Simpelt overblik over forbrug, estimerede udgifter og nøgletal — klik videre for fulde grafer."}</div>
            </div>
            <div class="hero-total">
              <div class="hero-kr">~${esc(fmtNum(totalMtdKr, 0))} kr.</div>
              <div class="hero-avg">${isEn ? "Month to date" : "Måned til dato"} · ~${esc(fmtNum(totalDayKr, 0))} ${isEn ? "kr./day" : "kr./dag"}</div>
            </div>
          </div>

          <div class="split-bar" aria-label="${isEn ? "Cost split" : "Udgiftsfordeling"}">
            ${elEvShare > 0 ? `<div class="seg-ev" style="width:${elEvShare}%" title="${isEn ? "EV charging" : "Elbil-ladning"}: ${esc(fmtNum(elMtdEvKr, 0))} kr. (${elEvShare}%)"></div>` : ""}
            ${elHouseShare > 0 ? `<div class="seg-el" style="width:${elHouseShare}%" title="${hasEv ? (isEn ? "Electricity (house)" : "Strøm (hus)") : (isEn ? "Electricity" : "Strøm")}: ${esc(fmtNum(hasEv ? elMtdHouseKr : elMtdKrSafe, 0))} kr. (${elHouseShare}%)"></div>` : ""}
            ${vShare > 0 ? `<div class="seg-varme" style="width:${vShare}%" title="${isEn ? "District heating" : "Fjernvarme"}: ~${esc(fmtNum(vMtdKrSafe, 0))} kr. (${vShare}%)"></div>` : ""}
            ${wShare > 0 ? `<div class="seg-vand" style="width:${wShare}%" title="${isEn ? "Water" : "Vand"}: ~${esc(fmtNum(wMtdKrSafe, 0))} kr. (${wShare}%)"></div>` : ""}
          </div>

          <div class="legend${navItems.length ? " has-nav" : ""}">${legendHtml}</div>

          ${navItems.length ? `
            <div class="nav-row">
              ${navItems.map((it) => `<button class="nav-chip" data-href="${esc(it.path)}">${esc(it.label)}</button>`).join("")}
            </div>
          ` : ""}
        </div>

        <div class="cols cols-${activeCols}">
          ${elHtml}
          ${waterHtml}
          ${heatHtml}
        </div>
      ` : emptySetupHtml;

      const modalHtml = this._renderDetailModal({
        isEn, fmtNum, cfg, st,
        hasEl, hasEv, hasWater, hasHeat,
        elStats, elPrices, elMtdKwh, elMtdKr, elEvPct,
        wInfo, wStats, wPriceM3, wMtdKr,
        heatSt, emptyMsg,
      });

      this._ensureShell();
      const mainEl = this.shadowRoot.getElementById("dfMain");
      const modalRoot = this.shadowRoot.getElementById("dfModalRoot");

      if (mainEl) {
        mainEl.innerHTML = mainHtml;
        this._bindDfEvents(mainEl);
      }

      if (modalRoot) {
        if (this._activeDetail === "heat" && heatSt) {
          const heatCfg = {
            entity: heatSt.entity_id,
            language: lang,
            bonus_temp: cfg.bonus_temp,
            penalty_temp: cfg.penalty_temp,
            show_sync_bar: true,
          };
          const heatSig = JSON.stringify(heatCfg);
          const alreadyMounted = this._modalRenderedKind === "heat"
            && Boolean(this._embeddedHeatCard)
            && Boolean(this.shadowRoot.getElementById("dfEmbeddedHeatHost"));
          if (alreadyMounted) {
            // Keep the embedded card & any live MitID WS/QR session mounted in place;
            // only forward updated config/hass without tearing down #dfModalRoot.
            if (this._embeddedHeatSig !== heatSig && typeof this._embeddedHeatCard.setConfig === "function") {
              this._embeddedHeatCard.setConfig(heatCfg);
              this._embeddedHeatSig = heatSig;
            }
            if (this.isConnected !== false) this._embeddedHeatCard.hass = this._hass;
          } else {
            modalRoot.innerHTML = modalHtml;
            this._bindDfEvents(modalRoot);
            const host = this.shadowRoot.getElementById("dfEmbeddedHeatHost");
            if (host && typeof host.appendChild === "function" && this.isConnected !== false) {
              if (!this._embeddedHeatCard) {
                this._embeddedHeatCard = document.createElement("kmd-easy-energy-card");
              }
              if (this._embeddedHeatSig !== heatSig && typeof this._embeddedHeatCard.setConfig === "function") {
                this._embeddedHeatCard.setConfig(heatCfg);
                this._embeddedHeatSig = heatSig;
              }
              host.appendChild(this._embeddedHeatCard);
              this._embeddedHeatCard.hass = this._hass;
            }
            this._modalRenderedKind = "heat";
          }
        } else if (this._activeDetail && modalHtml) {
          modalRoot.innerHTML = modalHtml;
          this._bindDfEvents(modalRoot);
          this._modalRenderedKind = this._activeDetail;
        } else if (this._modalRenderedKind !== null) {
          modalRoot.innerHTML = "";
          this._modalRenderedKind = null;
        }
        if (this._pendingModalFocus === "open" && this._activeDetail) {
          this._pendingModalFocus = null;
          const target = this.shadowRoot.getElementById("dfModalBack")
            || this.shadowRoot.getElementById("dfModalClose")
            || this.shadowRoot.getElementById("dfModalBackdrop");
          if (target && typeof target.focus === "function") target.focus();
        } else if (this._pendingModalFocus === "close" && !this._activeDetail) {
          this._pendingModalFocus = null;
          const openers = (mainEl && typeof mainEl.querySelectorAll === "function")
            ? [...mainEl.querySelectorAll("[data-detail]")]
            : [];
          const opener = (this._dfReturnFocusIdx != null && openers[this._dfReturnFocusIdx])
            || openers.find((b) => b.dataset?.detail === this._dfPrevDetail)
            || openers[0];
          if (opener && typeof opener.focus === "function") opener.focus();
        }
      }
    }

    _ensureShell() {
      if (this._shellReady && this.shadowRoot.getElementById("dfMain") && this.shadowRoot.getElementById("dfModalRoot")) {
        return;
      }
      this.shadowRoot.innerHTML = `
        <style>
          :host {
            display: block;
            --_card-bg: var(--ha-card-background, var(--card-background-color, #fff));
            --_fg: var(--primary-text-color, #1f2937);
            --_fg-muted: var(--secondary-text-color, #475569);
            color: var(--_fg);
          }
          :host([dark]) {
            --_card-bg: var(--ha-card-background, var(--card-background-color, #1c1c1c));
            --_fg: var(--primary-text-color, #f1f5f9);
            --_fg-muted: var(--secondary-text-color, #cbd5e1);
          }
          .wrap { display: flex; flex-direction: column; gap: 14px; container-type: inline-size; }
          #dfMain { display: flex; flex-direction: column; gap: 14px; }
          .glass {
            border-radius: var(--ha-card-border-radius, 22px);
            padding: 18px 20px;
            background: color-mix(in srgb, var(--_card-bg) 66%, transparent);
            backdrop-filter: blur(18px) saturate(165%);
            -webkit-backdrop-filter: blur(18px) saturate(165%);
            border: 1px solid var(--ha-card-border-color, rgba(148,163,184,0.28));
            box-shadow: 0 8px 28px rgba(0,0,0,0.09);
            color: var(--_fg);
          }
          .hero-top {
            display: flex;
            justify-content: space-between;
            align-items: flex-end;
            gap: 14px;
            flex-wrap: wrap;
          }
          .eyebrow {
            font-size: 12px;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--_fg-muted);
          }
          .hero-title {
            font-size: 23px;
            font-weight: 800;
            margin-top: 3px;
            line-height: 1.2;
          }
          .hero-sub {
            font-size: 13px;
            color: var(--_fg-muted);
            margin-top: 3px;
          }
          .hero-total { text-align: right; }
          .hero-kr {
            font-size: 28px;
            font-weight: 800;
            line-height: 1.1;
          }
          .hero-avg {
            font-size: 12.5px;
            color: var(--_fg-muted);
            margin-top: 2px;
          }
          .split-bar {
            display: flex;
            height: 10px;
            border-radius: 999px;
            overflow: hidden;
            background: rgba(148,163,184,0.20);
            margin: 14px 0 10px;
            gap: 2px;
          }
          .seg-ev { background: linear-gradient(90deg, #a855f7, #7c3aed); }
          .seg-el { background: linear-gradient(90deg, #3b82f6, #2563eb); }
          .seg-varme { background: linear-gradient(90deg, #fb923c, #ea580c); }
          .seg-vand { background: linear-gradient(90deg, #22d3ee, #0891b2); }
          .legend {
            display: flex;
            flex-wrap: wrap;
            gap: 14px;
            font-size: 13px;
            font-weight: 600;
            margin-bottom: 2px;
          }
          .legend.has-nav { margin-bottom: 14px; }
          .leg-item { display: inline-flex; align-items: center; gap: 6px; }
          .dot { width: 9px; height: 9px; border-radius: 999px; display: inline-block; }
          .nav-row { display: flex; flex-wrap: wrap; gap: 8px; }
          .nav-chip {
            appearance: none;
            min-height: 36px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
            border: 1px solid rgba(148,163,184,0.32);
            background: color-mix(in srgb, var(--_card-bg) 55%, transparent);
            color: var(--_fg);
            font-family: inherit;
            font-size: 12.5px;
            font-weight: 700;
            padding: 6px 13px;
            border-radius: 999px;
            cursor: pointer;
            transition: transform 0.12s ease, background 0.15s ease;
          }
          .nav-chip:hover {
            background: color-mix(in srgb, var(--primary-color, #0369a1) 14%, transparent);
          }
          .nav-chip:active { transform: scale(0.97); }
          .nav-chip:focus-visible, .foot-btn:focus-visible, .pill-btn:focus-visible, .df-tab:focus-visible, .df-close-btn:focus-visible, .df-back-btn:focus-visible, .kpi[data-more]:focus-visible {
            outline: 2px solid var(--primary-color, #0369a1);
            outline-offset: 2px;
          }
          .cols {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 14px;
          }
          .cols.cols-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
          .cols.cols-1 { grid-template-columns: 1fr; }
          @container (max-width: 1080px) {
            .cols, .cols.cols-2, .cols.cols-1 { grid-template-columns: 1fr; }
            .hero-total { text-align: left; }
          }
          .ucard { display: flex; flex-direction: column; gap: 13px; }
          .uhead {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            flex-wrap: wrap;
            gap: 8px;
          }
          .utitle {
            font-size: 18px;
            font-weight: 800;
            display: flex;
            align-items: center;
            gap: 7px;
          }
          .usub {
            font-size: 12px;
            color: var(--_fg-muted);
            margin-top: 2px;
          }
          .pill {
            font-size: 11.5px;
            font-weight: 700;
            padding: 4px 10px;
            border-radius: 999px;
            white-space: nowrap;
          }
          .pill-ok { background: rgba(34,197,94,0.18); color: #166534; }
          .pill-warn { background: rgba(245,158,11,0.22); color: #92400e; }
          .pill-bad { background: rgba(239,68,68,0.22); color: #b91c1c; }
          .pill-muted { background: rgba(148,163,184,0.20); color: var(--_fg-muted); }
          .kpis {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 8px;
          }
          .kpi {
            padding: 10px 10px;
            border-radius: 14px;
            background: color-mix(in srgb, var(--_card-bg) 54%, transparent);
            border: 1px solid rgba(148,163,184,0.20);
          }
          .kpi[data-more] { cursor: pointer; transition: border-color 0.15s ease; }
          .kpi[data-more]:hover { border-color: color-mix(in srgb, var(--primary-color, #0369a1) 45%, transparent); }
          .kpi-lbl {
            font-size: 11px;
            font-weight: 700;
            color: var(--_fg-muted);
          }
          .kpi-main {
            font-size: 15.5px;
            font-weight: 800;
            margin-top: 3px;
            line-height: 1.2;
          }
          .kpi-sub {
            font-size: 11.5px;
            color: var(--_fg-muted);
            margin-top: 2px;
          }
          .chart-box {
            padding: 10px 12px;
            border-radius: 14px;
            background: color-mix(in srgb, var(--_card-bg) 45%, transparent);
            border: 1px solid rgba(148,163,184,0.18);
          }
          .chart-head {
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 4px 8px;
            margin-bottom: 6px;
            min-width: 0;
          }
          .chart-head .chart-title { margin-bottom: 0; min-width: 0; }
          .mini-leg {
            display: inline-flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 4px 8px;
            font-size: 10.5px;
            font-weight: 700;
            color: var(--_fg-muted);
            max-width: 100%;
            white-space: normal;
          }
          .mini-leg-item { display: inline-flex; align-items: center; gap: 4px; }
          .mini-dot { width: 7px; height: 7px; border-radius: 999px; display: inline-block; }
          .chart-title {
            font-size: 11px;
            font-weight: 700;
            color: var(--_fg-muted);
            margin-bottom: 6px;
          }
          .bars {
            display: grid;
            grid-template-columns: repeat(7, minmax(0, 1fr));
            gap: 6px;
            align-items: end;
            height: 76px;
          }
          .bar-col {
            display: flex;
            flex-direction: column;
            align-items: center;
            height: 100%;
            justify-content: flex-end;
            gap: 3px;
          }
          .bar-val {
            font-size: 10px;
            font-weight: 700;
            color: var(--_fg-muted);
            line-height: 1;
          }
          .bar-track {
            width: 100%;
            max-width: 24px;
            flex: 1 1 auto;
            display: flex;
            align-items: flex-end;
          }
          .bar-fill {
            width: 100%;
            border-radius: 6px 6px 3px 3px;
            min-height: 3px;
          }
          .bar-stack {
            width: 100%;
            border-radius: 6px 6px 3px 3px;
            overflow: hidden;
            display: flex;
            flex-direction: column;
            justify-content: flex-end;
            min-height: 3px;
          }
          .bar-seg { width: 100%; }
          .bar-seg-sep {
            border-bottom: 1px solid rgba(255,255,255,0.45);
            box-sizing: border-box;
          }
          .fill-ev { background: linear-gradient(180deg, #c084fc, #7c3aed); }
          .fill-el { background: linear-gradient(180deg, #60a5fa, #2563eb); }
          .fill-vand { background: linear-gradient(180deg, #22d3ee, #0891b2); }
          .fill-varme { background: linear-gradient(180deg, #fb923c, #ea580c); }
          .bar-lbl {
            font-size: 10px;
            font-weight: 600;
            color: var(--_fg-muted);
            line-height: 1;
          }
          .empty-bars {
            font-size: 12px;
            color: var(--_fg-muted);
            padding: 16px 0;
            text-align: center;
          }
          .insights {
            display: flex;
            flex-direction: column;
            gap: 6px;
            font-size: 12.5px;
            line-height: 1.4;
          }
          .ins { display: flex; gap: 7px; align-items: flex-start; }
          .ins-ico { flex: 0 0 auto; }
          .link-btn {
            appearance: none;
            display: inline;
            box-sizing: border-box;
            border: 0;
            background: none;
            padding: 2px 3px;
            color: var(--primary-color, #0369a1);
            font: inherit;
            font-weight: 700;
            cursor: pointer;
            text-decoration: underline;
            text-underline-offset: 2px;
          }
          .ufoot {
            margin-top: auto;
            display: flex;
            gap: 8px;
            flex-wrap: wrap;
            padding-top: 4px;
          }
          .foot-btn {
            appearance: none;
            min-height: 44px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
            border: 1px solid color-mix(in srgb, var(--primary-color, #0369a1) 40%, transparent);
            background: color-mix(in srgb, var(--primary-color, #0369a1) 12%, transparent);
            color: var(--_fg);
            font-family: inherit;
            font-size: 12.5px;
            font-weight: 700;
            padding: 7px 12px;
            border-radius: 12px;
            cursor: pointer;
          }
          .foot-btn:hover {
            background: color-mix(in srgb, var(--primary-color, #0369a1) 22%, transparent);
          }
          .pill-btn {
            min-height: 32px;
            min-width: 0;
            padding: 5px 11px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
            border: 0;
            font-family: inherit;
            cursor: pointer;
            transition: transform 0.12s ease, filter 0.15s ease;
          }
          .pill-btn:hover { filter: brightness(1.08); transform: translateY(-1px); }
          .df-modal-backdrop {
            position: fixed;
            inset: 0;
            z-index: 9999;
            background: rgba(15, 23, 42, 0.62);
            backdrop-filter: blur(8px);
            -webkit-backdrop-filter: blur(8px);
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 16px;
          }
          .df-modal {
            width: min(940px, 96vw);
            max-height: 90vh;
            overflow-y: auto;
            border-radius: var(--ha-card-border-radius, 22px);
            padding: 20px;
            background: color-mix(in srgb, var(--_card-bg) 94%, transparent);
            border: 1px solid var(--ha-card-border-color, rgba(148,163,184,0.28));
            box-shadow: 0 24px 60px rgba(0,0,0,0.36);
            color: var(--_fg);
            display: flex;
            flex-direction: column;
            gap: 14px;
            container-type: inline-size;
          }
          .df-modal-wide { width: min(1140px, 96vw); }
          .df-modal-head {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 10px;
            flex-wrap: wrap;
          }
          .df-modal-head-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
          .df-back-btn {
            appearance: none;
            min-height: 44px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
            border: 1px solid rgba(148,163,184,0.30);
            background: rgba(148,163,184,0.10);
            color: inherit;
            font-family: inherit;
            font-size: 12.5px;
            font-weight: 700;
            padding: 6px 14px;
            border-radius: 999px;
            cursor: pointer;
            flex: 0 0 auto;
            transition: background 0.15s ease, transform 0.12s ease;
          }
          .df-back-btn:hover { background: rgba(148,163,184,0.20); }
          .df-back-btn:active { transform: scale(0.97); }
          .df-foot-back {
            border-color: rgba(148,163,184,0.30);
            background: rgba(148,163,184,0.10);
          }
          .df-foot-back:hover { background: rgba(148,163,184,0.20); }
          .df-modal-title { font-size: 19px; font-weight: 800; }
          .df-modal-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
          .df-tabs { display: inline-flex; gap: 6px; flex-wrap: wrap; }
          .df-tab {
            appearance: none;
            min-height: 44px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
            border: 1px solid rgba(148,163,184,0.32);
            background: rgba(148,163,184,0.10);
            color: inherit;
            font-family: inherit;
            font-size: 12px;
            font-weight: 700;
            padding: 6px 12px;
            border-radius: 999px;
            cursor: pointer;
          }
          .df-tab.active {
            background: color-mix(in srgb, var(--primary-color, #0369a1) 22%, transparent);
            border-color: color-mix(in srgb, var(--primary-color, #0369a1) 60%, transparent);
          }
          .df-close-btn {
            appearance: none;
            min-height: 44px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
            border: 1px solid rgba(148,163,184,0.35);
            background: rgba(148,163,184,0.14);
            color: inherit;
            font-family: inherit;
            font-size: 12.5px;
            font-weight: 700;
            padding: 6px 14px;
            border-radius: 999px;
            cursor: pointer;
          }
          .df-modal-body { display: flex; flex-direction: column; gap: 13px; }
          .mkpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 9px; }
          @container (max-width: 680px) {
            .mkpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
            .df-modal { padding: 14px; }
          }
          .pbars { display: grid; gap: 2px; height: 120px; align-items: end; }
          .pbar-col { display: flex; flex-direction: column; align-items: center; height: 100%; justify-content: flex-end; gap: 2px; min-width: 0; }
          .pbar-col.day-sep { border-left: 1px dashed rgba(148,163,184,0.45); padding-left: 2px; }
          .pbar-top { font-size: 9px; line-height: 1; height: 10px; color: #0369a1; font-weight: 800; }
          .pbar-track { width: 100%; flex: 1 1 auto; display: flex; align-items: flex-end; }
          .pbar-fill { width: 100%; border-radius: 4px 4px 2px 2px; min-height: 4px; }
          .p-low { background: linear-gradient(180deg, #4ade80, #16a34a); }
          .p-mid { background: linear-gradient(180deg, #fbbf24, #d97706); }
          .p-high { background: linear-gradient(180deg, #f87171, #dc2626); }
          .pbar-fill.is-now { outline: 2px solid var(--_fg); outline-offset: 0; }
          .pbar-fill.is-best { box-shadow: 0 0 0 1.5px #38bdf8; }
          .pbar-lbl { font-size: 9px; font-weight: 600; color: var(--_fg-muted); line-height: 1; height: 10px; white-space: nowrap; }
          .pbar-lbl.is-now-lbl { color: var(--_fg); font-weight: 800; }
          .mbars { display: grid; gap: 3px; height: 110px; align-items: end; }
          .mbar-col { display: flex; flex-direction: column; align-items: center; height: 100%; justify-content: flex-end; gap: 3px; min-width: 0; }
          .mbar-track { width: 100%; max-width: 18px; flex: 1 1 auto; display: flex; align-items: flex-end; }
          .mbar-lbl { font-size: 9.5px; font-weight: 600; color: var(--_fg-muted); line-height: 1; height: 10px; white-space: nowrap; }
          .df-heat-host { width: 100%; }
          :host([dark]) .pill-ok { color: #4ade80; }
          :host([dark]) .pill-warn { color: #fbbf24; }
          :host([dark]) .pill-bad { color: #f87171; }
          :host([dark]) .link-btn, :host([dark]) .pbar-top { color: #38bdf8; }
        </style>
        <div class="wrap" id="dfWrap">
          <div id="dfMain"></div>
          <div id="dfModalRoot"></div>
        </div>
      `;
      this._shellReady = true;
    }

    _bindDfEvents(root) {
      if (!root || typeof root.querySelectorAll !== "function") return;
      root.querySelectorAll("[data-href]").forEach((el) => {
        el.addEventListener("click", () => {
          this._activeDetail = null;
          dfNavigate(el.dataset.href);
        });
      });
      root.querySelectorAll("[data-more]").forEach((el) => {
        const open = () => this._openMoreInfo(el.dataset.more);
        el.addEventListener("click", open);
        el.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            open();
          }
        });
      });
      const detailEls = [...root.querySelectorAll("[data-detail]")];
      detailEls.forEach((el, idx) => {
        el.addEventListener("click", () => {
          if (!this._activeDetail) {
            this._dfReturnFocusIdx = idx;
            this._pendingModalFocus = "open";
          }
          this._activeDetail = el.dataset.detail;
          this._lastSig = null;
          this._render();
        });
      });
      root.querySelectorAll("[data-modal-close]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this._dfPrevDetail = this._activeDetail;
          this._activeDetail = null;
          this._pendingModalFocus = "close";
          this._lastSig = null;
          this._render();
        });
      });
      const backdrop = typeof root.querySelector === "function" ? root.querySelector("#dfModalBackdrop") : this.shadowRoot.getElementById("dfModalBackdrop");
      if (backdrop) {
        backdrop.addEventListener("click", (ev) => {
          if (ev.target === backdrop) {
            this._dfPrevDetail = this._activeDetail;
            this._activeDetail = null;
            this._pendingModalFocus = "close";
            this._lastSig = null;
            this._render();
          }
        });
      }
    }
  }

  class DanskForbrugCardEditor extends HTMLElement {
    setConfig(config) {
      this._config = { ...(config || {}) };
      if (this._rendered && this.shadowRoot && this.shadowRoot.getElementById("df_entity")) {
        this._syncControls();
      } else {
        this._render();
      }
    }
    set hass(hass) {
      const hadHass = Boolean(this._hass);
      this._hass = hass;
      if (!this._rendered || !hadHass) {
        const activeId = this.shadowRoot?.activeElement?.id || null;
        this._render();
        if (activeId) {
          const refocus = this.shadowRoot?.getElementById(activeId);
          if (refocus && typeof refocus.focus === "function") refocus.focus();
        }
      }
    }
    _collectDatalists() {
      const all = Object.values(this._hass?.states || {});
      return {
        dl_heat: all.filter((s) => s.entity_id.startsWith("sensor.") && (s.attributes?.utility_id || s.attributes?.portal_url || /fjernvarme|_overview|_overblik/i.test(s.entity_id))),
        dl_energy: all.filter((s) => s.entity_id.startsWith("sensor.") && (s.attributes?.device_class === "energy" || ["Wh", "kWh", "MWh", "GJ"].includes(s.attributes?.unit_of_measurement))),
        dl_price: all.filter((s) => s.entity_id.startsWith("sensor.") && /(price|pris|stromligning|energi_data_service|nordpool)/i.test(s.entity_id)),
        dl_water: all.filter((s) => s.entity_id.startsWith("sensor.") && (s.attributes?.device_class === "water" || /water|vand/i.test(s.entity_id))),
        dl_flow: all.filter((s) => s.entity_id.startsWith("sensor.") && /min_flow|flow/i.test(s.entity_id)),
      };
    }
    _syncControls() {
      if (!this.shadowRoot) return;
      const c = this._config || {};
      const setVal = (id, v) => {
        const el = this.shadowRoot.getElementById(id);
        if (el && el.value !== v) el.value = v;
      };
      [
        "entity", "el_entity", "el_price_entity", "ev_entity",
        "water_entity", "water_min_flow_entity", "title",
        "el_subtitle", "water_subtitle", "el_link", "ev_link", "heat_link", "water_link",
      ].forEach((k) => setVal(`df_${k}`, c[k] || ""));
      setVal("df_language", c.language === "en" ? "en" : "da");
      ["el_fixed_price", "water_price_m3", "ev_hour_offset"].forEach((k) => {
        setVal(`df_${k}`, c[k] == null ? "" : String(c[k]));
      });
    }
    _emit(patch) {
      const next = { ...this._config, ...patch };
      Object.keys(next).forEach((k) => {
        if (next[k] === undefined || next[k] === "") delete next[k];
      });
      this._config = next;
      if (typeof this.dispatchEvent === "function" && typeof CustomEvent === "function") {
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
      }
    }
    _render() {
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      this._rendered = true;
      const c = this._config || {};
      const advOpen = Boolean(this.shadowRoot?.getElementById("df_adv_details")?.open);
      const lists = this._collectDatalists();
      const mkList = (id, items) =>
        `<datalist id="${id}">${items.map((s) => `<option value="${esc(s.entity_id)}">${esc(s.attributes?.friendly_name || s.entity_id)}</option>`).join("")}</datalist>`;
      const { dl_heat: heatOpts, dl_energy: energyOpts, dl_price: priceOpts, dl_water: waterOpts, dl_flow: flowOpts } = lists;

      this.shadowRoot.innerHTML = `
        <style>
          .ed { display: grid; gap: 10px; padding: 8px 0; font-family: inherit; }
          label { display: grid; gap: 4px; font-size: 12.5px; font-weight: 600; min-width: 0; }
          input, select { min-height: 44px; box-sizing: border-box; width: 100%; min-width: 0; padding: 8px; border-radius: 8px; border: 1px solid rgba(148,163,184,0.4); background: transparent; color: inherit; }
          .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
          details { border: 1px solid rgba(148,163,184,0.25); border-radius: 10px; padding: 8px 10px; }
          summary { min-height: 44px; display: flex; align-items: center; font-size: 12.5px; font-weight: 700; cursor: pointer; }
          .sub { display: grid; gap: 10px; margin-top: 10px; }
        </style>
        <div class="ed">
          <label>🔥 Fjernvarme-oversigtssensor (tom = auto-find)
            <input id="df_entity" list="dl_heat" value="${esc(c.entity || "")}" placeholder="Auto-find (*_overview)" />
          </label>
          <div class="row">
            <label>⚡ Elforbrug-sensor (kWh / Wh)
              <input id="df_el_entity" list="dl_energy" value="${esc(c.el_entity || "")}" placeholder="f.eks. sensor.eloverblik_energy_statistic" />
            </label>
            <label>⏱️ Elpris-sensor (kr/kWh)
              <input id="df_el_price_entity" list="dl_price" value="${esc(c.el_price_entity || "")}" placeholder="Strømligning / Energi Data Service" />
            </label>
          </div>
          <div class="row">
            <label>🚗 Elbil-lader (kWh / Wh, valgfri)
              <input id="df_ev_entity" list="dl_energy" value="${esc(c.ev_entity || "")}" placeholder="Ladeboks kWh-tæller" />
            </label>
            <label>💰 Fast elpris fallback (kr/kWh)
              <input id="df_el_fixed_price" type="number" step="0.01" value="${esc(c.el_fixed_price ?? "")}" placeholder="Valgfri" />
            </label>
          </div>
          <div class="row">
            <label>💧 Vandmåler (m³ eller L, valgfri)
              <input id="df_water_entity" list="dl_water" value="${esc(c.water_entity || "")}" placeholder="Målerportal eller vandmåler" />
            </label>
            <label>💧 Vandpris (kr./m³)
              <input id="df_water_price_m3" type="number" step="0.5" value="${esc(c.water_price_m3 ?? "")}" placeholder="72.5" />
            </label>
          </div>
          <div class="row">
            <label>Sprog / Language
              <select id="df_language">
                <option value="da" ${c.language !== "en" ? "selected" : ""}>Dansk</option>
                <option value="en" ${c.language === "en" ? "selected" : ""}>English</option>
              </select>
            </label>
            <label>Titel (valgfri)
              <input id="df_title" value="${esc(c.title || "")}" placeholder="Auto" />
            </label>
          </div>
          <details id="df_adv_details"${advOpen ? " open" : ""}>
            <summary>Avancerede felter &amp; genvejslinks</summary>
            <div class="sub">
              <div class="row">
                <label>Vand min-flow sensor (L/h)
                  <input id="df_water_min_flow_entity" list="dl_flow" value="${esc(c.water_min_flow_entity || "")}" placeholder="Auto fra Målerportal" />
                </label>
                <label>Elbil time-forskydning (tom = auto)
                  <input id="df_ev_hour_offset" type="number" step="1" value="${esc(c.ev_hour_offset ?? "")}" placeholder="Auto (-1 Eloverblik / 0 P1)" />
                </label>
              </div>
              <div class="row">
                <label>El-undertitel (valgfri)
                  <input id="df_el_subtitle" value="${esc(c.el_subtitle || "")}" placeholder="Auto" />
                </label>
                <label>Vand-undertitel (valgfri)
                  <input id="df_water_subtitle" value="${esc(c.water_subtitle || "")}" placeholder="Auto" />
                </label>
              </div>
              <div class="row">
                <label>El-link (sti, valgfri)
                  <input id="df_el_link" value="${esc(c.el_link || "")}" placeholder="/lovelace/energi" />
                </label>
                <label>Elbil-link (sti, valgfri)
                  <input id="df_ev_link" value="${esc(c.ev_link || "")}" placeholder="/lovelace/elbil" />
                </label>
              </div>
              <div class="row">
                <label>Fjernvarme-link (sti, valgfri)
                  <input id="df_heat_link" value="${esc(c.heat_link || "")}" placeholder="/lovelace/fjernvarme" />
                </label>
                <label>Vand-link (sti, valgfri)
                  <input id="df_water_link" value="${esc(c.water_link || "")}" placeholder="/energy" />
                </label>
              </div>
            </div>
          </details>
          ${mkList("dl_heat", heatOpts)}
          ${mkList("dl_energy", energyOpts)}
          ${mkList("dl_price", priceOpts)}
          ${mkList("dl_water", waterOpts)}
          ${mkList("dl_flow", flowOpts)}
        </div>
      `;

      [
        "entity", "el_entity", "el_price_entity", "ev_entity",
        "water_entity", "water_min_flow_entity", "language", "title",
        "el_subtitle", "water_subtitle", "el_link", "ev_link", "heat_link", "water_link",
      ].forEach((k) => {
        const el = this.shadowRoot.getElementById(`df_${k}`);
        if (el) el.addEventListener("change", (e) => this._emit({ [k]: String(e.target.value || "").trim() }));
      });
      ["el_fixed_price", "water_price_m3", "ev_hour_offset"].forEach((k) => {
        const el = this.shadowRoot.getElementById(`df_${k}`);
        if (el) {
          el.addEventListener("change", (e) => {
            const raw = String(e.target.value || "").trim();
            this._emit({ [k]: raw === "" ? undefined : Number(raw) });
          });
        }
      });
    }
  }

  const registerCustomCard = (entry) => {
    window.customCards = window.customCards || [];
    if (!window.customCards.some((c) => c && c.type === entry.type)) {
      window.customCards.push(entry);
    }
  };
  if (!customElements.get("kmd-easy-energy-card")) {
    customElements.define("kmd-easy-energy-card", KmdEasyEnergyCard);
  }
  if (!customElements.get("kmd-easy-energy-card-editor")) {
    customElements.define("kmd-easy-energy-card-editor", KmdEasyEnergyCardEditor);
  }
  registerCustomCard({
    type: "kmd-easy-energy-card",
    name: "Dansk Fjernvarme: Dashboard",
    description: "Plug-and-play dansk fjernvarme-dashboard med 1-klik MitID-sync, smart værk-vælger og Open-Meteo vejrindsigter",
    preview: true,
    documentationURL: "https://github.com/DKAnord/fjernvarme-dk-ha",
  });
  if (!customElements.get("dansk-forbrug-card")) {
    customElements.define("dansk-forbrug-card", DanskForbrugCard);
  }
  if (!customElements.get("dansk-forbrug-card-editor")) {
    customElements.define("dansk-forbrug-card-editor", DanskForbrugCardEditor);
  }
  registerCustomCard({
    type: "dansk-forbrug-card",
    name: "Dansk Fjernvarme: Samlet Forbrug (Valgfri add-on)",
    description: "Valgfrit add-on-kort til Dansk Fjernvarme: samler dit fjernvarmeværk med valgfri strøm (inkl. elbil-split) og vand — 0 YAML",
    preview: true,
    documentationURL: "https://github.com/DKAnord/fjernvarme-dk-ha",
  });
  console.info(`%c KMD-EASY-ENERGY-CARD %c v${VER} `, "background:#ea580c;color:#fff;font-weight:700", "background:#0f172a;color:#fff");
})();
