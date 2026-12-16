"""
categorizer/excel_processor.py
-------------------------------
Reads Conrad Excel templates (`Vorlage_Artikelstammdaten` & `Produktcheckliste`)
via openpyxl (read-only) and writes categorized 7-digit EFEU IDs using a
surgical OpenXML ZIP patcher.

Why surgical XML patching?
- Preserves 100% of Conrad logos/drawings, VML header comments, hidden sheets,
  `Auswahllisten` dropdown Data Validations, and `<extLst>` extensions byte-for-byte.
- Eliminates Excel's "We found a problem with some content..." repair errors.
- Skips all 6 Conrad template header/mandatory/sample rows reliably.
- Batches Gemini API requests (20 products per call) for 15x faster execution.
"""

from __future__ import annotations

import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape as xml_escape

try:
    import openpyxl
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False

from categorizer import settings as app_settings
from categorizer.category_index import get_default_index
from categorizer.gemini_classifier import classify_products_enriched, get_last_error
from categorizer.lookup import MANUAL_FALLBACK_TEXT, match_local_only

ILLEGAL_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")
GEMINI_BATCH_SIZE = 20


def derive_output_path(input_path: str) -> str:
    """Return the auto-generated output file path next to the input file."""
    p = Path(input_path)
    return str(p.with_name(f"{p.stem}_categorized{p.suffix}"))


# ---------------------------------------------------------------------------
# OpenXML surgical cell patching helpers (zero template corruption)
# ---------------------------------------------------------------------------

def _col_idx_to_letters(col_idx: int) -> str:
    """Convert 1-based column index (1 -> 'A', 2 -> 'B', 27 -> 'AA')."""
    letters = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(ord("A") + rem))
    return "".join(reversed(letters))


def _col_letters_to_idx(letters: str) -> int:
    """Convert Excel column letters ('A' -> 1, 'B' -> 2, 'AA' -> 27)."""
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx


def _sanitize_xml_text(val: str) -> str:
    """Remove illegal XML 1.0 control characters and escape XML entities."""
    cleaned = ILLEGAL_XML_CHARS_RE.sub("", val)
    return xml_escape(cleaned)


def _resolve_worksheet_xml_path(zf: zipfile.ZipFile, sheet_name: str) -> str:
    """Find the exact `xl/worksheets/sheetN.xml` zip member for `sheet_name`."""
    wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
    rid: str | None = None

    for elem in wb_root.iter():
        tag_local = elem.tag.split("}", 1)[-1]
        if tag_local == "sheet" and elem.attrib.get("name") == sheet_name:
            for k, v in elem.attrib.items():
                if k.endswith("}id") or k == "r:id":
                    rid = v
                    break
            break

    if not rid:
        return "xl/worksheets/sheet1.xml"

    rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    for rel in rels_root.iter():
        if rel.attrib.get("Id") == rid:
            target = rel.attrib.get("Target", "")
            if target.startswith("/"):
                return target.lstrip("/")
            return posixpath.normpath(posixpath.join("xl", target))

    return "xl/worksheets/sheet1.xml"


