"""
categorizer/settings.py
------------------------
Persistent user settings stored in a simple JSON file.
Automatically migrates retired Gemini model IDs (e.g., gemini-2.0-flash)
stored in older settings.json files to active Gemini models.
"""

from __future__ import annotations

import json
from pathlib import Path

SETTINGS_DIR = Path.home() / ".config" / "ConradKategorisierer"
SETTINGS_FILE = SETTINGS_DIR / "settings.json"

ACTIVE_DEFAULT_MODEL = "gemini-3.8-flash"

# Models that have been shut down or deprecated on the Gemini API
RETIRED_MODELS = {
    "gemini-pro",
    "gemini-1.5-flash",
    "gemini-1.5-flash-001",
    "gemini-1.5-flash-002",
    "gemini-1.5-pro",
    "gemini-2.0-flash",
    "gemini-2.0-flash-001",
    "gemini-2.0-flash-exp",
    "gemini-2.0-flash-lite",
    "gemini-2.0-flash-lite-001",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-3.7-flash",
}

_DEFAULTS: dict = {
    "gemini_api_key": "",
    "gemini_model": ACTIVE_DEFAULT_MODEL,
    "browser_mode": "auto",   # "auto", "comet", "chrome"
    "use_gemini": False,
    "use_browser": False,
    "category_xml_path": "",  # optional explicit path to Conrad categories XML
}


def normalize_model_name(model: str | None) -> str:
    """Ensure retired or empty model strings transparently map to an active model."""
    if not model or not str(model).strip():
        return ACTIVE_DEFAULT_MODEL
    cleaned = str(model).strip()
    if cleaned in RETIRED_MODELS or cleaned.startswith(("gemini-1.", "gemini-2.0")):
        return ACTIVE_DEFAULT_MODEL
    return cleaned


def load() -> dict:
    """Load settings from disk, migrating retired model IDs automatically."""
    settings = dict(_DEFAULTS)
    if SETTINGS_FILE.exists():
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                stored = json.load(f)
            settings.update({k: v for k, v in stored.items() if k in _DEFAULTS})
        except Exception:
            pass

    migrated_model = normalize_model_name(settings.get("gemini_model"))
    if migrated_model != settings.get("gemini_model"):
        settings["gemini_model"] = migrated_model
        save(settings)

    return settings


def save(settings: dict) -> None:
    """Persist settings to disk."""
    to_write = dict(settings)
    if "gemini_model" in to_write:
        to_write["gemini_model"] = normalize_model_name(to_write["gemini_model"])
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(to_write, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def get(key: str, default=None):
    """Convenience: load and return a single key."""
    return load().get(key, default)
