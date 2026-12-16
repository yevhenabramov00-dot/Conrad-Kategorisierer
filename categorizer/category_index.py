"""
categorizer/category_index.py
------------------------------
Plug-and-play Conrad EFEU category taxonomy loader and fast pure-Python
BM25 + German compound-word character n-gram retrieval index.

- Automatically loads Conrad's shop category XML as soon as you drop
  `categories.xml` into the project root, `assets/categories.xml`, or
  `~/.config/ConradKategorisierer/categories.xml` (or set `category_xml_path`
  in settings.json).
- Supports nested STEP PIM XML (<Classification>), BMEcat XML
  (<CATALOG_STRUCTURE>), and generic e-commerce category XML trees.
- Falls back cleanly to a built-in verified EFEU reference catalog until
  the full company XML file is added.
"""

from __future__ import annotations

import math
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from categorizer import settings as app_settings

EFEU_7DIGIT_RE = re.compile(r"^\d{5,7}$")
TOKEN_RE = re.compile(r"[a-zA-ZäöüÄÖÜß0-9]{2,}")


@dataclass(frozen=True)
class CategoryEntry:
    category_id: str      # 7-digit zero-padded EFEU ID
    name: str             # Leaf category name (German)
    full_path: str        # Full hierarchy breadcrumb
    is_leaf: bool = True


