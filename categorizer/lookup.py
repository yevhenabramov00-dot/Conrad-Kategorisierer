"""
categorizer/lookup.py
---------------------
Local cache, high-precision domain keyword rules, and optional Gemini fallback.
Pure business logic – no UI dependencies.
"""

from __future__ import annotations

import json
import random
import re
import ssl
import time
import urllib.parse
import urllib.request

from categorizer import settings as app_settings

MANUAL_FALLBACK_TEXT = "Manuell pflegen"

# Domain keyword matching rules for instant, deterministic high-confidence matches
KEYWORD_RULES = [
    # ── Handwerkzeuge & Werkstatt (KS Tools) ───────────────
    (r"\b(auftragstasche|werkstatt-auftragstasche)\b", "2700480", "Werkstatt-Auftragstaschen"),
    (r"\b(flachrundzange)\b", "1517028", "Flachrundzangen"),
    (r"\b(wechselbit|bit-stecknuss|bit-set|bitset|bitsatz)\b", "1512020", "Bit-Sets"),
    (r"\b(schnell-ladegerät|ladepad|ladegerät)\b", "0502019", "Ladegeräte & Ladepads"),
    (r"\b(emonster.*akku|akku.*werkzeug)\b", "1506057", "Werkzeug-Akkus"),
    (r"\b(akku)\b.*\b(18v|li-ion|batterie)\b", "1506057", "Werkzeug-Akkus"),
    (r"\b(drehmomentschlüssel|reparatursatz.*drehmoment)\b", "0312024", "Drehmomentschlüssel"),
    (r"\b(druckluft-schlagschrauber|schlagschrauber)\b", "1517983", "Druckluft-Schlagschrauber"),
    (r"\b(offener.*ringschlüssel|gelenkschlüssel)\b", "1515110", "Offene Ringschlüssel"),
    (r"\b(steckschlüssel|ringschlüssel|schraubenschlüssel-satz)\b", "1502030", "Steckschlüssel & Schraubenschlüssel"),
    (r"\b(kombizange|zangen?)\b", "1502010", "Zangen"),
    (r"\b(winkelstiftschlüssel|stiftschlüssel|torx-schlüssel)\b", "1502021", "Winkelstiftschlüssel"),
    (r"\b(lkw-radmutternschlüssel|radmutternschlüssel)\b", "0312023", "Radmutternschlüssel"),
    (r"\b(felgenschlüssel|rangierer|the minidevil)\b", "0312020", "Reifen & Radwerkzeuge"),
    (r"\b(schloß|laufrollensatz|laufschienen|rollbrett|liege|magnethalter)\b", "1504060", "Werkstatteinrichtung"),
    (r"\b(reifenmontagepaste|montagepaste)\b", "0312068", "Reifenmontagepaste"),
    (r"\b(injektoren|lecksuche|nebelmaschine|videoskop)\b", "0312070", "KFZ-Diagnose & Lecksuche"),
    (r"\b(motorbrücke|riemenscheiben|kupplungs.*de-und|zapfenschlüssel)\b", "0312026", "KFZ-Motorwerkzeuge"),
    (r"\b(bremsleitungs|prüflampe|bordnetz-spannungserhalter|sicherung.*500a)\b", "0812022", "Bremsen & KFZ-Elektrik"),
    (r"\b(ausdrücker.*antriebswellen|radnaben)\b", "1202204", "Achs- & Antriebswellenwerkzeuge"),
    (r"\b(schutzbrille)\b", "2201010", "Arbeitsschutzbrillen"),
    (r"\b(stufenbohrer)\b", "1506051", "Stufenbohrer"),
    (r"\b(maurerhammer|hammer)\b", "1516040", "Hämmer & Schlagwerkzeuge"),
    (r"\b(winkelgradmesser|winkelmesser)\b", "1510020", "Winkelmesser"),
    (r"\b(ersatzmesser|klingen)\b", "1517032", "Ersatzklingen"),
    (r"\b(cob-taschenlampe|taschenlampe)\b", "0312040", "Arbeitsleuchten & Taschenlampen"),
    (r"\b(feuerzeug)\b", "3300200", "Feuerzeuge"),

    # ── Smartphones & Zubehör (Zubehör IMMER vor Smartphone!) ──
    (r"\b(schutzglas|panzerglas|clear protect|displayschutz|kameraschutz|cam protect)\b", "1806235", "Displayschutzglas"),
    (r"\b(handytasche|handyhülle|smartphone-hülle|booklet|cover|case\b|daily protect|extreme protect|slim protect|fantastic feel)\b", "1807030", "Handytaschen & Schutzhüllen"),
    (r"\b(magnetkabel|ladekabel.*case|nomad case)\b", "0410105", "Ladekabel & Magnetkabel"),
    (r"\b(tischladestation|ladestation.*telefon)\b", "2110050", "Telefon-Ladestationen"),
    (r"\b(seniorenhandy|großtastenhandy|amplibase)\b", "1801050", "Senioren-Mobiltelefone"),
    (r"\b(iphone|galaxy\s+s2[0-9]|smartphone)\b", "1801015", "Smartphones"),

    # ── Festnetz & Telekommunikation ───────────────────────
    (r"\b(schnurgebundenes festnetztelefon|schnurtelefon|schnurgebunden)\b", "1002014", "Schnurgebundene Festnetztelefone"),
    (r"\b(festnetztelefon|seniorentelefon|xtra 4g|xtra 2355)\b", "1018010", "Senioren- & 4G-Telefone"),

    # ── Haushalt, Saugen & Reinigen ────────────────────────
    (r"\b(staubsaugerbeutel|ecopor|airspace)\b", "0601139", "Staubsaugerbeutel"),
    (r"\b(abluftfilter.*staubsauger|deo perlen.*staubsauger|staubsaugerfilter)\b", "6904040", "Staubsaugerfilter & Zubehör"),
    (r"\b(bürstdüse|fugenreinigungsdüse|hartbodendüse|fussel.*entfernungsdüse)\b", "2205419", "Staubsaugerdüsen"),
    (r"\b(akku staubsauger|kabelloser.*staubsauger|handstaubsauger)\b", "6904010", "Akku-Staubsauger"),
    (r"\b(fusselentferner|fusselrasierer)\b", "0601121", "Fusselentferner"),

    # ── Küche & Kochen (Severin, Samura) ───────────────────
    (r"\b(kochmesser|schleifstein|messerwinkelhalter|santokumesser)\b", "0602004", "Küchenmesser & Schleifzubehör"),
    (r"\b(mikrowelle)\b", "6902073", "Mikrowellen"),
    (r"\b(heißluftfritteuse|s-fry|airfryer)\b", "0601146", "Heißluftfritteusen"),
    (r"\b(smoothie mixer|stabmixer|standmixer)\b", "0601151", "Mixer & Stabmixer"),
    (r"\b(kaffeemaschine)\b", "0601147", "Kaffeemaschinen"),
    (r"\b(multigrill|kontaktgrill)\b", "0601174", "Kontaktgrills & Multigrills"),
    (r"\b(waffeleisen|duo-waffeleisen)\b", "0601178", "Waffeleisen"),
    (r"\b(allesschneider)\b", "0601142", "Allesschneider"),
    (r"\b(slush|ice cream maker|eismaschine)\b", "0601171", "Eismaschinen"),
    (r"\b(induktionskochplatte|einzelkochplatte)\b", "0601148", "Induktionskochplatten"),

    # ── Körperpflege & Gesundheit ──────────────────────────
    (r"\b(zahnbürste|oral-b|sonicare|schallzahnbürste)\b", "0605046", "Elektrische Zahnbürsten"),
    (r"\b(bodygroomer|haarschneider|barttrimmer|rasierer)\b", "0605042", "Rasierer & Haarschneider"),
    (r"\b(glätteisen|haarglätter)\b", "0605053", "Haarglätter"),
    (r"\b(lockenstab)\b", "0813060", "Lockenstäbe"),
    (r"\b(heizkissen|wärmekissen|wärmedecke)\b", "0601015", "Heizkissen & Wärmedecken"),
    (r"\b(massagepistole|massagegerät)\b", "0601116", "Massagegeräte"),
    (r"\b(inhalator|vernebler)\b", "0601117", "Inhalatoren"),

    # ── Uhren & Wecker ─────────────────────────────────────
    (r"\b(wecker|radiowecker|wake up)\b", "0819010", "Wecker & Radiowecker"),
    (r"\b(funkwanduhr|wanduhr)\b", "0819016", "Wanduhren & Funkuhren"),

    # ── Bastelbedarf & Plotter ─────────────────────────────
    (r"\b(schneideplotter|plotter\b)\b", "0405004", "Schneideplotter"),
    (r"\b(plotterfolie|bügelfolie|textiltransfer|crafty pocket|easyweed)\b", "1209024", "Plotterfolien & Textiltransfer"),
    (r"\b(cutting mat|schneidematte)\b", "2801160", "Schneidematten"),
    (r"\b(sublimation marker|sublimationsstift)\b", "0402051", "Sublimationsstifte"),

    # ── PC Hardware & Gaming (Zubehör/Kühlung/Netzteil vor PC-Gehäuse!) ──
    (r"\b(riser\s*cable|riser-kabel|pcie\s*4\.0\s*riser|pcie\s*5\.0\s*riser)\b", "0414015", "PC-Gehäuse-Zubehör & Riser-Kabel"),
    (r"\b(aio.*kühler|wasserkühlung|wasserkühler|liquid\s*cooler|th\d{3}\s+v\d|floeriing|toughliquid)\b", "0415153", "PC-Wasserkühlung"),
    (r"\b(gehäuselüfter|pc-lüfter|ct120|ct140|swafan|toughfan|riing\s+(?:quad|trio|plus))\b", "0415151", "PC-Gehäuselüfter"),
    (r"\b(cpu-kühler|cpu\s+cooler|astria\s+\d+|toughair)\b", "0415150", "CPU-Kühler"),
    (r"\b(wärmeleitpaste|thermal\s+grease|tg-\d+)\b", "0415154", "Wärmeleitpaste"),
    (r"\b(pc-netzteil|atx\s*3\.\d.*netzteil|toughpower|smart\s+bx\d|power\s+supply)\b", "0414020", "PC-Netzteile"),
    (r"\b(ddr4|ddr5|arbeitsspeicher|toughram)\b", "0412050", "PC-Arbeitsspeicher (RAM)"),
    (r"\b(pc-gehäuse|midi-tower|big-tower|mini-tower|micro-atx.*chassis|tg\s+argb|the\s+tower\s+\d{3}|ceres\s+\d{3}|divider\s+\d{3}|view\s+\d{3})\b", "0414010", "PC-Gehäuse"),
    (r"\b(gaming\s*monitor|oled.*monitor|qhd.*monitor)\b", "0413017", "Gaming Monitore"),
    (r"\b(racing\s*wheel|pedals?\s*damper|direct\s*drive\s*wheel|g6\s*direct\s*drive|sim\s*racing)\b", "0409020", "Gaming-Lenkräder & Pedale"),
    (r"\b(gaming-tisch|gaming\s+desk|toughdesk)\b", "0409055", "Gaming-Tische"),
]