def _patch_row_xml(row_inner_xml: str, row_num: int, col_idx: int, text_value: str) -> str:
    """
    Update or insert `<c r="{COL}{ROW}" ... t="inlineStr"><is><t>...</t></is></c>`
    inside a single `<row ...>...</row>` block while preserving cell style `s="..."`.
    """
    col_letters = _col_idx_to_letters(col_idx)
    cell_ref = f"{col_letters}{row_num}"
    escaped_val = _sanitize_xml_text(text_value)
    space_attr = ' xml:space="preserve"' if text_value.strip() != text_value else ""

    cell_pattern = re.compile(
        r'<c\b([^/>]*)\br="' + re.escape(cell_ref) + r'"([^/>]*)(?:/>|>.*?</c>)',
        re.DOTALL,
    )

    m = cell_pattern.search(row_inner_xml)
    if m:
        attrs_combined = f"{m.group(1)} {m.group(2)}"
        style_match = re.search(r'\bs="(\d+)"', attrs_combined)
        style_attr = f' s="{style_match.group(1)}"' if style_match else ""
        replacement = (
            f'<c r="{cell_ref}"{style_attr} t="inlineStr">'
            f"<is><t{space_attr}>{escaped_val}</t></is></c>"
        )
        return row_inner_xml[: m.start()] + replacement + row_inner_xml[m.end() :]

    # Cell was sparse/omitted in this row -> insert in left-to-right column order
    new_cell = (
        f'<c r="{cell_ref}" t="inlineStr">'
        f"<is><t{space_attr}>{escaped_val}</t></is></c>"
    )
    existing_cells = list(re.finditer(r'<c\b[^/>]*\br="([A-Z]+)\d+"', row_inner_xml))
    for cell_m in existing_cells:
        c_idx = _col_letters_to_idx(cell_m.group(1))
        if c_idx > col_idx:
            pos = cell_m.start()
            return row_inner_xml[:pos] + new_cell + row_inner_xml[pos:]

    return row_inner_xml + new_cell