# ---------------------------------------------------------------------------
# Built-in fallback catalog (used until the company categories.xml is placed)
# ---------------------------------------------------------------------------
BUILTIN_CATEGORIES: list[tuple[str, str, str]] = [
    # Smartphones & Mobilfunk
    ("1801015", "Smartphones", "Multimedia > Smartphones & Handys > Smartphones"),
    ("1807030", "Handytaschen & Schutzhüllen", "Multimedia > Smartphone-Zubehör > Handytaschen & Hüllen"),
    ("1806235", "Displayschutzglas", "Multimedia > Smartphone-Zubehör > Displayschutzfolien & Schutzglas"),
    ("1801050", "Senioren-Mobiltelefone", "Multimedia > Smartphones & Handys > Seniorenhandys"),
    ("2110050", "Tischladestationen für Telefone", "Multimedia > Telefon-Zubehör > Ladestationen"),
    ("0410105", "Ladekabel & Magnetkabel", "Computer & Büro > Kabel > USB- & Smartphone-Ladekabel"),
    # Festnetz
    ("1018010", "Senioren- & 4G-Festnetztelefone", "Multimedia > Festnetztelefone > Seniorentelefone"),
    ("1002014", "Schnurgebundene Festnetztelefone", "Multimedia > Festnetztelefone > Schnurgebundene Telefone"),
    # Haushalt & Reinigung
    ("0601139", "Staubsaugerbeutel", "Haushalt > Staubsauger & Zubehör > Staubsaugerbeutel"),
    ("6904040", "Staubsauger-Filter & Zubehör", "Haushalt > Staubsauger & Zubehör > Staubsaugerfilter"),
    ("2205419", "Staubsaugerdüsen", "Haushalt > Staubsauger & Zubehör > Staubsaugerdüsen"),
    ("6904010", "Akku-Staubsauger", "Haushalt > Staubsauger > Akku-Staubsauger"),
    ("0601121", "Fusselentferner", "Haushalt > Textilpflege > Fusselrasierer"),
    # Küche
    ("0602004", "Küchenmesser & Schleifzubehör", "Haushalt > Küche > Küchenmesser & Schärfer"),
    ("6902073", "Mikrowellen", "Haushalt > Küchengeräte > Mikrowellen"),
    ("0601146", "Heißluftfritteusen", "Haushalt > Küchengeräte > Fritteusen & Airfryer"),
    ("0601151", "Mixer & Stabmixer", "Haushalt > Küchengeräte > Standmixer & Stabmixer"),
    ("0601147", "Kaffeemaschinen", "Haushalt > Kaffee & Espresso > Kaffeemaschinen"),
    ("0601174", "Kontaktgrills & Multigrills", "Haushalt > Küchengeräte > Tischgrills & Kontaktgrills"),
    ("0601178", "Waffeleisen", "Haushalt > Küchengeräte > Waffeleisen"),
    ("0601142", "Allesschneider", "Haushalt > Küchengeräte > Allesschneider"),
    ("0601171", "Eismaschinen & Slush-Maker", "Haushalt > Küchengeräte > Eismaschinen"),
    ("0601148", "Induktionskochplatten & Einzelkochplatten", "Haushalt > Küchengeräte > Kochplatten"),
    # Körperpflege & Gesundheit
    ("0605046", "Elektrische Zahnbürsten", "Körperpflege & Gesundheit > Zahnpflege > Elektrische Zahnbürsten"),
    ("0605042", "Rasierer, Trimmer & Haarschneider", "Körperpflege & Gesundheit > Rasur & Bartpflege > Rasierer"),
    ("0605053", "Haarglätter & Glätteisen", "Körperpflege & Gesundheit > Haarstyling > Haarglätter"),
    ("0813060", "Lockenstäbe", "Körperpflege & Gesundheit > Haarstyling > Lockenstäbe"),
    ("0601015", "Heizkissen & Wärmedecken", "Körperpflege & Gesundheit > Wärme & Wohlbefinden > Heizkissen"),
    ("0601116", "Massagegeräte & Massagepistolen", "Körperpflege & Gesundheit > Wellness > Massagegeräte"),
    ("0601117", "Inhalatoren & Vernebler", "Körperpflege & Gesundheit > Medizintechnik > Inhalatoren"),
    # Uhren
    ("0819010", "Wecker & Radiowecker", "Haushalt > Uhren > Wecker & Lichtwecker"),
    ("0819016", "Wanduhren & Funkwanduhren", "Haushalt > Uhren > Wanduhren"),
    # Bastelbedarf & Plotter
    ("0405004", "Schneideplotter", "Büro & Basteln > Plotter & Zubehör > Schneideplotter"),
    ("1209024", "Plotterfolien & Textiltransferfolien", "Büro & Basteln > Plotter & Zubehör > Plotterfolien"),
    ("2801160", "Schneidematten", "Büro & Basteln > Plotter & Zubehör > Schneidematten"),
    ("0402051", "Sublimationsstifte & Marker", "Büro & Basteln > Plotter & Zubehör > Plotterstifte"),
    # PC Hardware, Komponenten & Gaming (erweitert für Conrad IT/Thermaltake Sortimente)
    ("0414010", "PC-Gehäuse", "Computer & Büro > PC-Komponenten > PC-Gehäuse > Midi-Tower / Big-Tower / Mini-ITX"),
    ("0415153", "PC-Wasserkühlung", "Computer & Büro > PC-Komponenten > PC-Kühlung > AIO-Wasserkühlung & Custom-Wakü"),
    ("0415151", "PC-Gehäuselüfter", "Computer & Büro > PC-Komponenten > PC-Kühlung > PC-Gehäuselüfter (120mm / 140mm PWM ARGB)"),
    ("0415150", "CPU-Kühler (Luftkühlung)", "Computer & Büro > PC-Komponenten > PC-Kühlung > CPU-Luftkühler"),
    ("0415154", "Wärmeleitpaste & Wärmeleitpads", "Computer & Büro > PC-Komponenten > PC-Kühlung > Wärmeleitpaste"),
    ("0415155", "Lüftersteuerungen & RGB-Controller", "Computer & Büro > PC-Komponenten > PC-Kühlung > Lüftercontroller & ARGB-Hubs"),
    ("0414020", "PC-Netzteile", "Computer & Büro > PC-Komponenten > PC-Netzteile (ATX Power Supply / PSU)"),
    ("0414015", "PC-Gehäuse-Zubehör & Riser-Kabel", "Computer & Büro > PC-Komponenten > PC-Gehäuse-Zubehör & PCIe-Riser-Kabel"),
    ("0412050", "PC-Arbeitsspeicher (RAM)", "Computer & Büro > PC-Komponenten > Arbeitsspeicher > DDR4 / DDR5 RAM"),
    ("0413017", "Gaming-Monitore", "Computer & Büro > Monitore > Gaming-Monitore (OLED / QHD / UHD)"),
    ("0413025", "Monitorhalterungen & Monitorarme", "Computer & Büro > Monitore > Monitorhalterungen"),
    ("0409020", "Gaming-Lenkräder, Pedale & Sim-Racing", "Gaming > Gaming-Controller > Lenkräder, Pedale & Racing-Cockpits"),
    ("0409055", "Gaming-Tische", "Gaming > Gaming-Möbel > Gaming-Schreibtische"),
    ("0409050", "Gaming-Stühle", "Gaming > Gaming-Möbel > Gaming-Stühle"),
    ("0409010", "Gaming-Tastaturen", "Gaming > Gaming-Peripherie > Gaming-Tastaturen"),
    ("0409011", "Gaming-Mäuse", "Gaming > Gaming-Peripherie > Gaming-Mäuse"),
    ("0409012", "Gaming-Mauspads", "Gaming > Gaming-Peripherie > Mauspads"),
    ("0409030", "Gaming-Headsets", "Gaming > Gaming-Peripherie > Gaming-Headsets"),
    # Handwerkzeuge & KFZ-Werkzeuge
    ("1517028", "Flachrundzangen & Telefonzangen", "Werkzeug > Handwerkzeuge > Zangen > Flachrundzangen"),
    ("2700480", "Werkstatt-Auftragstaschen", "Werkzeug > Werkstatteinrichtung > Auftragstaschen"),
    ("1512020", "Bit-Sets & Wechselbit-Sätze", "Werkzeug > Handwerkzeuge > Schraubendreher & Bits > Bit-Sätze"),
    ("1506057", "Werkzeug-Akkus", "Werkzeug > Elektrowerkzeuge > Werkzeug-Akkus"),
    ("0502019", "Ladegeräte & Ladepads", "Energie > Ladegeräte > Akku-Ladegeräte"),
    ("0312024", "Drehmomentschlüssel", "Werkzeug > Handwerkzeuge > Drehmomentwerkzeuge > Drehmomentschlüssel"),
    ("1517983", "Druckluft-Schlagschrauber", "Werkzeug > Drucklufttechnik > Druckluft-Schlagschrauber"),
    ("1515110", "Offene Ringschlüssel", "Werkzeug > Handwerkzeuge > Schraubenschlüssel > Offene Ringschlüssel"),
    ("1502030", "Steckschlüssel & Schraubenschlüssel-Sätze", "Werkzeug > Handwerkzeuge > Steckschlüssel-Sätze"),
    ("1502010", "Zangen", "Werkzeug > Handwerkzeuge > Zangen"),
    ("1502021", "Winkelstiftschlüssel & Torx-Schlüssel", "Werkzeug > Handwerkzeuge > Stiftschlüssel"),
    ("0312023", "Radmutternschlüssel", "KFZ > KFZ-Werkzeug > Radmutternschlüssel"),
    ("0312020", "Reifen- & Radwerkzeuge", "KFZ > KFZ-Werkzeug > Reifenwerkzeuge"),
    ("1504060", "Werkstatteinrichtung & Rollbretter", "Werkzeug > Werkstatteinrichtung > Montageliegen & Halter"),
    ("0312068", "Reifenmontagepaste", "KFZ > Reifenmontage > Reifenmontagepaste"),
    ("0312070", "KFZ-Diagnose & Lecksuche", "KFZ > KFZ-Diagnose > Diagnosegeräte & Lecksuche"),
    ("0312026", "KFZ-Motorwerkzeuge", "KFZ > KFZ-Spezialwerkzeug > Motorwerkzeuge"),
    ("0812022", "Bremsen- & KFZ-Elektrik-Werkzeuge", "KFZ > KFZ-Spezialwerkzeug > Bremsen & Elektrik"),
    ("1202204", "Achs- & Antriebswellenwerkzeuge", "KFZ > KFZ-Spezialwerkzeug > Achswerkzeuge"),
    ("2201010", "Arbeitsschutzbrillen", "Arbeitsschutz > Augenschutz > Schutzbrillen"),
    ("1506051", "Stufenbohrer", "Werkzeug > Bohrer > Stufenbohrer"),
    ("1516040", "Hämmer & Schlagwerkzeuge", "Werkzeug > Handwerkzeuge > Hämmer"),
    ("1510020", "Winkelmesser", "Messtechnik > Geometrische Messmittel > Winkelmesser"),
    ("1517032", "Ersatzklingen", "Werkzeug > Messer & Skalpelle > Ersatzklingen"),
    ("0312040", "Arbeitsleuchten & Taschenlampen", "Beleuchtung > Taschenlampen & Arbeitsleuchten"),
    ("3300200", "Feuerzeuge", "Haushalt > Feuerzeuge"),
    ("0312027", "KFZ-Spezialwerkzeuge", "KFZ > KFZ-Spezialwerkzeug"),
    ("0203110", "Zapfenschlüssel", "Werkzeug > Spezialschlüssel > Zapfenschlüssel"),
    ("1900146", "Musterartikel & Testprodukte", "System > Musterartikel"),
]