def conrad_search(query: str) -> list[dict]:
    """Best-effort Conrad.de HTTP query (kept for backwards compatibility)."""
    if not query or not query.strip():
        return []
    clean_q = query.strip()
    url = (
        "https://www.conrad.de/de/search.html?search="
        + urllib.parse.quote(clean_q)
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    }
    time.sleep(random.uniform(0.8, 1.5))
    try:
        try:
            import truststore  # type: ignore[import-not-found]
            ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:
            ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=6, context=ctx) as response:
            html = response.read().decode("utf-8", errors="ignore")
    except Exception:
        return []

    results = []
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.DOTALL)
    for s in scripts:
        if '"articleGroup"' in s:
            try:
                data = json.loads(s)
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and "articleGroup" in item:
                            ag_idx = item.get("articleGroup")
                            ag_name_idx = item.get("articleGroupName")
                            category_id = (
                                data[ag_idx]
                                if isinstance(ag_idx, int) and ag_idx < len(data)
                                else str(ag_idx)
                            )
                            category_name = (
                                data[ag_name_idx]
                                if isinstance(ag_name_idx, int)
                                and ag_name_idx < len(data)
                                else str(ag_name_idx or "")
                            )
                            if isinstance(category_id, (str, int)) and str(category_id).isdigit():
                                cat_id_str = str(category_id).zfill(7)
                                results.append({
                                    "category_id": cat_id_str,
                                    "category_name": str(category_name),
                                    "url": f"https://www.conrad.de/de/o/-{cat_id_str}.html",
                                })
            except Exception:
                pass

    seen: set[str] = set()
    deduped: list[dict] = []
    for r in results:
        cid = r["category_id"]
        if cid not in seen:
            seen.add(cid)
            deduped.append(r)
    return deduped


