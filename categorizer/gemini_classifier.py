"""
categorizer/gemini_classifier.py
---------------------------------
Resilient Gemini API client for Conrad 7-digit EFEU classification.

Fixes over previous implementation:
1. Migrates retired `gemini-2.0-flash` (shut down June 2026) to `gemini-3.8-flash`
   with automatic fallback to `gemini-3.5-flash-lite`.
2. Uses OS native SSL certificates (`truststore`) or `certifi` so HTTPS works
   on macOS, PyInstaller executables, and corporate Windows proxies.
3. Enforces strict JSON via Gemini's native `responseSchema`.
4. Supports high-speed batch classification (20 products per call) and dynamically
   injects Top-20 candidate categories from `category_index.py` (Conrad XML).
5. Surfaces clear diagnostic errors via `get_last_error()` instead of swallowing
   exceptions silently.
"""

from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request

from categorizer.category_index import get_default_index
from categorizer.settings import ACTIVE_DEFAULT_MODEL, normalize_model_name

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = ACTIVE_DEFAULT_MODEL
FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

_LAST_API_ERROR: str = ""
_WORKING_MODEL_CACHE: dict[str, str] = {}


def get_last_error() -> str:
    """Return the most recent Gemini API error message for UI diagnostics."""
    return _LAST_API_ERROR


def _set_last_error(msg: str) -> None:
    global _LAST_API_ERROR
    _LAST_API_ERROR = msg


def _build_ssl_context() -> ssl.SSLContext:
    """
    Create an SSL context compatible with corporate proxies (Windows/macOS trust
    stores via `truststore`) and standalone Python/PyInstaller (`certifi`).
    """
    try:
        import truststore  # type: ignore[import-not-found]
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        pass

    try:
        import certifi  # type: ignore[import-not-found]
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass

    return ssl.create_default_context()


SYSTEM_PROMPT = """Du bist ein Senior-Katalogmanager für Conrad Electronic (Conrad.de).
Conrad verwendet 7-stellige numerische EFEU-Kategorie-IDs mit führenden Nullen (z.B. "0414010", "0415153", "1801015", "0601139").

Deine Aufgabe:
Ordne jedes Produkt der präzisesten 7-stelligen Conrad EFEU-Blattkategorie (Leaf Category) zu.

Wichtige Regeln:
1. Fokussiere dich auf den tatsächlichen Produkttyp (Substantiv / Funktion), NICHT auf den Markennamen.
2. Unterscheide Hauptprodukt vs. Zubehör strikt (z.B. Smartphone = 1801015, Handyhülle = 1807030, Schutzglas = 1806235; PC-Gehäuse = 0414010, PC-Gehäuselüfter = 0415151, AIO-Wasserkühlung = 0415153, PC-Netzteil = 0414020).
3. Wenn zu einem Produkt "Kandidaten-Kategorien (aus Conrad-Katalog)" angegeben sind, wähle `category_id` bevorzugt aus diesen verifizierten IDs.
4. Erfinde NIEMALS eine Fantasie-Nummer! Wenn keine verifizierte 7-stellige Conrad EFEU-ID sicher passt, setze `category_id` auf null und `confidence` auf "low".
"""

USER_PROMPT_TEMPLATE = """Klassifiziere folgende Produkte in Conrad 7-stellige EFEU-Kategorien:

{products}
"""

RESPONSE_SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "row": {"type": "INTEGER"},
            "name": {"type": "STRING"},
            "category_id": {"type": "STRING", "nullable": True},
            "category_name": {"type": "STRING", "nullable": True},
            "confidence": {
                "type": "STRING",
                "enum": ["high", "medium", "low"],
            },
        },
        "required": ["row", "confidence"],
    },
}


def _call_gemini_generate(
    prompt_text: str,
    api_key: str,
    requested_model: str,
) -> list[dict]:
    """Execute the HTTPS POST request with model fallback and 429 retry."""
    clean_key = api_key.strip()
    primary = normalize_model_name(requested_model)
    preferred = _WORKING_MODEL_CACHE.get(primary, primary)

    candidate_models = [preferred] + [m for m in FALLBACK_MODELS if m != preferred]

    payload = {
        "systemInstruction": {
            "parts": [{"text": SYSTEM_PROMPT}],
        },
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt_text}],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }
    body = json.dumps(payload).encode("utf-8")
    ssl_ctx = _build_ssl_context()
    last_err = ""

    for model_id in candidate_models:
        url = GEMINI_API_URL.format(model=model_id)
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": clean_key,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=45, context=ssl_ctx) as resp:
                    raw = resp.read().decode("utf-8")
                _WORKING_MODEL_CACHE[primary] = model_id
                _set_last_error("")
                return _parse_gemini_json(raw)
            except urllib.error.HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", errors="ignore")[:300]
                except Exception:
                    pass
                last_err = f"HTTP {e.code} ({model_id}): {err_body}"
                if e.code == 404:
                    # Model retired or unavailable; try next fallback model immediately
                    break
                if e.code == 429 and attempt == 0:
                    # Rate-limit hit; brief backoff and retry once
                    time.sleep(3.0)
                    continue
                _set_last_error(last_err)
                raise RuntimeError(last_err) from e
            except Exception as e:
                last_err = f"Verbindungsfehler ({model_id}): {e}"
                _set_last_error(last_err)
                raise RuntimeError(last_err) from e

    _set_last_error(last_err or "Kein verfügbares Gemini-Modell gefunden.")
    raise RuntimeError(_LAST_API_ERROR)