def _tokenize_german(text: str) -> list[str]:
    """
    Tokenize German product/category strings into words + character 4-grams
    so German compound words (e.g. 'Gehäuselüfter' <-> 'Lüfter', 'Gehäuse')
    match reliably without external C++ NLP dependencies.
    """
    lowered = text.lower()
    words = TOKEN_RE.findall(lowered)
    features: list[str] = []
    for w in words:
        features.append(w)
        # Add character 4-grams for words >= 6 chars to split German compounds
        if len(w) >= 6:
            for i in range(len(w) - 3):
                features.append(f"#{w[i:i+4]}")
    return features


def _local_tag(tag: str) -> str:
    """Strip XML namespace URI from an ElementTree tag."""
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _extract_id_and_name(elem: ET.Element) -> tuple[str | None, str | None, str | None]:
    """
    Extract (category_id, name, parent_id) from a generic XML element across
    STEP PIM, BMEcat (<CATALOG_STRUCTURE>), or shop export formats.
    """
    cid: str | None = None
    name: str | None = None
    parent_id: str | None = None

    # 1. Check element attributes (e.g. <Classification ID="0414010"> or <category id="0414010" name="...">)
    for attr_k, attr_v in elem.attrib.items():
        kl = attr_k.lower()
        val = attr_v.strip()
        if kl in ("id", "efeu", "efeuid", "category_id", "categoryid", "code", "groupid"):
            digits = re.sub(r"^efeu[_-]?", "", val, flags=re.IGNORECASE)
            if EFEU_7DIGIT_RE.match(digits):
                cid = digits.zfill(7)
        elif kl in ("name", "title", "label", "de"):
            if val:
                name = val
        elif kl in ("parent", "parent_id", "parentid"):
            digits = re.sub(r"^efeu[_-]?", "", val, flags=re.IGNORECASE)
            if EFEU_7DIGIT_RE.match(digits):
                parent_id = digits.zfill(7)

    # 2. Check direct child elements (e.g. BMEcat GROUP_ID / GROUP_NAME / PARENT_ID or STEP <Name>)
    for child in elem:
        ctag = _local_tag(child.tag)
        ctext = (child.text or "").strip()
        if not ctext:
            continue
        if ctag in ("id", "group_id", "groupid", "category_id", "categoryid", "efeu", "code"):
            digits = re.sub(r"^efeu[_-]?", "", ctext, flags=re.IGNORECASE)
            if EFEU_7DIGIT_RE.match(digits):
                cid = digits.zfill(7)
        elif ctag in ("name", "group_name", "groupname", "category_name", "title", "label"):
            # Prefer German if xml:lang / LanguageID attribute is present
            lang_attr = " ".join(v.lower() for v in child.attrib.values())
            if not name or "de" in lang_attr or "ger" in lang_attr:
                name = ctext
        elif ctag in ("parent_id", "parentid", "parent"):
            digits = re.sub(r"^efeu[_-]?", "", ctext, flags=re.IGNORECASE)
            if EFEU_7DIGIT_RE.match(digits):
                parent_id = digits.zfill(7)

    return cid, name, parent_id