def match_local_only(
    name: str,
    extra_context: str = "",
    cache: dict | None = None,
) -> tuple[str | None, str | None, str]:
    """
    Fast local-only matching (cache + deterministic regex rules).
    Returns (category_id, category_name, url).
    """
    if cache is None:
        cache = {}

    clean_name = name.strip() if name else ""
    if not clean_name:
        return None, None, "https://www.conrad.de"

    if clean_name in cache:
        cid = cache[clean_name]
        return cid, "Lokaler Cache", f"https://www.conrad.de/de/o/-{cid}.html"

    combined_text = f"{clean_name} {extra_context}".lower()
    for pattern, cid, cname in KEYWORD_RULES:
        if re.search(pattern, combined_text):
            cid_str = cid.zfill(7)
            cache[clean_name] = cid_str
            return cid_str, cname, f"https://www.conrad.de/de/o/-{cid_str}.html"

    return None, None, ""


def match_product(
    name: str,
    brand_ref: str = "",
    ean: str = "",
    cache: dict | None = None,
    gemini_api_key: str = "",
    extra_context: str = "",
) -> tuple[str | None, str | None, str]:
    """
    Find a Conrad 7-digit EFEU category for a single product.
    1. Local cache & deterministic keyword rules
    2. Gemini AI classification (when gemini_api_key is provided)
    """
    if cache is None:
        cache = {}

    clean_name = name.strip() if name else ""
    if not clean_name:
        return None, None, "https://www.conrad.de"

    cid, cname, url = match_local_only(clean_name, extra_context=extra_context, cache=cache)
    if cid:
        return cid, cname, url

    if gemini_api_key and gemini_api_key.strip():
        from categorizer.gemini_classifier import classify_single
        model_name = app_settings.get("gemini_model", app_settings.ACTIVE_DEFAULT_MODEL)
        ai_cid, ai_cname = classify_single(
            0,
            clean_name,
            gemini_api_key,
            model=model_name,
            extra_context=extra_context,
        )
        if ai_cid:
            cid_str = ai_cid.zfill(7)
            cache[clean_name] = cid_str
            return cid_str, f"🤖 {ai_cname}", f"https://www.conrad.de/de/o/-{cid_str}.html"

    fallback_url = "https://www.conrad.de/de/search.html?search=" + urllib.parse.quote(
        clean_name
    )
    return None, None, fallback_url