def _parse_gemini_json(raw_response: str) -> list[dict]:
    """Extract and validate the JSON array from Gemini's generateContent payload."""
    data = json.loads(raw_response)
    text = (
        data.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "")
    )
    text = re.sub(r"^```[a-zA-Z]*\n?", "", text.strip())
    text = re.sub(r"\n?```$", "", text.strip())

    parsed = json.loads(text)
    if isinstance(parsed, dict):
        parsed = [parsed]
    return parsed if isinstance(parsed, list) else []


def classify_products_enriched(
    items: list[dict],
    api_key: str,
    model: str = DEFAULT_MODEL,
) -> list[dict]:
    """
    Batch-classify enriched product dicts:
      {"row": int, "name": str, "context": str}
    Injects Top-20 candidate EFEU categories per product from `category_index`.
    """
    if not items or not api_key or not api_key.strip():
        return []

    cat_index = get_default_index()
    strict_xml = cat_index.is_xml_loaded

    blocks: list[str] = []
    for item in items:
        r_num = item["row"]
        p_name = item["name"]
        p_ctx = item.get("context", "").strip()
        search_query = f"{p_name} {p_ctx}".strip()

        candidates = cat_index.retrieve_candidates(search_query, top_k=20)
        cand_lines = ", ".join(
            f'{c.category_id}="{c.full_path}"' if strict_xml else f'{c.category_id}="{c.name}"'
            for c in candidates
        )

        line = f"- Zeile {r_num}: Name=\"{p_name}\""
        if p_ctx:
            line += f" | Zusatzinfo=\"{p_ctx[:180]}\""
        if cand_lines:
            tag = "Erlaubte Conrad-XML-Kategorien (NUR hieraus wählen!)" if strict_xml else "Verifizierte Referenz-Kategorien"
            line += f"\n  {tag}: [{cand_lines}]"
        blocks.append(line)

    prompt = USER_PROMPT_TEMPLATE.format(products="\n".join(blocks))
    results = _call_gemini_generate(prompt, api_key=api_key, requested_model=model)

    # Validate returned IDs when strict company XML is active
    if strict_xml:
        for res in results:
            cid = str(res.get("category_id") or "").strip()
            if cid and cid.isdigit():
                cid_padded = cid.zfill(7)
                if cid_padded in cat_index.by_id:
                    res["category_id"] = cid_padded
                    res["category_name"] = cat_index.by_id[cid_padded].name
                else:
                    # Reject hallucinated IDs outside the shop's XML catalog
                    res["category_id"] = None
                    res["confidence"] = "low"

    return results


def classify_products(
    products: list[tuple[int, str]],
    api_key: str,
    model: str = DEFAULT_MODEL,
) -> list[dict]:
    """
    Backwards-compatible batch API expected by UI components.
    Parameters: products = list of (row_number, product_name).
    """
    enriched = [{"row": row, "name": name, "context": ""} for row, name in products]
    return classify_products_enriched(enriched, api_key=api_key, model=model)


def classify_single(
    row_num: int,
    product_name: str,
    api_key: str,
    model: str = DEFAULT_MODEL,
    extra_context: str = "",
) -> tuple[str | None, str | None]:
    """
    Classify a single product. Returns (category_id, category_name).
    Logs errors via `get_last_error()` instead of failing invisibly.
    """
    results = classify_products_enriched(
        [{"row": row_num, "name": product_name, "context": extra_context}],
        api_key=api_key,
        model=model,
    )
    if results:
        r = results[0]
        cid = r.get("category_id")
        cname = r.get("category_name")
        confidence = r.get("confidence", "medium")
        if confidence == "low" or not cid:
            return None, None
        cid_clean = str(cid).strip()
        if cid_clean.isdigit() and 5 <= len(cid_clean) <= 7:
            return cid_clean.zfill(7), cname
    return None, None