def parse_conrad_category_xml(xml_path: str | Path) -> list[CategoryEntry]:
    """
    Parse a Conrad Category XML file (nested tree OR flat parent-pointer format)
    into leaf-prioritized CategoryEntry records.
    """
    tree = ET.parse(str(xml_path))
    root = tree.getroot()

    nodes: dict[str, dict] = {}
    children_of: defaultdict[str, set[str]] = defaultdict(set)

    def _walk(elem: ET.Element, ancestor_id: str | None, ancestor_names: list[str]) -> None:
        cid, cname, explicit_parent = _extract_id_and_name(elem)
        effective_parent = explicit_parent or ancestor_id

        next_ancestor_id = ancestor_id
        next_names = ancestor_names

        if cid and cname:
            nodes[cid] = {
                "id": cid,
                "name": cname,
                "parent_id": effective_parent if effective_parent != cid else None,
                "inline_ancestors": list(ancestor_names),
            }
            if effective_parent and effective_parent != cid:
                children_of[effective_parent].add(cid)
            next_ancestor_id = cid
            next_names = ancestor_names + [cname]
        elif cname and _local_tag(elem.tag) in ("classification", "category", "group", "node"):
            next_names = ancestor_names + [cname]

        for child in elem:
            _walk(child, next_ancestor_id, next_names)

    _walk(root, None, [])

    # Reconstruct full breadcrumb paths for flat parent-ID structures (like BMEcat)
    def _build_path(cid: str) -> str:
        info = nodes[cid]
        if info["inline_ancestors"]:
            return " > ".join(info["inline_ancestors"] + [info["name"]])
        chain = [info["name"]]
        visited = {cid}
        pid = info.get("parent_id")
        while pid and pid in nodes and pid not in visited:
            visited.add(pid)
            chain.append(nodes[pid]["name"])
            pid = nodes[pid].get("parent_id")
        chain.reverse()
        return " > ".join(chain)

    entries: list[CategoryEntry] = []
    for cid, info in nodes.items():
        is_leaf = len(children_of.get(cid, ())) == 0
        entries.append(
            CategoryEntry(
                category_id=cid,
                name=info["name"],
                full_path=_build_path(cid),
                is_leaf=is_leaf,
            )
        )
    return entries