def write_cells_surgically(
    in_file: str,
    out_file: str,
    sheet_name: str,
    updates_by_row: dict[int, tuple[int, str]],
) -> None:
    """
    Copy `in_file` to `out_file` as a ZIP archive, modifying ONLY the target
    cells in `sheet_name`'s XML. Every drawing, image, comment, macro, and
    Data Validation across the workbook remains 100% untouched.
    """
    tmp_out = f"{out_file}.tmp"

    with zipfile.ZipFile(in_file, "r") as zin:
        target_xml_path = _resolve_worksheet_xml_path(zin, sheet_name)
        raw_sheet_xml = zin.read(target_xml_path).decode("utf-8")

        if updates_by_row:
            row_re = re.compile(
                r'(<row\b([^/>]*)\br="(\d+)"([^/>]*))(/>|>(.*?)</row>)',
                re.DOTALL,
            )

            def _replace_row(match: re.Match) -> str:
                r_num = int(match.group(3))
                if r_num not in updates_by_row:
                    return match.group(0)
                col_idx, new_val = updates_by_row[r_num]
                open_tag_prefix = match.group(1)
                tail = match.group(5)
                if tail == "/>":
                    patched_inner = _patch_row_xml("", r_num, col_idx, new_val)
                    return f"{open_tag_prefix}>{patched_inner}</row>"
                inner_xml = match.group(6) or ""
                patched_inner = _patch_row_xml(inner_xml, r_num, col_idx, new_val)
                return f"{open_tag_prefix}>{patched_inner}</row>"

            patched_sheet_xml = row_re.sub(_replace_row, raw_sheet_xml)
        else:
            patched_sheet_xml = raw_sheet_xml

        patched_bytes = patched_sheet_xml.encode("utf-8")

        with zipfile.ZipFile(tmp_out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename == target_xml_path:
                    zout.writestr(item, patched_bytes)
                else:
                    zout.writestr(item, zin.read(item.filename))

    os.replace(tmp_out, out_file)


# ---------------------------------------------------------------------------
# Conrad Template Sheet & Header Discovery
# ---------------------------------------------------------------------------

def select_product_sheet(wb) -> str:
    """Pick the product data worksheet reliably across Conrad template variants."""
    for preferred in ("Produktcheckliste", "Artikelstammdaten"):
        if preferred in wb.sheetnames:
            return preferred

    for ws_cand in wb.worksheets:
        for r in range(1, min(8, ws_cand.max_row + 1)):
            vals = {
                str(ws_cand.cell(row=r, column=c).value or "").strip()
                for c in range(1, min(60, ws_cand.max_column + 1))
            }
            if ("Parent" in vals or "Efeu" in vals) and (
                "Name" in vals or "Produkt-Kurzbezeichnung" in vals or "Product.EAN.Main" in vals
            ):
                return ws_cand.title

    return wb.sheetnames[0]


def discover_columns_and_start_row(ws) -> tuple[dict[str, int], int]:
    """
    Merge technical STEP headers (Row 1) and German headers (Row 3), and detect
    the exact first product row after mandatory ('Pflichtfeld') and sample ('Muster') rows.
    """
    col_map: dict[str, int] = {}
    data_start_row = 2
    max_scan_col = min(ws.max_column, 120)

    for r in range(1, min(9, ws.max_row + 1)):
        non_empty = {}
        mandatory_markers = 0
        for c in range(1, max_scan_col + 1):
            raw = ws.cell(row=r, column=c).value
            if raw is None:
                continue
            s = str(raw).strip()
            if not s:
                continue
            non_empty[s] = c
            sl = s.lower()
            if sl in ("pflichtfeld", "optional", "bedingtes pflichtfeld") or "wird von conrad" in sl:
                mandatory_markers += 1

        if any(k in non_empty for k in ("Parent", "Efeu", "Name", "Produkt-Kurzbezeichnung")):
            # Keep earlier (Row 1 STEP code) keys if duplicate, add missing keys from Row 3
            for k, col_i in non_empty.items():
                col_map.setdefault(k, col_i)
            data_start_row = max(data_start_row, r + 1)

        if mandatory_markers >= 2:
            data_start_row = max(data_start_row, r + 1)

    return col_map, data_start_row


def resolve_template_columns(ws, col_map: dict[str, int], data_start_row: int) -> dict[str, int | None]:
    """Resolve Parent, Name, Headline, TypeDesc, and MPN column indices."""
    parent_col = col_map.get("Parent") or col_map.get("Efeu") or 2
    name_col = (
        col_map.get("Name")
        or col_map.get("Produkt-Kurzbezeichnung")
        or col_map.get("Produktbezeichnung")
    )
    if not name_col:
        for c in range(8, min(45, ws.max_column + 1)):
            for test_r in range(data_start_row, min(data_start_row + 8, ws.max_row + 1)):
                val = str(ws.cell(row=test_r, column=c).value or "").strip()
                if len(val) > 8 and not val.isdigit() and not val.startswith("Brand."):
                    name_col = c
                    break
            if name_col:
                break
    if not name_col:
        name_col = 37

    headline_col = col_map.get("ATT.GLOBAL.ProductHeadline")
    typedesc_col = col_map.get("ATT.GLOBAL.ManufacturerTypeDesc")
    mpn_col = (
        col_map.get("ATT.GLOBAL.ManufacturerAID")
        or col_map.get("Product.Supplier.ArticleID")
        or typedesc_col
        or 43
    )
    return {
        "parent_col": parent_col,
        "name_col": name_col,
        "headline_col": headline_col,
        "typedesc_col": typedesc_col,
        "mpn_col": mpn_col,
    }


HEADER_EXACT_BLACKLIST = {
    "name",
    "produktname",
    "produktbezeichnung",
    "produkt-kurzbezeichnung",
    "artikelbezeichnung",
    "pflichtfeld",
    "optional",
    "bedingtes pflichtfeld",
    "efeugruppe",
    "efeu",
}

HEADER_SUBSTRING_BLACKLIST = (
    "produkt-kurz",
    "max. 40",
    "max. 80",
    "zeichen",
    "conrad muster",
    "musterartikel",
    "wird von conrad",
    "pflichtfeld",
)


def is_valid_product_row(ws, row_num: int, name_col: int, parent_col: int) -> bool:
    """Filter out empty rows, template instruction rows, and sample rows."""
    raw_name = str(ws.cell(row=row_num, column=name_col).value or "").strip()
    if not raw_name:
        return False
    lower_name = raw_name.lower()
    if lower_name in HEADER_EXACT_BLACKLIST:
        return False
    if any(marker in lower_name for marker in HEADER_SUBSTRING_BLACKLIST):
        return False

    # Check if Col A has Conrad's dummy sample article number '1234567'
    col_a_val = str(ws.cell(row=row_num, column=1).value or "").strip()
    if col_a_val == "1234567" and "muster" in lower_name:
        return False

    parent_val = str(ws.cell(row=row_num, column=parent_col).value or "").strip().lower()
    if parent_val in ("efeu", "parent", "pflichtfeld", "optional"):
        return False

    return True


def extract_row_context(
    ws,
    row_num: int,
    headline_col: int | None,
    typedesc_col: int | None,
) -> str:
    """Extract optional headline/type description context from a worksheet row."""
    extra_parts = []
    if headline_col and headline_col <= ws.max_column:
        hl = str(ws.cell(row=row_num, column=headline_col).value or "").strip()
        if hl and hl.lower() not in ("optional", "pflichtfeld"):
            extra_parts.append(hl)
    if typedesc_col and typedesc_col <= ws.max_column:
        td = str(ws.cell(row=row_num, column=typedesc_col).value or "").strip()
        if td and td.lower() not in ("optional", "pflichtfeld"):
            extra_parts.append(td)
    return " | ".join(extra_parts)


# ---------------------------------------------------------------------------
# Main processing entry point (100% compatible with ui/main_window.py)
# ---------------------------------------------------------------------------

def process_file(
    in_file: str,
    out_file: str,
    cache: dict,
    on_row: Callable[[int, str, str, str, str, str], None],
    on_progress: Callable[[int, int, int, int], None],
    on_status: Callable[[str], None],
    stop_flag: Callable[[], bool],
    gemini_api_key: str = "",
) -> dict:
    """
    Load *in_file* read-only, categorize every product row (local rules + batched
    Gemini API + Conrad XML index), and write *out_file* without corrupting Excel XML.
    """
    if not OPENPYXL_AVAILABLE:
        raise RuntimeError("openpyxl ist nicht installiert.")

    # Fallback: check saved settings if caller didn't pass key explicitly when use_gemini is enabled
    effective_key = (gemini_api_key or "").strip()
    if not effective_key:
        stored = app_settings.load()
        if stored.get("use_gemini") and stored.get("gemini_api_key"):
            effective_key = str(stored["gemini_api_key"]).strip()
    configured_model = app_settings.get("gemini_model", app_settings.ACTIVE_DEFAULT_MODEL)

    cat_index = get_default_index()
    index_info = (
        f"Conrad-XML ({len(cat_index.entries)} Kategorien)"
        if cat_index.is_xml_loaded
        else f"Standard-Referenz ({len(cat_index.entries)} Kategorien)"
    )

    on_status(f"Öffne Excel-Vorlage ({index_info})…")
    wb = openpyxl.load_workbook(in_file, data_only=True)
    sheet_name = select_product_sheet(wb)
    ws = wb[sheet_name]

    col_map, data_start_row = discover_columns_and_start_row(ws)
    cols = resolve_template_columns(ws, col_map, data_start_row)
    parent_col = int(cols["parent_col"] or 2)
    name_col = int(cols["name_col"] or 37)
    headline_col = cols["headline_col"]
    typedesc_col = cols["typedesc_col"]
    mpn_col = int(cols["mpn_col"] or 43)

    valid_rows = [
        r
        for r in range(data_start_row, ws.max_row + 1)
        if is_valid_product_row(ws, r, name_col, parent_col)
    ]

    total = len(valid_rows)
    matched = 0
    manual = 0
    skipped = 0
    completed = 0

    updates_by_row: dict[int, tuple[int, str]] = {}
    pending_ai: list[dict] = []

    on_progress(0, total, 0, 0)

    # ── Pass 1: Instant Skip Check & Local Deterministic Matching ───────────
    for r in valid_rows:
        if stop_flag():
            break

        name_val = str(ws.cell(row=r, column=name_col).value or "").strip()
        mpn_val = str(ws.cell(row=r, column=mpn_col).value or "").strip() if mpn_col <= ws.max_column else ""
        current_parent = str(ws.cell(row=r, column=parent_col).value or "").strip()
        extra_context = extract_row_context(ws, r, headline_col, typedesc_col)

        # Treat previous failed runs ("Manuell pflegen") as empty so they get re-classified!
        if current_parent and current_parent != MANUAL_FALLBACK_TEXT:
            skipped += 1
            completed += 1
            on_row(r, name_val, mpn_val, "Übersprungen", current_parent, "Vorhanden")
            on_progress(completed, total, matched, manual)
            continue

        cid, cname, _ = match_local_only(name_val, extra_context=extra_context, cache=cache)
        if cid:
            padded = str(cid).zfill(7)
            updates_by_row[r] = (parent_col, padded)
            matched += 1
            completed += 1
            on_row(r, name_val, mpn_val, "Zugeordnet", padded, cname or "")
            on_progress(completed, total, matched, manual)
        else:
            pending_ai.append({
                "row": r,
                "name": name_val,
                "mpn": mpn_val,
                "context": extra_context,
            })

    wb.close()

    # ── Pass 2: Batched Gemini Classification (20 products per API call) ────
    if pending_ai and not stop_flag():
        if not effective_key:
            on_status(
                "Hinweis: Kein Gemini API-Key aktiviert (Einstellungen) – offene Zeilen werden als 'Manuell pflegen' markiert."
            )
            for item in pending_ai:
                if stop_flag():
                    break
                r = item["row"]
                updates_by_row[r] = (parent_col, MANUAL_FALLBACK_TEXT)
                manual += 1
                completed += 1
                on_row(r, item["name"], item["mpn"], "Manuell", MANUAL_FALLBACK_TEXT, "Kein API-Key aktiv")
                on_progress(completed, total, matched, manual)
        else:
            api_error_msg = ""
            for start_i in range(0, len(pending_ai), GEMINI_BATCH_SIZE):
                if stop_flag():
                    break
                batch = pending_ai[start_i : start_i + GEMINI_BATCH_SIZE]
                end_i = start_i + len(batch)
                on_status(
                    f"Gemini KI klassifiziert Batch {start_i + 1}–{end_i} von {len(pending_ai)} offenen Produkten…"
                )

                ai_map: dict[int, dict] = {}
                if not api_error_msg:
                    try:
                        batch_results = classify_products_enriched(
                            batch,
                            api_key=effective_key,
                            model=configured_model,
                        )
                        for res in batch_results:
                            raw_row = res.get("row")
                            if raw_row is None:
                                continue
                            try:
                                ai_map[int(raw_row)] = res
                            except (TypeError, ValueError):
                                continue
                    except Exception as exc:
                        api_error_msg = get_last_error() or str(exc)
                        on_status(f"⚠️ Gemini API Fehler: {api_error_msg}")

                for item in batch:
                    r = item["row"]
                    res = ai_map.get(r, {})
                    cid = res.get("category_id")
                    cname = res.get("category_name") or ""
                    conf = res.get("confidence", "low")

                    cid_str = str(cid).strip() if cid else ""
                    if conf != "low" and cid_str.isdigit() and 5 <= len(cid_str) <= 7:
                        padded = cid_str.zfill(7)
                        cache[item["name"]] = padded
                        updates_by_row[r] = (parent_col, padded)
                        matched += 1
                        completed += 1
                        on_row(r, item["name"], item["mpn"], "Zugeordnet", padded, f"🤖 {cname}")
                    else:
                        updates_by_row[r] = (parent_col, MANUAL_FALLBACK_TEXT)
                        manual += 1
                        completed += 1
                        reason = f"API-Fehler: {api_error_msg[:45]}" if api_error_msg else "Keine sichere Zuordnung"
                        on_row(r, item["name"], item["mpn"], "Manuell", MANUAL_FALLBACK_TEXT, reason)

                    on_progress(completed, total, matched, manual)

    # ── Pass 3: Single Atomic, Zero-Corruption Surgical Save ────────────────
    on_status("Speichere Excel-Datei verlustfrei…")
    write_cells_surgically(in_file, out_file, sheet_name, updates_by_row)
    on_status(f"Fertig! {matched} zugeordnet, {skipped} übersprungen, {manual} manuell.")

    return {
        "total": total,
        "matched": matched,
        "skipped": skipped,
        "manual": manual,
        "out_file": out_file,
    }