class CategoryIndex:
    """Fast BM25 retrieval over Conrad EFEU categories."""

    def __init__(self, entries: list[CategoryEntry], source_label: str = "builtin") -> None:
        # Prefer leaf categories if we have a full tree
        leaf_entries = [e for e in entries if e.is_leaf]
        self.entries: list[CategoryEntry] = leaf_entries if leaf_entries else entries
        self.by_id: dict[str, CategoryEntry] = {e.category_id: e for e in self.entries}
        self.source_label = source_label
        self.is_xml_loaded = source_label != "builtin"

        # Build BM25 inverted index
        self._postings: defaultdict[str, list[tuple[int, int]]] = defaultdict(list)
        self._doc_lens: list[int] = []

        for doc_idx, entry in enumerate(self.entries):
            # Weight leaf name 2x relative to ancestor breadcrumb words
            raw_text = f"{entry.name} {entry.name} {entry.full_path}"
            toks = _tokenize_german(raw_text)
            counts = Counter(toks)
            self._doc_lens.append(max(len(toks), 1))
            for tok, tf in counts.items():
                self._postings[tok].append((doc_idx, tf))

        self._avg_dl = (
            sum(self._doc_lens) / len(self._doc_lens) if self._doc_lens else 1.0
        )

    def retrieve_candidates(self, query_text: str, top_k: int = 25) -> list[CategoryEntry]:
        """Return the top_k most relevant EFEU categories for a product."""
        if not self.entries:
            return []
        if len(self.entries) <= top_k:
            return list(self.entries)

        q_tokens = _tokenize_german(query_text)
        if not q_tokens:
            return self.entries[:top_k]

        n_docs = len(self.entries)
        k1 = 1.5
        b = 0.75
        doc_scores: defaultdict[int, float] = defaultdict(float)

        for qt in q_tokens:
            posting_list = self._postings.get(qt)
            if not posting_list:
                continue
            df = len(posting_list)
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            weight = 0.45 if qt.startswith("#") else 1.0
            for idx, tf in posting_list:
                dl = self._doc_lens[idx]
                denom = tf + k1 * (1.0 - b + b * (dl / self._avg_dl))
                doc_scores[idx] += weight * idf * ((tf * (k1 + 1.0)) / denom)

        if not doc_scores:
            return []

        ranked = sorted(doc_scores.items(), key=lambda pair: pair[1], reverse=True)
        return [self.entries[idx] for idx, _ in ranked[:top_k]]


_CACHED_INDEX: CategoryIndex | None = None
_CACHED_XML_PATH: str | None = None


def _discover_xml_path() -> Path | None:
    """Locate categories.xml in user settings, ~/.config, assets/, or project root."""
    cfg_path = str(app_settings.get("category_xml_path", "") or "").strip()
    candidates: list[Path] = []
    if cfg_path:
        candidates.append(Path(cfg_path))

    project_root = Path(__file__).resolve().parent.parent
    candidates.extend([
        app_settings.SETTINGS_DIR / "categories.xml",
        project_root / "categories.xml",
        project_root / "assets" / "categories.xml",
    ])

    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(getattr(sys, "_MEIPASS"))
        candidates.append(meipass / "assets" / "categories.xml")
        candidates.append(meipass / "categories.xml")

    for p in candidates:
        if p.is_file():
            return p
    return None


def get_default_index(force_reload: bool = False) -> CategoryIndex:
    """Return the cached CategoryIndex (loading categories.xml if available)."""
    global _CACHED_INDEX, _CACHED_XML_PATH

    xml_path = _discover_xml_path()
    xml_key = str(xml_path) if xml_path else ""

    if not force_reload and _CACHED_INDEX is not None and _CACHED_XML_PATH == xml_key:
        return _CACHED_INDEX

    if xml_path:
        try:
            parsed = parse_conrad_category_xml(xml_path)
            if parsed:
                _CACHED_INDEX = CategoryIndex(parsed, source_label=xml_path.name)
                _CACHED_XML_PATH = xml_key
                return _CACHED_INDEX
        except Exception:
            pass

    builtin_entries = [
        CategoryEntry(cid, cname, cpath, is_leaf=True)
        for cid, cname, cpath in BUILTIN_CATEGORIES
    ]
    _CACHED_INDEX = CategoryIndex(builtin_entries, source_label="builtin")
    _CACHED_XML_PATH = ""
    return _CACHED_INDEX
